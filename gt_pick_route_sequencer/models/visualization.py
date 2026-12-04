"""Read-only projections for the native route actions and QWeb reports."""
from math import isfinite

from odoo import _, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError

from .picking_adapter import role
from ..services import engine


MODULE = 'gt_pick_route_sequencer'
LINE_FIELDS = ('position', 'product_name', 'product_code', 'quantity', 'uom_name',
               'lot_name', 'source_package', 'destination_package', 'owner')
BIN_FIELDS = ('location_name', 'node_id', 'aisle_code', 'rack_code', 'shelf_code', 'bin_code')
COVERAGE_FIELDS = ('product_name', 'demand', 'reserved', 'remaining', 'partial', 'uom_name')


def project(row, keys):
    return {key: row[key] for key in keys}


def action(tag, record, title):
    return {'type': 'ir.actions.client', 'tag': MODULE + '.' + tag,
            'name': title, 'params': {'recordId': record.id}}


def geometry(nodes, edges, bins, start, finish, *, preview=False):
    if len(nodes) > 5000 or len(edges) > 10000 or len(bins) > 10000:
        raise ValidationError(_('The layout exceeds the supported visualization limits.'))
    by_id = {node['id']: node for node in nodes
             if all(isfinite(node[axis]) and abs(node[axis]) <= 100000 for axis in ('x', 'y'))}
    valid_edges = []
    for edge in edges:
        a, b = by_id.get(edge['from']), by_id.get(edge['to'])
        if a and b and ((a['x'] == b['x']) != (a['y'] == b['y'])) and edge['mm'] > 0:
            valid_edges.append(edge)
    valid_bins = [bin_data for bin_data in bins if bin_data['node_id'] in by_id]
    if not preview and (len(by_id) != len(nodes) or len(valid_edges) != len(edges)
                        or len(valid_bins) != len(bins) or start not in by_id or finish not in by_id):
        raise ValidationError(_('Required route snapshot geometry could not be displayed.'))
    xs = [n['x'] for n in by_id.values()]
    ys = [n['y'] for n in by_id.values()]
    return {'nodes': list(by_id.values()), 'edges': valid_edges, 'bins': valid_bins,
            'start': by_id.get(start), 'finish': by_id.get(finish),
            'bounds': [min(xs), min(ys), max(xs), max(ys)] if xs else None}


class LayoutVisualization(models.Model):
    _inherit = 'gt.pick.route.layout'

    def get_layout_preview(self):
        self.ensure_one()
        role(self.env, 'manager')
        self.check_access('read')
        self._relations()
        nodes = self.node_ids.filtered('active')
        edges = self.edge_ids.filtered('active')
        bins = self.bin_ids.filtered('active')
        bins.location_id.check_access('read')
        warnings = []
        try:
            warnings.extend(self._findings())
        except ValidationError as error:
            warnings.append(str(error))
        graph = geometry(
            [{'id': n.id, 'code': n.code, 'label': n.name, 'x': n.x_coordinate, 'y': n.y_coordinate,
              'aisle': n.aisle_id.code or '', 'kind': n.node_type} for n in nodes],
            [{'id': e.id, 'from': e.from_node_id.id, 'to': e.to_node_id.id,
              'mm': round(e.distance_m * 1000) if isfinite(e.distance_m) else 0} for e in edges],
            [{'location_name': b.location_id.display_name, 'node_id': b.node_id.id,
              'aisle_code': b.aisle_id.code or '', 'rack_code': b.rack_code or '',
              'shelf_code': b.shelf_code or '', 'bin_code': b.bin_code or ''} for b in bins],
            self.start_node_id.id, self.end_node_id.id, preview=True,
        )
        neighbours = {n['id']: set() for n in graph['nodes']}
        for e in graph['edges']:
            neighbours[e['from']].add(e['to'])
            neighbours[e['to']].add(e['from'])
        visited = set()
        pending = [self.start_node_id.id] if graph['start'] else []
        while pending:
            node = pending.pop()
            if node not in visited:
                visited.add(node)
                pending.extend(neighbours[node] - visited)
        disconnected = neighbours.keys() - visited
        if disconnected:
            warnings.append(_('%s configured nodes cannot be reached from the start station.', len(disconnected)))
        mapped = {b['node_id'] for b in graph['bins']}
        for n in graph['nodes']:
            n['disconnected'] = n['id'] in disconnected
            if n['kind'] == 'bin' and n['id'] not in mapped:
                warnings.append(_('Bin access node %s has no active storage mapping.', n['code']))
        return {'mode': 'layout', 'identity': {'warehouse': self.warehouse_id.display_name,
                'company': self.company_id.name, 'layoutRevision': self.revision, 'state': self.state,
                'reference': self.display_name}, 'geometry': graph, 'warnings': warnings}

    def action_visualize_layout(self):
        self.ensure_one()
        role(self.env, 'manager')
        self.check_access('read')
        return action('layout_preview', self, _('Warehouse Layout Preview'))


class RouteVisualization(models.Model):
    _inherit = 'gt.pick.route.plan'

    def _visual_access(self):
        self.ensure_one()
        role(self.env, 'user')
        if not self.exists():
            raise AccessError(_('The requested route is unavailable.'))
        self.check_access('read')
        self.warehouse_id.check_access('read')
        self.operation_type_id.check_access('read')
        self.picking_id.check_access('read')
        if (self.company_id not in self.env.companies
                or (self.warehouse_id and self.warehouse_id.company_id != self.company_id)
                or (self.picking_id and self.picking_id.company_id != self.company_id)
                or (self.operation_type_id and self.warehouse_id
                    and self.operation_type_id.warehouse_id != self.warehouse_id)):
            raise AccessError(_('The requested route is unavailable.'))

    def _authorize_snapshot_labels(self, source, *, map_data):
        lines, coverage = source['lines'], source['coverage']
        locations = {row[key] for row in lines for key in ('source_location_id', 'destination_location_id')}
        if map_data:
            locations.update(b['location_id'] for b in source['layout']['bins'])
        for model, ids in (
            ('stock.location', locations),
            ('stock.move', {r['move_id'] for r in lines + coverage}),
            ('stock.move.line', {r['id'] for r in lines}),
            ('product.product', {r['product_id'] for r in lines + coverage}),
            ('uom.uom', {r['uom_id'] for r in lines + coverage}),
            ('stock.lot', {r['lot_id'] for r in lines}),
            ('stock.package', {r[key] for r in lines for key in ('source_package_id', 'destination_package_id')}),
            ('res.partner', {r['owner_id'] for r in lines}),
        ):
            self.env[model].browse(sorted(ids - {None, False})).exists().check_access('read')

    def _project_visualization(self, snapshot, mode, *, map_data=False):
        source, result = snapshot['input'], snapshot['result']
        self._authorize_snapshot_labels(source, map_data=map_data)
        layout = source['layout']
        original, suggested = result['original'], result['suggested']
        stations = {n['id']: n['code'] for n in layout['nodes']}
        generated = fields.Datetime.to_string(self.generated_at)
        published = fields.Datetime.to_string(self.applied_at) if self.applied_at else None
        freshness = snapshot['freshness']
        payload = {
            'mode': mode,
            'identity': {'id': self.id, 'reference': self.picking_reference_snapshot,
                         'company': self.company_id.name, 'warehouse': self.warehouse_name_snapshot,
                         'revision': self.revision, 'layoutRevision': self.layout_revision,
                         'state': self.state, 'generated': generated, 'published': published,
                         'operation': self.operation_type_id.display_name or source['picking']['operation_code']},
            'freshness': {'status': freshness['status'], 'messages': freshness['messages'],
                          'checkedAt': fields.Datetime.to_string(fields.Datetime.now())},
            'stations': {'start': stations[layout['start']], 'finish': stations[layout['finish']]},
            'metrics': {'originalM': original['mm'] / 1000, 'suggestedM': suggested['mm'] / 1000,
                        'savedM': result['saved_mm'] / 1000, 'percent': result['saving_percentage'],
                        'originalSeconds': original['seconds'], 'suggestedSeconds': suggested['seconds'],
                        'savedSeconds': original['seconds'] - suggested['seconds'],
                        'originalStops': len(original['stops']), 'suggestedStops': len(suggested['stops']),
                        'eligibleLines': result['eligible_line_count']},
            'coverage': [project(row, COVERAGE_FIELDS) for row in source['coverage']],
            'exceptions': [{'code': e.code, 'severity': e.severity, 'message': e.description,
                            'guidance': e.correction_guidance} for e in self.exception_ids],
            'selectionReason': (_('Original baseline retained for safety')
                                if result['selection_reason'] == 'baseline_fallback'
                                else _('Original baseline already efficient')
                                if result['selection_reason'] == 'already_efficient'
                                else _('Equal walking distance with fewer picking visits')
                                if result['selection_reason'] == 'equal_distance_fewer_visits'
                                else _('Nearest neighbour with bounded 2-opt')),
            'budget': result['budget'],
            'actions': {'picking': self.picking_id.id or None,
                        'current': mode == 'current' or (mode == 'review' and self.state == 'applied'
                                                         and freshness['applicable']),
                        'historical': self.state in ('applied', 'archived', 'superseded'),
                        'apply': mode == 'review' and self.state == 'draft' and freshness['applicable']
                        and self.env.user.has_group(MODULE + '.group_manager')},
        }
        if map_data:
            payload['geometry'] = geometry(layout['nodes'], layout['edges'],
                                           [project(b, BIN_FIELDS) for b in layout['bins']],
                                           layout['start'], layout['finish'])
        for kind in ('original', 'suggested') if map_data else ('suggested',):
            route = result[kind]
            stops = [{
                'sequence': stop['sequence'], 'bin': project(stop['bin'], BIN_FIELDS),
                'arrivalM': stop['arrival_mm'] / 1000, 'cumulativeM': stop['cumulative_mm'] / 1000,
                'lines': [project(line, LINE_FIELDS) for line in stop['lines']],
            } for stop in route['stops']]
            payload[kind] = {'stops': stops}
            if map_data:
                payload[kind]['legs'] = [
                    {'sequence': leg['sequence'], 'from': leg['from_sequence'], 'to': leg['to_sequence'],
                     'nodes': [n['id'] for n in leg['nodes']], 'edges': [e['id'] for e in leg['edges']],
                     'distanceM': leg['mm'] / 1000, 'cumulativeM': leg['cumulative_mm'] / 1000}
                    for leg in route['legs']]
        return payload

    def _reference_snapshot(self):
        self._visual_access()
        if self.state not in ('applied', 'archived', 'superseded'):
            raise UserError(_('A historical reference requires a published or archived route.'))
        return self._historical_snapshot()

    def get_route_comparison(self):
        self._visual_access()
        if self.state in ('draft', 'blocked') or not self.calculation_succeeded:
            role(self.env, 'supervisor')
        if self.state == 'blocked' or not self.calculation_succeeded:
            return {'mode': 'blocked', 'exceptions': [
                {'code': e.code, 'message': e.description, 'guidance': e.correction_guidance}
                for e in self.exception_ids]}
        snapshot = self._historical_snapshot()
        mode = 'review' if self.state == 'draft' or (
            self.state == 'applied' and snapshot['freshness']['applicable']) else 'historical'
        return self._project_visualization(snapshot, mode, map_data=True)

    def get_historical_route_reference(self):
        return self._project_visualization(self._reference_snapshot(), 'historical', map_data=True)

    def get_picker_instructions(self):
        self._visual_access()
        try:
            snapshot = self._current_instructions()
        except AccessError:
            raise
        except UserError as error:
            return {'mode': 'unavailable', 'message': str(error),
                    'actions': {'historical': self.state in ('applied', 'archived', 'superseded'),
                                'picking': self.picking_id.id or None}}
        return self._project_visualization(snapshot, 'current')

    def action_compare_routes(self):
        self._visual_access()
        if self.state in ('draft', 'blocked') or not self.calculation_succeeded:
            role(self.env, 'supervisor')
        return action('route_comparison', self, _('Route Comparison'))

    def action_historical_route_reference(self):
        self._reference_snapshot()
        return action('route_reference', self, _('Historical Route Reference'))

    def action_open_picker_workstation(self):
        self._visual_access()
        self._current_instructions()
        return action('picker_workstation', self, _('Picker Workstation'))

    def _pick_list_payload(self, historical):
        if historical:
            return self._project_visualization(self._reference_snapshot(), 'historical')
        self._visual_access()
        return self._project_visualization(self._current_instructions(), 'current')

    def action_print_optimized_pick_list(self):
        self._pick_list_payload(historical=False)
        return self.env.ref(MODULE + '.action_report_optimized').report_action(self, config=False)

    def action_print_historical_pick_list(self):
        self._pick_list_payload(historical=True)
        return self.env.ref(MODULE + '.action_report_historical').report_action(self, config=False)


class PickingVisualization(models.Model):
    _inherit = 'stock.picking'

    def _visual_publication(self):
        self.ensure_one()
        role(self.env, 'user')
        self.check_access('read')
        plan = self.env['gt.pick.route.plan'].search([
            ('picking_id', '=', self.id), ('state', '=', 'applied')], limit=1)
        if not plan:
            raise UserError(_('No route is published for this picking.'))
        return plan

    def action_compare_published_route(self):
        return self._visual_publication().action_compare_routes()

    def action_open_current_workstation(self):
        return self._visual_publication().action_open_picker_workstation()

    def action_print_current_pick_route(self):
        return self._visual_publication().action_print_optimized_pick_list()
