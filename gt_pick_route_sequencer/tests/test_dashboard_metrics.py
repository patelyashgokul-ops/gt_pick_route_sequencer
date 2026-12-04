from datetime import date, datetime, timedelta
from unittest.mock import patch

import pytz
import importlib.util
from pathlib import Path

from odoo import fields
from odoo.exceptions import AccessError, ValidationError
from odoo.tests.common import new_test_user

from .common import RouteCase
from . import test_routes
from ..models.pick_route_analytics import reporting_dates, totals, utc_boundary
from ..models import pick_route_analytics


class TestDashboard(RouteCase):
    fixture = test_routes.TestPickingRoutes.fixture
    generate = test_routes.TestPickingRoutes.generate
    stock_snapshot = test_routes.TestPickingRoutes.stock_snapshot

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.warehouse = cls.env['stock.warehouse'].create({'name': 'Dashboard isolated A', 'code': 'DSTA'})

    def analytics(self, user=None):
        return self.env['gt.pick.route.analytics'].with_user(user or self.manager)

    def resized(self, picking, layout, original, suggested, speed=1, *, publish=True):
        revision = layout.browse(layout.action_new_revision()['res_id'])
        height = (original - suggested) / 2
        width = suggested / 2 - height
        pairs = [(e.from_node_id.id, e.to_node_id.id) for e in revision.edge_ids]
        revision.edge_ids.unlink()
        for node in revision.node_ids:
            node.write({'x_coordinate': width if node.code in ('B', 'C') else 0,
                        'y_coordinate': height if node.code in ('A', 'B') else 0})
        revision.env['gt.pick.route.edge'].create([{'layout_id': revision.id, 'from_node_id': a, 'to_node_id': b} for a, b in pairs])
        revision.walking_speed_mps = speed
        revision.action_activate()
        plan = self.generate(picking)
        self.assertAlmostEqual(plan.original_distance_m, original)
        self.assertAlmostEqual(plan.suggested_distance_m, suggested)
        if publish:
            plan.action_apply_route()
        return plan, revision

    def test_reference_fixture_and_exact_drilldowns(self):
        picking, layout = self.fixture()
        earlier, layout = self.resized(picking, layout, 240, 190)
        latest, layout = self.resized(picking, layout, 300, 210)
        for line in picking.move_line_ids:
            self.env['stock.quant']._update_available_quantity(line.product_id, line.location_id, 1)
        picking2 = picking.copy()
        picking2.action_confirm()
        picking2.action_assign()
        second, _ = self.resized(picking2, layout, 200, 140, 2)
        # Use a genuine independent second warehouse and its real stock.
        old = self.warehouse
        self.warehouse = self.warehouse_a2
        try:
            picking3, layout3 = self.fixture()
            third, _ = self.resized(picking3, layout3, 500, 400, 1.25)
        finally:
            self.warehouse = old
        before = self.stock_snapshot(picking)
        data = self.analytics().get_dashboard()
        m = data['metrics']
        for key, value in dict(applied_pickings=3, pickings=3, publications=4,
                               original_m=1000, suggested_m=750, saved_m=250,
                               improvement=25, saved_seconds=200).items():
            self.assertAlmostEqual(m[key], value, msg=key)
        warehouses = {r['warehouse_id']: r for r in data['comparison']}
        self.assertEqual(warehouses[old.id]['saved_m'], 150)
        self.assertEqual(warehouses[old.id]['saved_seconds'], 120)
        self.assertEqual(warehouses[self.warehouse_a2.id]['improvement'], 20)
        self.assertEqual(sum(r['original_m'] for r in data['trend']), m['original_m'])
        self.assertEqual(sum(r['saved_seconds'] for r in data['trend']), m['saved_seconds'])
        action = self.analytics().get_drilldown({}, 'savings')
        self.assertEqual(set(action['domain'][0][2]), {latest.id, second.id, third.id})
        self.assertNotIn(earlier.id, action['domain'][0][2])
        self.assertEqual(set(self.analytics().get_drilldown({}, 'warehouse', old.id)['domain'][0][2]), {latest.id, second.id})
        trend_ids = set()
        for bucket in data['trend']:
            trend_ids.update(self.analytics().get_drilldown({}, 'trend', bucket['key'])['domain'][0][2])
        self.assertEqual(trend_ids, {latest.id, second.id, third.id})
        for kind, expected in [('publications', 4), ('applied_pickings', 3), ('generated', 4)]:
            self.assertEqual(len(self.analytics().get_drilldown({}, kind)['domain'][0][2]), expected)
        filtered = self.analytics().get_dashboard({'warehouse_ids': [old.id]})
        self.assertEqual(filtered['metrics']['saved_m'], 150)
        multi = self.analytics().get_dashboard({'warehouse_ids': [old.id, self.warehouse_a2.id]})
        self.assertEqual(multi['metrics']['saved_m'], 250)
        self.assertEqual(before, self.stock_snapshot(picking))

    def test_default_dates_presets_and_dst(self):
        today = date(2024, 3, 10)
        expected = {
            'today': (today, today), 'yesterday': (date(2024, 3, 9), date(2024, 3, 9)),
            'this_week': (date(2024, 3, 4), today),
            'last_week': (date(2024, 2, 26), date(2024, 3, 3)),
            'this_month': (date(2024, 3, 1), date(2024, 3, 31)),
            'last_month': (date(2024, 2, 1), date(2024, 2, 29)),
        }
        for preset, dates in expected.items():
            self.assertEqual(reporting_dates(preset, today), dates)
        self.assertEqual(reporting_dates('this_week', today, week_start=6), (today, date(2024, 3, 16)))
        self.assertEqual(reporting_dates('last_week', today, week_start=6), (date(2024, 3, 3), date(2024, 3, 9)))
        tz = pytz.timezone('America/New_York')
        for first, hours in [(date(2024, 3, 10), 23), (date(2024, 11, 3), 25)]:
            self.assertEqual((utc_boundary(first + timedelta(days=1), tz) - utc_boundary(first, tz)).total_seconds(), hours * 3600)
        self.manager.tz = 'Asia/Kolkata'
        scope = self.analytics()._get_reporting_scope({'period': 'custom', 'start': '2024-02-29', 'end': '2024-02-29'})
        self.assertEqual(scope['start'], datetime(2024, 2, 28, 18, 30))
        self.assertEqual(scope['end'], datetime(2024, 2, 29, 18, 30))
        default = self.analytics().get_dashboard()
        self.assertEqual(default['scope']['company_ids'], [self.company_a.id])
        self.assertTrue(default['interval']['first'].endswith('-01'))
        lang = self.env['res.lang']._lang_get(self.manager.lang)
        self.assertEqual(default['scope']['week_start'], int(lang.week_start) - 1)

    def test_parameter_and_role_rejections(self):
        for user in (self.reader,):
            with self.assertRaises(AccessError):
                self.analytics(user).get_dashboard()
        self.analytics(self.supervisor).get_dashboard()
        for values in ({'domain': []}, {'period': 'forever'}, {'company_ids': '1'}, {'company_ids': [True]},
                       {'period': 'today', 'start': 'invalid'},
                       {'warehouse_ids': [-1]}, {'period': 'custom', 'start': '2024-03-01', 'end': '2024-02-01'},
                       {'period': 'custom', 'start': 'x', 'end': 'x'}):
            with self.subTest(values=values), self.assertRaises(ValidationError):
                self.analytics().get_dashboard(values)
        for values in ({'company_ids': [self.company_b.id]}, {'warehouse_ids': [self.warehouse_b1.id]}):
            with self.assertRaises(AccessError):
                self.analytics().get_dashboard(values)
        with self.assertRaises(ValidationError):
            self.analytics().get_drilldown({}, 'sql')
        with self.assertRaises(AccessError):
            self.analytics().get_drilldown({}, 'activity', 999999)

    def test_draft_idempotence_archive_partial_and_quality(self):
        picking, layout = self.fixture()
        picking.move_line_ids[0].quantity = 0.5
        plan, layout = self.resized(picking, layout, 300, 210, publish=False)
        self.assertEqual(self.generate(picking), plan)
        plan.action_apply_route()
        stamp = plan.applied_at
        plan.action_apply_route()
        self.assertEqual(plan.applied_at, stamp)
        original = self.analytics().get_dashboard()['metrics']
        picking.move_line_ids[0].quantity = 0.25
        draft, layout = self.resized(picking, layout, 360, 240, publish=False)
        self.assertEqual(draft.distance_saved_m, 120)
        data = self.analytics().get_dashboard()
        self.assertEqual(data['metrics']['publications'], 1)
        self.assertEqual(data['metrics']['saved_m'], original['saved_m'])
        self.assertEqual(data['metrics']['saved_m'], 90)
        self.assertEqual(self.analytics().get_drilldown({}, 'savings')['domain'][0][2], plan.ids)
        self.assertEqual(data['metrics']['generated'], 2)
        self.assertEqual(data['metrics']['exceptions'], 2)
        self.assertEqual(data['exceptions'][0]['code'], 'PARTIAL_RESERVATION')
        self.assertEqual(len(self.analytics().get_drilldown({}, 'exceptions', ['PARTIAL_RESERVATION', 'warning'])['domain'][0][2]), 2)
        self.assertEqual(data['activity'][0]['id'], draft.id)
        plan.action_archive_route()
        self.assertEqual(self.analytics().get_dashboard()['metrics']['saved_m'], original['saved_m'])
        # Deliberate SQL damage tests the exclusion boundary, not fixture creation.
        self.cr.execute('UPDATE gt_pick_route_plan SET reporting_digest=%s WHERE id=%s', ['invalid', plan.id])
        plan.invalidate_recordset()
        data = self.analytics().get_dashboard()
        self.assertEqual(data['metrics']['excluded'], 1)
        self.assertEqual(data['metrics']['pickings'], 0)
        self.assertTrue(data['warnings'])

    def test_historical_cutoff_and_tie_breaking(self):
        picking, layout = self.fixture()
        with patch.object(fields.Datetime, 'now', return_value=datetime(2024, 1, 10, 12)):
            first = self.generate(picking)
            first.action_apply_route()
        picking.move_line_ids[0].quantity = 0.5
        with patch.object(fields.Datetime, 'now', return_value=datetime(2024, 2, 5, 12)):
            second = self.generate(picking)
            second.action_apply_route()
        jan = {'period': 'custom', 'start': '2024-01-01', 'end': '2024-01-31'}
        self.assertEqual(self.analytics().get_drilldown(jan, 'savings')['domain'][0][2], first.ids)
        full = dict(jan, end='2024-02-29')
        self.assertEqual(self.analytics().get_drilldown(full, 'savings')['domain'][0][2], second.ids)
        self.assertEqual(sum(r['saved_m'] for r in self.analytics().get_dashboard(full)['trend']), second.distance_saved_m)
        picking.move_line_ids[0].quantity = 0.25
        with patch.object(fields.Datetime, 'now', return_value=datetime(2024, 2, 5, 12)):
            third = self.generate(picking)
            third.action_apply_route()
        self.assertEqual(third.applied_at, second.applied_at)
        self.assertEqual(self.analytics().get_drilldown(full, 'savings')['domain'][0][2], third.ids)

    def test_restricted_stock_and_orphan_scope(self):
        picking, _ = self.fixture()
        plan = self.generate(picking)
        plan.action_apply_route()
        self.env['ir.access'].create({'name': 'Dashboard restricted picking',
            'model_id': self.env['ir.model']._get_id('stock.picking'),
            'operation': 'r', 'domain': str([('id', '!=', picking.id)])})
        self.assertEqual(self.analytics(self.supervisor).get_dashboard()['metrics']['publications'], 0)
        self.assertEqual(self.analytics(self.supervisor).get_drilldown({}, 'savings')['domain'][0][2], [])

    def test_multi_company_and_no_route_role(self):
        outsider = new_test_user(self.env, login='dashboard_stock_only', groups='stock.group_stock_user')
        with self.assertRaises(AccessError):
            self.analytics(outsider).get_dashboard()
        self.manager.write({'company_ids': [(4, self.company_b.id)]})
        b_manager = new_test_user(self.env, login='dashboard_company_b_manager',
            groups='gt_pick_route_sequencer.group_manager', company_id=self.company_b.id,
            company_ids=[(6, 0, [self.company_b.id])])
        original = self.env, self.manager, self.warehouse, self.company_a
        try:
            self.env = self.env['stock.picking'].with_context(allowed_company_ids=[self.company_b.id]).with_company(self.company_b).env
            self.manager = b_manager.with_context(allowed_company_ids=[self.company_b.id]).with_company(self.company_b)
            self.warehouse = self.warehouse_b1.with_env(self.env)
            self.company_a = self.company_b.with_env(self.env)
            picking, layout = self.fixture()
            picking.move_line_ids[0].quantity = 0.5
            plan, _ = self.resized(picking, layout, 3000, 2000)
        finally:
            self.env, self.manager, self.warehouse, self.company_a = original
        company_a = self.analytics(self.supervisor).get_dashboard()
        self.assertEqual(company_a['metrics']['publications'], 0)
        self.assertEqual(company_a['metrics']['exceptions'], 0)
        both = self.analytics().with_context(allowed_company_ids=[self.company_a.id, self.company_b.id])
        b = both.get_dashboard({'company_ids': [self.company_b.id]})
        self.assertEqual(b['metrics']['saved_m'], 1000)
        self.assertEqual(b['metrics']['publications'], 1)
        self.assertEqual(both.get_dashboard({'company_ids': [self.company_a.id, self.company_b.id]})['metrics']['saved_m'], 1000)
        with self.assertRaises(AccessError):
            both.get_dashboard({'company_ids': [self.company_a.id], 'warehouse_ids': [self.warehouse_b1.id]})

    def test_orphan_and_child_rule_isolation(self):
        picking, _ = self.fixture()
        plan = self.generate(picking)
        plan.action_apply_route()
        for line in picking.move_line_ids:
            self.env['stock.quant']._update_available_quantity(line.product_id, line.location_id, 1)
        second = picking.copy()
        second.action_confirm()
        second.action_assign()
        other_plan = self.generate(second)
        other_plan.action_apply_route()
        picking.action_cancel()
        picking.unlink()
        second.action_cancel()
        second.unlink()
        quants = self.env['stock.quant'].search([('location_id', 'child_of', self.warehouse.view_location_id.id)])
        for quant in quants:
            self.assertFalse(quant.reserved_quantity)
            self.env['stock.quant']._update_available_quantity(quant.product_id, quant.location_id, -quant.quantity,
                lot_id=quant.lot_id, package_id=quant.package_id, owner_id=quant.owner_id)
        self.warehouse.with_user(self.manager).write({'active': False})
        self.assertEqual(self.analytics(self.supervisor).get_dashboard()['metrics']['publications'], 0)
        self.assertEqual(set(self.analytics().get_drilldown({}, 'savings')['domain'][0][2]), {plan.id, other_plan.id})
        self.env['ir.access'].create({'name': 'Dashboard restricted child',
            'model_id': self.env['ir.model']._get_id('gt.pick.route.line'),
            'operation': 'r', 'domain': str([('plan_id', '!=', plan.id)])})
        self.assertEqual(self.analytics().get_dashboard()['metrics']['publications'], 1)
        self.assertEqual(self.analytics().get_drilldown({}, 'savings')['domain'][0][2], other_plan.ids)

    def test_zero_and_weighted_formulas(self):
        self.assertEqual(totals([])['improvement'], 0)
        self.assertEqual(totals([dict(original_mm=0, suggested_mm=0, saved_seconds=0)])['pickings'], 1)
        self.assertEqual(totals([dict(original_mm=100000, suggested_mm=50000, saved_seconds=50),
                                 dict(original_mm=900000, suggested_mm=810000, saved_seconds=90)])['improvement'], 14)
        self.assertEqual(totals([dict(original_mm=100000, suggested_mm=100000, saved_seconds=0)])['saved_m'], 0)
        self.assertEqual(totals([dict(original_mm=1000000001, suggested_mm=1000000000, saved_seconds=0.001)])['saved_m'], 0.001)

    def test_upgrade_projection_and_optional_demo(self):
        from odoo.tools.convert import convert_file
        picking, _ = self.fixture()
        plan = self.generate(picking)
        plan.action_apply_route()
        before, timestamp = self.stock_snapshot(picking), plan.applied_at
        self.cr.execute('UPDATE gt_pick_route_plan SET reporting_projection=NULL, reporting_digest=NULL WHERE id=%s', [plan.id])
        plan.invalidate_recordset()
        self.assertEqual(self.analytics().get_dashboard()['metrics']['excluded'], 1)
        path = Path(__file__).resolve().parents[1] / 'migrations/20.0.5.0.0/post-reporting.py'
        spec = importlib.util.spec_from_file_location('route_reporting_upgrade_test', path)
        migration = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(migration)
        migration.migrate(self.cr, '20.0.4.0.0')
        plan.invalidate_recordset()
        self.assertEqual(plan.applied_at, timestamp)
        self.assertEqual(self.analytics().get_dashboard()['metrics']['excluded'], 0)
        self.assertEqual(before, self.stock_snapshot(picking))
        with self.assertRaises(AccessError):
            plan.with_user(self.manager)._load_optional_demonstration()
        convert_file(self.env, 'gt_pick_route_sequencer', 'demo/pick_route_demo.xml', {}, mode='init', noupdate=True)
        demo = self.env.ref('gt_pick_route_sequencer.demo_reserved_picking')
        warehouse = demo.picking_type_id.warehouse_id
        data = self.analytics().get_dashboard({'warehouse_ids': [warehouse.id]})
        self.assertEqual(data['metrics']['generated'], 2)
        self.assertEqual(data['metrics']['publications'], 2)
        self.assertEqual(data['metrics']['pickings'], 1)
        self.assertEqual(data['metrics']['exceptions'], 3)
        self.assertEqual(data['metrics']['blocked'], 1)
        self.assertGreater(data['metrics']['saved_m'], 0)
        plan.with_env(self.env)._load_optional_demonstration()
        self.assertEqual(self.analytics().get_dashboard({'warehouse_ids': [warehouse.id]})['metrics']['publications'], 2)

    def test_recorded_blocked_attempt_and_inventory_safety(self):
        picking, layout = self.fixture()
        # A missing storage mapping is a real configuration failure, produced
        # through supported draft-revision edits, never an inserted fake result.
        draft = layout.browse(layout.action_new_revision()['res_id'])
        draft.bin_ids[0].unlink()
        draft.action_activate()
        before = self.stock_snapshot(picking)
        action = picking.action_generate_recorded_pick_route()
        blocked = picking.env['gt.pick.route.plan'].browse(action['res_id'])
        self.assertEqual(blocked.state, 'blocked')
        self.assertFalse(blocked.calculation_succeeded)
        self.assertTrue(blocked.exception_ids.filtered(lambda e: e.severity == 'blocking'))
        data = self.analytics().get_dashboard()
        self.assertEqual(data['metrics']['blocked'], 1)
        self.assertEqual(data['metrics']['generated'], 0)
        self.assertEqual(data['metrics']['publications'], 0)
        self.assertEqual(data['metrics']['saved_m'], 0)
        self.assertEqual(self.analytics().get_drilldown({}, 'blocked')['domain'][0][2], blocked.ids)
        blocked.action_archive_route()
        self.assertEqual(blocked.get_route_comparison()['mode'], 'blocked')
        with self.assertRaises(AccessError):
            blocked.with_user(self.reader).get_route_comparison()
        self.assertEqual(self.analytics().get_dashboard()['metrics']['blocked'], 1)
        self.assertEqual(before, self.stock_snapshot(picking))

    def test_persisted_zero_routes_and_period_filters(self):
        picking, layout = self.fixture()
        revision = layout.browse(layout.action_new_revision()['res_id'])
        revision.bin_ids.write({'node_id': revision.start_node_id.id})
        revision.action_activate()
        zero = self.generate(picking)
        zero.action_apply_route()
        data = self.analytics().get_dashboard()
        self.assertEqual(data['metrics']['original_m'], 0)
        self.assertEqual(data['metrics']['improvement'], 0)
        self.assertEqual(data['metrics']['pickings'], 1)
        for period in ('today', 'this_week', 'this_month'):
            self.assertEqual(self.analytics().get_dashboard({'period': period})['metrics']['publications'], 1)
        for period in ('yesterday', 'last_week', 'last_month'):
            self.assertEqual(self.analytics().get_dashboard({'period': period})['metrics']['publications'], 0)
        revision = revision.browse(revision.action_new_revision()['res_id'])
        revision.bin_ids.write({'node_id': revision.node_ids.filtered(lambda n: n.code == 'A').id})
        revision.action_activate()
        efficient = self.generate(picking)
        efficient.action_apply_route()
        data = self.analytics().get_dashboard()
        self.assertEqual(data['metrics']['original_m'], 20)
        self.assertEqual(data['metrics']['suggested_m'], 20)
        self.assertEqual(data['metrics']['saved_m'], 0)
        self.assertEqual(data['metrics']['pickings'], 1)
        self.assertEqual(self.analytics().get_drilldown({}, 'savings')['domain'][0][2], efficient.ids)

    def test_query_failure_is_not_zero_and_limit(self):
        with patch.object(type(self.analytics()), '_bounded', side_effect=RuntimeError('query unavailable')):
            with self.assertRaises(RuntimeError):
                self.analytics().get_dashboard()
        picking, _ = self.fixture()
        plan = self.generate(picking)
        plan.action_apply_route()
        with patch.object(pick_route_analytics, 'LIMIT', 0):
            with self.assertRaises(ValidationError):
                self.analytics().get_dashboard()
