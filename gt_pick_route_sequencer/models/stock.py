from odoo import api, fields, models, _
from odoo.exceptions import ValidationError
from .configuration import manager


class Warehouse(models.Model):
    _inherit='stock.warehouse'
    gt_route_layout_ids=fields.One2many('gt.pick.route.layout','warehouse_id')
    gt_active_route_layout_id=fields.Many2one('gt.pick.route.layout',compute='_active_route_layout')

    def _active_route_layout(self):
        layouts=self.env['gt.pick.route.layout'].search([('warehouse_id','in',self.ids),('state','=','active')])
        mapping={r.warehouse_id.id:r for r in layouts}
        for r in self: r.gt_active_route_layout_id=mapping.get(r.id)

    def action_route_layouts(self):
        self.ensure_one()
        self.check_access('read')
        return {'type':'ir.actions.act_window','name':_('Walking Layouts'),'res_model':'gt.pick.route.layout','view_mode':'list,form','domain':[('warehouse_id','=',self.id)],'context':{'default_warehouse_id':self.id,'default_company_id':self.company_id.id}}


class PickingType(models.Model):
    _inherit='stock.picking.type'
    gt_route_sequencing_enabled=fields.Boolean(default=False,copy=False)

    @api.model_create_multi
    def create(self, vals_list):
        if any(v.get('gt_route_sequencing_enabled') for v in vals_list): manager(self.env)
        return super().create(vals_list)

    def write(self, vals):
        if 'gt_route_sequencing_enabled' in vals: manager(self.env)
        return super().write(vals)

    @api.constrains('gt_route_sequencing_enabled','warehouse_id','code','default_location_src_id','show_entire_packs')
    def _route_eligibility(self):
        for r in self.filtered('gt_route_sequencing_enabled'):
            w=r.warehouse_id
            if r.show_entire_packs or not w or r.code not in ('internal','outgoing') or r==w.pack_type_id or r.default_location_src_id.usage!='internal':
                raise ValidationError(_('Enable only supported internal picking or outgoing operations with an internal warehouse source.'))
            if not self.env['stock.location'].search_count([('id','=',r.default_location_src_id.id),('id','child_of',w.view_location_id.id)]):
                raise ValidationError(_('Source location must belong to the configured warehouse.'))
