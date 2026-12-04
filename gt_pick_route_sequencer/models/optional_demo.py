"""Optional installation demonstration, created through actual stock services."""
from odoo import api, models
from odoo.exceptions import AccessError


class DemoRoutes(models.Model):
    _inherit = 'gt.pick.route.plan'

    @api.model
    def _load_optional_demonstration(self):
        if not self.env.su:
            raise AccessError('Demonstration loading is restricted to the installation administrator.')
        module = 'gt_pick_route_sequencer'
        if self.env.ref(module + '.demo_reserved_picking', raise_if_not_found=False):
            return
        layout = self.env.ref(module + '.demo_layout')
        env = self.with_company(layout.company_id).env
        if layout.state == 'draft':
            layout.action_activate()
        operation = layout.warehouse_id.out_type_id
        operation.gt_route_sequencing_enabled = True
        picking = env['stock.picking'].create({
            'picking_type_id': operation.id, 'location_id': layout.warehouse_id.lot_stock_id.id,
            'location_dest_id': env.ref('stock.stock_location_customers').id,
            'origin': 'Optional Golok Technology route demonstration',
        })
        env['ir.model.data'].create({'module': module, 'name': 'demo_reserved_picking',
                                    'model': 'stock.picking', 'res_id': picking.id, 'noupdate': True})
        for code in ('1_1', '3_4', '1_4'):
            location = env.ref(module + '.demo_location_' + code)
            product = env['product.product'].create({'name': 'Route Demonstration Bin ' + code,
                                                     'is_storable': True})
            env['stock.quant']._update_available_quantity(product, location, 1)
            env['stock.move'].create({'picking_id': picking.id, 'product_id': product.id,
                'product_uom_qty': 2, 'uom_id': product.uom_id.id,
                'location_id': location.id, 'location_dest_id': picking.location_dest_id.id})
        picking.action_confirm()
        picking.action_assign()
        first = env['gt.pick.route.plan']._generate(picking)
        first.action_apply_route()
        picking.move_line_ids[0].quantity = 0.5
        second = env['gt.pick.route.plan']._generate(picking)
        second.action_apply_route()
        operation.gt_route_sequencing_enabled = False
        try:
            env['gt.pick.route.plan']._generate_recorded(picking)
        finally:
            operation.gt_route_sequencing_enabled = True
