from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError

from .picking_adapter import role


class Picking(models.Model):
    _inherit = 'stock.picking'

    gt_route_plan_ids = fields.One2many('gt.pick.route.plan', 'picking_id', copy=False, groups='gt_pick_route_sequencer.group_user')
    gt_route_plan_count = fields.Integer(compute='_route_count', groups='gt_pick_route_sequencer.group_user')
    gt_current_route_plan_id = fields.Many2one('gt.pick.route.plan', compute='_route_publication',
                                              string='Published revision (check freshness before use)',
                                              groups='gt_pick_route_sequencer.group_user', copy=False)
    gt_route_eligibility_status = fields.Char(compute='_route_summary', groups='gt_pick_route_sequencer.group_user')
    gt_route_freshness_status = fields.Char(compute='_route_summary', groups='gt_pick_route_sequencer.group_user')
    gt_route_original_distance_m = fields.Float(compute='_route_summary', groups='gt_pick_route_sequencer.group_user')
    gt_route_suggested_distance_m = fields.Float(compute='_route_summary', groups='gt_pick_route_sequencer.group_user')
    gt_route_distance_saved_m = fields.Float(compute='_route_summary', groups='gt_pick_route_sequencer.group_user')
    gt_route_saving_percentage = fields.Float(compute='_route_summary', groups='gt_pick_route_sequencer.group_user')
    gt_route_estimated_time_saved = fields.Float(compute='_route_summary', groups='gt_pick_route_sequencer.group_user')
    gt_route_exception_count = fields.Integer(compute='_route_summary', groups='gt_pick_route_sequencer.group_user')

    def _route_count(self):
        counts = dict(self.env['gt.pick.route.plan']._read_group([('picking_id', 'in', self.ids)], ['picking_id'], ['__count']))
        for picking in self:
            picking.gt_route_plan_count = counts.get(picking, 0)

    def _route_publication(self):
        plans = self.env['gt.pick.route.plan'].search([('picking_id', 'in', self.ids), ('state', '=', 'applied')])
        mapping = {p.picking_id.id: p for p in plans}
        for picking in self:
            picking.gt_current_route_plan_id = mapping.get(picking.id)

    def _route_summary(self):
        for picking in self:
            plan = picking.gt_current_route_plan_id
            assessment = plan._check_route_freshness() if plan else None
            valid = bool(assessment and assessment['applicable'])
            picking.gt_route_eligibility_status = ('Checked when generating or publishing; routing enabled'
                                                   if picking.picking_type_id.gt_route_sequencing_enabled else 'Routing disabled')
            picking.gt_route_freshness_status = assessment['status'] if assessment else 'No published route'
            picking.gt_route_original_distance_m = plan.original_distance_m if valid else 0
            picking.gt_route_suggested_distance_m = plan.suggested_distance_m if valid else 0
            picking.gt_route_distance_saved_m = plan.distance_saved_m if valid else 0
            picking.gt_route_saving_percentage = plan.saving_percentage if valid else 0
            picking.gt_route_estimated_time_saved = plan.estimated_time_saved_seconds if valid else 0
            picking.gt_route_exception_count = len(plan.exception_ids) if plan else 0

    @api.model_create_multi
    def create(self, vals_list):
        if any(any(key.startswith('gt_route_') or key == 'gt_current_route_plan_id' for key in vals) for vals in vals_list):
            raise AccessError('Route relationships and metrics are controlled by the route workflow.')
        return super().create(vals_list)

    def write(self, vals):
        if any(key.startswith('gt_route_') or key == 'gt_current_route_plan_id' for key in vals):
            raise AccessError('Route relationships and metrics are controlled by the route workflow.')
        return super().write(vals)

    def action_generate_pick_route(self):
        self.ensure_one()
        role(self.env, 'supervisor')
        self.check_access('read')
        return self.env['gt.pick.route.plan']._generate(self)._review_action()

    def action_generate_recorded_pick_route(self):
        self.ensure_one()
        role(self.env, 'supervisor')
        self.check_access('read')
        return self.env['gt.pick.route.plan']._generate_recorded(self)._review_action()

    def action_current_pick_route(self):
        self.ensure_one()
        role(self.env, 'user')
        self.check_access('read')
        self.invalidate_recordset(['gt_current_route_plan_id'])
        plan = self.gt_current_route_plan_id
        if not plan:
            raise UserError('No route is published for this picking.')
        return plan.action_current_instructions()

    def action_pick_route_history(self):
        self.ensure_one()
        role(self.env, 'user')
        self.check_access('read')
        return {'type': 'ir.actions.act_window', 'name': 'Route Revision History', 'res_model': 'gt.pick.route.plan',
                'view_mode': 'list,form', 'domain': [('picking_id', '=', self.id)]}

    def action_pick_route_exceptions(self):
        self.ensure_one()
        role(self.env, 'user')
        self.check_access('read')
        return {'type': 'ir.actions.act_window', 'name': 'Historical Route Exceptions',
                'res_model': 'gt.pick.route.exception', 'view_mode': 'list,form',
                'domain': [('picking_id', '=', self.id)]}
