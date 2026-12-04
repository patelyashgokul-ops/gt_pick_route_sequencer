"""Verify existing evidence before projecting genuine historical publications."""
import logging
from odoo import api, SUPERUSER_ID
from odoo.exceptions import AccessError
from odoo.addons.gt_pick_route_sequencer.services.engine import RouteError
from odoo.addons.gt_pick_route_sequencer.models.route_plan import _CAPABILITY

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    env['gt.pick.route.plan'].search([('state', '=', 'blocked')])._lifecycle_write(
        {'calculation_succeeded': False}, _CAPABILITY)
    last = 0
    while True:
        plans = env['gt.pick.route.plan'].search([('id', '>', last), ('applied_at', '!=', False)], order='id', limit=100)
        if not plans:
            break
        for plan in plans:
            try:
                with cr.savepoint():
                    plan._prepare_reporting_projection()
            except (RouteError, AccessError):
                _logger.warning('Historical route %s excluded from analytics: integrity/access verification failed', plan.id)
        last = plans[-1].id
