from odoo.exceptions import AccessError, UserError, ValidationError

from . import test_routes
from .common import RouteCase
from ..models.visualization import MODULE, geometry


class TestRoutePresentation(RouteCase):
    fixture = test_routes.TestPickingRoutes.fixture
    generate = test_routes.TestPickingRoutes.generate
    stock_snapshot = test_routes.TestPickingRoutes.stock_snapshot

    def render(self, kind, plan, data=None, ids=None):
        html, output = plan.env['ir.actions.report']._render_qweb_html(
            MODULE + '.' + kind + '_pick_list', plan.ids if ids is None else ids, data=data)
        self.assertEqual(output, 'html')
        return html.decode()

    def test_preview_and_snapshot_geometry(self):
        picking, layout = self.fixture()
        preview = layout.get_layout_preview()
        self.assertEqual(preview['identity']['state'], 'active')
        self.assertEqual(preview['geometry']['bounds'], [0, 0, 10, 10])
        self.assertEqual(preview['geometry']['start'], preview['geometry']['finish'])
        with self.assertRaises(AccessError):
            layout.with_user(self.reader).get_layout_preview()
        plan = self.generate(picking)
        with self.assertRaises(AccessError):
            plan.with_user(self.reader).get_route_comparison()
        review = plan.with_user(self.supervisor).get_route_comparison()
        nodes = {row['id']: row['code'] for row in review['geometry']['nodes']}
        self.assertEqual([row['distanceM'] for row in review['original']['legs']], [10, 20, 10, 20])
        self.assertEqual([nodes[i] for i in review['original']['legs'][1]['nodes']][::2], ['A', 'C'])
        self.assertEqual([row['distanceM'] for row in review['suggested']['legs']], [10, 10, 10, 10])
        self.assertEqual((review['metrics']['originalM'], review['metrics']['suggestedM']), (60, 40))
        plan.action_apply_route()
        draft = layout.env[layout._name].browse(layout.action_new_revision()['res_id'])
        isolated = self.node(draft, 'Disconnected', -3, 7)
        draft.bin_ids.filtered(lambda row: row.location_id.name == 'B').node_id = isolated
        draft_preview = draft.get_layout_preview()
        self.assertTrue(draft_preview['warnings'])
        self.assertEqual(draft_preview['identity']['state'], 'draft')
        self.assertEqual(plan.get_historical_route_reference()['geometry'], review['geometry'])
        with self.assertRaises(ValidationError):
            geometry([], [], [], 1, 1)

    def test_current_reports_exact_rows_and_read_only(self):
        picking, layout = self.fixture()
        line = picking.move_line_ids[0]
        line.product_id.with_env(self.env).write({'name': 'Label <script>alert(3)</script>', 'default_code': 'P4-REF'})
        line.quantity = 0.5
        lot = self.env['stock.lot'].create({'name': 'P4 Tracking Detail', 'product_id': line.product_id.id,
                                            'company_id': picking.company_id.id})
        package = self.env['stock.package'].create({'name': 'P4 Source Package'})
        destination = self.env['stock.package'].create({'name': 'P4 Destination Package'})
        owner = self.env['res.partner'].create({'name': 'P4 Owner'})
        line.write({'lot_id': lot.id, 'package_id': package.id, 'result_package_id': destination.id, 'owner_id': owner.id})
        plan = self.generate(picking)
        plan.action_apply_route()
        before = self.stock_snapshot(picking)
        reader = plan.with_user(self.reader)
        current = reader.get_picker_instructions()
        self.assertEqual(current['mode'], 'current')
        locations = [stop['bin']['location_name'].split('/')[-1] for stop in current['suggested']['stops']]
        # The destination package changes Odoo's detailed-operation ordering to
        # C/B/A. Both directions now cost 40 m with three visits, so the original
        # Phase 2 selection policy requires retaining that actual baseline.
        self.assertEqual(locations, ['C', 'B', 'A'])
        self.assertEqual(plan.result_snapshot['suggested'], plan.result_snapshot['original'])
        self.assertEqual((current['metrics']['originalM'], current['metrics']['suggestedM']), (40, 40))
        self.assertEqual(plan.result_snapshot['selection_reason'], 'already_efficient')
        self.assertEqual(current['suggested']['stops'][-1]['lines'][0]['quantity'], 0.5)
        self.assertTrue(any(row['partial'] for row in current['coverage']))
        self.assertNotIn('geometry', current)
        self.assertNotIn('write_date', current['suggested']['stops'][0]['lines'][0])
        report = self.render('optimized', reader, {'historical': True})
        self.assertIn('Optimized Pick List', report)
        self.assertIn('Partial reservation', report)
        self.assertIn('P4-REF', report)
        for label in (lot.name, package.name, destination.name, owner.name):
            self.assertIn(label, report)
        self.assertIn('&lt;script&gt;alert(3)&lt;/script&gt;', report)
        self.assertNotIn('<script>alert(3)</script>', report)
        self.assertIn('HISTORICAL ROUTE', self.render('historical', reader, {'historical': False}))
        layout.get_layout_preview()
        reader.get_route_comparison()
        self.assertEqual(before, self.stock_snapshot(picking))
        self.assertFalse(plan.env.ref(MODULE + '.action_report_optimized').attachment)
        self.assertFalse(plan.env.ref(MODULE + '.action_report_optimized').attachment_use)

    def test_stale_started_and_batch_report_rejection(self):
        picking, _ = self.fixture()
        plan = self.generate(picking)
        self.assertEqual(plan.get_picker_instructions()['mode'], 'unavailable')
        with self.assertRaises(UserError):
            self.render('historical', plan)
        plan.action_apply_route()
        picking.move_line_ids[0].quantity = 0.5
        new = self.generate(picking)
        new.action_apply_route()
        self.assertEqual(plan.get_picker_instructions()['mode'], 'unavailable')
        for ids in ([plan.id], [new.id, plan.id], []):
            with self.subTest(ids=ids), self.assertRaises(UserError):
                self.render('optimized', plan, {'historical': True, 'report_type': 'html'}, ids=ids)
        picking.move_line_ids[0].picked = True
        self.assertIn('PICKING_ALREADY_STARTED', new.get_picker_instructions()['message'])
        self.assertIn('Stale snapshot', self.render('historical', new))

    def test_presentation_security_and_geometry_tampering(self):
        picking, _ = self.fixture()
        plan = self.generate(picking)
        plan.action_apply_route()
        outsider = self.reader.copy({'name': 'Other Company Picker', 'login': 'other_company_picker',
                                    'company_id': self.company_b.id,
                                    'company_ids': [(6, 0, [self.company_b.id])]})
        cross_company = plan.with_user(outsider).with_company(self.company_b)
        for target in (cross_company, plan.with_user(self.env.ref('base.public_user'))):
            for call in (target.get_route_comparison, target.get_picker_instructions,
                         target.get_historical_route_reference, lambda: self.render('optimized', target),
                         lambda: self.render('historical', target)):
                with self.assertRaises(AccessError):
                    call()
        self.env.cr.execute("UPDATE gt_pick_route_plan SET result_snapshot = '{}'::jsonb WHERE id = %s", [plan.id])
        plan.invalidate_recordset(['result_snapshot'])
        with self.assertRaises(ValidationError):
            plan.get_route_comparison()
        with self.assertRaises(UserError):
            self.render('optimized', plan)

    def test_repeated_shared_node_visits_and_zero_distance(self):
        picking, layout = self.fixture()
        draft = layout.env[layout._name].browse(layout.action_new_revision()['res_id'])
        draft.bin_ids.write({'node_id': draft.start_node_id.id})
        draft.action_activate()
        first = picking.move_line_ids[0]
        first.move_id.product_uom_qty = 2
        self.env['stock.quant']._update_available_quantity(first.product_id, first.location_id, 1)
        first.copy({'quantity': 1})
        plan = self.generate(picking)
        review = plan.get_route_comparison()
        self.assertEqual(review['metrics']['originalM'], 0)
        self.assertEqual(review['metrics']['suggestedM'], 0)
        original = review['original']['stops']
        suggested = review['suggested']['stops']
        self.assertEqual([row['sequence'] for row in original], [1, 2, 3, 4])
        self.assertEqual(original[0]['bin'], original[-1]['bin'])
        self.assertEqual(len({row['bin']['node_id'] for row in original}), 1)
        self.assertEqual(sum(len(row['lines']) for row in suggested), 4)
        self.assertTrue(all(not leg['edges'] and len(leg['nodes']) == 1
                            for leg in review['original']['legs']))
        plan.action_apply_route()
        self.assertIn('0.000', self.render('optimized', plan))
        picking.action_cancel()
        picking.unlink()
        reference = plan.get_historical_route_reference()
        self.assertEqual(reference['original'], review['original'])
        with self.assertRaises(AccessError):
            plan.with_user(self.reader).get_historical_route_reference()
