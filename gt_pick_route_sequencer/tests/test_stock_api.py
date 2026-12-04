"""Stock API prerequisite probes; these are not route acceptance tests."""
from .common import RouteCase


class TestStockAPIPrerequisites(RouteCase):
    def reserved_picking(self, demand=10, available=6):
        product = self.env['product.product'].create({
            'name': 'Reservation API fixture', 'is_storable': True,
        })
        source = self.warehouse.lot_stock_id
        self.env['stock.quant']._update_available_quantity(product, source, available)
        picking = self.env['stock.picking'].with_user(self.manager).create({
            'picking_type_id': self.warehouse.out_type_id.id,
            'location_id': source.id,
            'location_dest_id': self.env.ref('stock.stock_location_customers').id,
        })
        move = self.env['stock.move'].with_user(self.manager).create({
            'product_id': product.id, 'product_uom_qty': demand,
            'uom_id': product.uom_id.id, 'picking_id': picking.id,
            'location_id': source.id, 'location_dest_id': picking.location_dest_id.id,
        })
        picking.action_confirm()
        picking.action_assign()
        return picking, move

    def test_partial_reservation_api(self):
        picking, move = self.reserved_picking()
        self.assertFalse(picking.env.su)
        self.assertEqual(move.state, 'partially_available')
        self.assertEqual(move.product_uom_qty, 10)
        self.assertEqual(sum(move.move_line_ids.mapped('quantity_product_uom')), 6)
        self.assertFalse(any(move.move_line_ids.mapped('picked')))
        self.assertEqual(move.move_line_ids.picking_id, picking)
        quants = self.env['stock.quant'].search([
            ('product_id', '=', move.product_id.id), ('location_id', '=', move.location_id.id),
        ])
        self.assertEqual(sum(quants.mapped('reserved_quantity')), 6)

    def test_unreservation_api(self):
        picking, move = self.reserved_picking()
        picking.do_unreserve()
        self.assertFalse(move.move_line_ids)
        self.assertEqual(move.product_uom_qty, 10)
        self.assertEqual(move.state, 'confirmed')
        quants = self.env['stock.quant'].search([('product_id', '=', move.product_id.id)])
        self.assertEqual(sum(quants.mapped('reserved_quantity')), 0)
        self.assertEqual(sum(quants.mapped('quantity')), 6)

    def test_uom_conversion_api(self):
        units = self.env.ref('uom.product_uom_unit')
        dozen = self.env['uom.uom'].create({
            'name': 'API fixture dozen', 'relative_uom_id': units.id, 'relative_factor': 12,
        })
        self.assertEqual(dozen._compute_quantity(0.5, units, rounding_method='HALF-UP'), 6)
        self.assertEqual(units._compute_quantity(6, dozen, round=False), 0.5)
        self.assertEqual(units.compare(6, 6), 0)

    def test_cancellation_releases_reservation_api(self):
        picking, move = self.reserved_picking()
        picking.action_cancel()
        self.assertEqual(picking.state, 'cancel')
        self.assertEqual(move.state, 'cancel')
        self.assertFalse(move.move_line_ids)
        quants = self.env['stock.quant'].search([('product_id', '=', move.product_id.id)])
        self.assertEqual(sum(quants.mapped('reserved_quantity')), 0)
        self.assertEqual(sum(quants.mapped('quantity')), 6)
