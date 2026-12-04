"""Authorized Odoo 20 stock-to-engine adapter. Never writes stock records."""
from odoo import models
from odoo.exceptions import AccessError

from ..services import engine

ORDERING = 'result_package_id desc, id'  # Verified stock.move.line model order.


def role(env, name):
    if not env.su and not env.user.has_group('gt_pick_route_sequencer.group_' + name):
        raise AccessError('Pick Route %s permission is required.' % name.title())


def fail(code, message):
    raise engine.RouteError(code, message)


class PickingAdapter(models.AbstractModel):
    _name = 'gt.pick.route.adapter'
    _description = 'Trusted reserved stock route input'

    def _collect(self, picking):
        picking.ensure_one()
        picking.check_access('read')
        if not picking.exists():
            fail('INVALID_PICKING_STATE', 'The source picking no longer exists.')
        if picking.company_id not in self.env.companies:
            raise AccessError('The picking company is not authorized.')
        operation = picking.picking_type_id
        operation.check_access('read')
        warehouse = operation.warehouse_id
        if not warehouse:
            fail('WAREHOUSE_MISMATCH', 'The operation has no unambiguous warehouse.')
        warehouse.check_access('read')
        if warehouse.company_id != picking.company_id:
            fail('WAREHOUSE_MISMATCH', 'The operation warehouse company does not match.')
        if not operation.gt_route_sequencing_enabled:
            fail('ROUTING_DISABLED', 'Enable routing on this supported operation type.')
        if operation.code not in ('internal', 'outgoing') or operation == warehouse.pack_type_id:
            fail('UNSUPPORTED_OPERATION', 'Only internal picking and outgoing operations are supported; packing and receipts are excluded.')
        if picking.return_id or picking.move_ids.origin_returned_move_id:
            fail('UNSUPPORTED_OPERATION', 'Return operations are not supported.')
        if picking.has_scrap_move:
            fail('UNSUPPORTED_OPERATION', 'Scrap operations are not supported.')
        if operation.show_entire_packs:
            fail('UNSUPPORTED_OPERATION', 'Entire-package operations are not supported.')
        if picking.state not in ('confirmed', 'assigned'):
            fail('INVALID_PICKING_STATE', 'Planning requires a confirmed or ready picking with reservations; current state: %s.' % picking.state)
        moves = picking.move_ids
        all_lines = picking.move_line_ids
        moves.check_access('read')
        all_lines.check_access('read')
        if any(moves.mapped('picked')) or any(all_lines.mapped('picked')):
            fail('PICKING_ALREADY_STARTED', 'Physical picking has started. Re-optimization is not supported.')
        if any(all_lines.mapped('is_entire_pack')) or any(all_lines.mapped('is_scrap')) or any(all_lines.mapped('is_inventory')):
            fail('UNSUPPORTED_OPERATION', 'Detailed operations include entire-package, scrap or inventory operations.')
        if any(m.state == 'done' for m in moves):
            fail('PICKING_ALREADY_STARTED', 'A stock move has already been completed.')
        moves = moves.filtered(lambda m: m.state != 'cancel')
        if any(m.origin_returned_move_id or m.is_scrap or not m.product_id.is_storable for m in moves):
            fail('UNSUPPORTED_OPERATION', 'Returns, scrap and non-storable products cannot be routed.')
        lines = self.env['stock.move.line'].search([
            ('id', 'in', all_lines.ids), ('quantity', '>', 0),
        ], order=ORDERING)
        if not lines:
            fail('NO_RESERVED_OPERATIONS', 'There are no positive reserved detailed operations. Reserve stock using the standard workflow.')
        if len(lines) > engine.MAX_LINES:
            fail('CALCULATION_LIMIT_EXCEEDED', 'At most 5000 eligible detailed operations are supported.')
        if any(l.quantity_product_uom <= 0 or l.move_id not in moves or l.state in ('draft', 'done', 'cancel')
               or l.product_id != l.move_id.product_id or l.company_id != picking.company_id
               or l.move_id._should_bypass_reservation(l.location_id) for l in lines):
            fail('UNSUPPORTED_OPERATION', 'Positive lines include unsupported, unrelated or bypass-reservation operations.')
        locations = lines.location_id | picking.location_id | operation.default_location_src_id
        locations.check_access('read')
        lines.location_dest_id.check_access('read')
        valid_sources = self.env['stock.location'].search([
            ('id', 'in', locations.ids), ('id', 'child_of', warehouse.view_location_id.id),
            ('usage', '=', 'internal'), '|', ('company_id', '=', False), ('company_id', '=', picking.company_id.id),
        ])
        if locations != valid_sources:
            # Recordset order is irrelevant here.
            if set(locations.ids) != set(valid_sources.ids):
                fail('WAREHOUSE_MISMATCH', 'Every source must be an internal location in the operation warehouse.')
        layouts = self.env['gt.pick.route.layout'].search([
            ('warehouse_id', '=', warehouse.id), ('company_id', '=', picking.company_id.id), ('state', '=', 'active'),
        ])
        if len(layouts) != 1:
            fail('NO_ACTIVE_LAYOUT', 'Activate exactly one operational layout for this warehouse.')
        layout = layouts
        findings = layout._findings()
        if findings:
            fail('INVALID_LAYOUT', 'Correct the operational layout: ' + '; '.join(findings))
        layout.bin_ids._relations()
        active_bins = layout.bin_ids.filtered('active')
        active_bins.location_id.check_access('read')
        if not set(lines.location_id.ids) <= set(active_bins.location_id.ids):
            missing = lines.location_id - active_bins.location_id
            labels = ', '.join(missing[:10].mapped('display_name'))
            fail('MISSING_BIN_MAPPING', 'No active bin mapping for: %s. Map these reserved source locations in the operational layout.' % labels)
        # Authorize all snapshot display sources before reading them; no sudo.
        for records in (moves.product_id, lines.product_id, lines.uom_id, lines.lot_id, lines.package_id,
                        lines.result_package_id, lines.owner_id, moves.uom_id):
            records.check_access('read')
        snapshot_lines = []
        for position, line in enumerate(lines, 1):
            if line.uom_id not in line.product_id.uom_id | line.product_id.uom_ids | line.product_id.extra_uom_ids | line.move_id.uom_id:
                fail('UNSUPPORTED_OPERATION', 'A detailed operation uses an unsupported product UoM.')
            snapshot_lines.append({
                'id': line.id, 'move_id': line.move_id.id, 'position': position,
                'product_id': line.product_id.id, 'product_name': line.product_id.display_name,
                'product_code': line.product_id.default_code or '',
                'quantity': line.quantity, 'product_quantity': line.quantity_product_uom,
                'uom_id': line.uom_id.id, 'uom_name': line.uom_id.display_name,
                'uom_factor': line.uom_id.factor, 'product_uom_id': line.product_id.uom_id.id,
                'product_uom_factor': line.product_id.uom_id.factor,
                'source_location_id': line.location_id.id, 'source_location': line.location_id.display_name,
                'destination_location_id': line.location_dest_id.id, 'destination_location': line.location_dest_id.display_name,
                'lot_id': line.lot_id.id or None, 'lot_name': line.lot_id.name or line.lot_name or '',
                'source_package_id': line.package_id.id or None, 'source_package': line.package_id.display_name or '',
                'destination_package_id': line.result_package_id.id or None, 'destination_package': line.result_package_id.display_name or '',
                'owner_id': line.owner_id.id or None, 'owner': line.owner_id.display_name or '',
                'state': line.state, 'picked': line.picked, 'entire_pack': line.is_entire_pack,
                'write_date': str(line.write_date),
            })
        coverage = []
        for move in moves.sorted('id'):
            move_lines = lines.filtered(lambda l: l.move_id == move)
            reserved = sum(l.uom_id._compute_quantity(l.quantity, move.uom_id, round=False) for l in move_lines)
            demand = move.product_uom_qty
            if demand < 0 or move.uom_id.compare(reserved, demand) > 0:
                fail('UNSUPPORTED_OPERATION', 'Reservation exceeds demand or demand is negative; review the detailed operations.')
            coverage.append({'move_id': move.id, 'product_id': move.product_id.id,
                             'product_name': move.product_id.display_name, 'demand': demand,
                             'reserved': reserved, 'remaining': max(0, demand - reserved),
                             'percentage': 100 * reserved / demand if demand else 100,
                             'partial': move.uom_id.compare(reserved, demand) < 0,
                             'uom_id': move.uom_id.id, 'uom_name': move.uom_id.display_name,
                             'uom_factor': move.uom_id.factor, 'state': move.state,
                             'picked': move.picked, 'write_date': str(move.write_date)})
        return {
            'schema': engine.SCHEMA, 'algorithm': engine.VERSION,
            'picking': {'id': picking.id, 'name': picking.name, 'company_id': picking.company_id.id,
                        'warehouse_id': warehouse.id, 'operation_id': operation.id,
                        'routing_enabled': operation.gt_route_sequencing_enabled, 'state': picking.state,
                        'operation_code': operation.code, 'entire_packs': operation.show_entire_packs,
                        'return_id': picking.return_id.id or None,
                        'write_date': str(picking.write_date)},
            'precision': self.env['decimal.precision'].precision_get('Product Unit'),
            'ordering': ORDERING, 'lines': snapshot_lines, 'coverage': coverage,
            'optimization': {'max_locations': engine.MAX_STOPS, 'max_evaluations': engine.MAX_EVALUATIONS},
            'layout': {
                'id': layout.id, 'revision': layout.revision, 'start': layout.start_node_id.id,
                'finish': layout.end_node_id.id, 'speed': layout.walking_speed_mps,
                'nodes': [{'id': n.id, 'code': n.code, 'x': n.x_coordinate, 'y': n.y_coordinate}
                          for n in layout.node_ids.filtered('active').sorted('id')],
                'edges': [{'id': e.id, 'from': e.from_node_id.id, 'to': e.to_node_id.id,
                           'mm': round(e.distance_m * 1000)}
                          for e in layout.edge_ids.filtered('active').sorted('id')],
                'bins': [{'location_id': b.location_id.id, 'location_name': b.location_id.display_name,
                          'node_id': b.node_id.id, 'node_code': b.node_id.code,
                          'x': b.node_id.x_coordinate, 'y': b.node_id.y_coordinate,
                          'aisle_code': b.aisle_id.code or '',
                          'rack_code': b.rack_code or '', 'shelf_code': b.shelf_code or '',
                          'bin_code': b.bin_code or '', 'priority': b.manual_sequence}
                         for b in active_bins.sorted('id')],
            },
        }
