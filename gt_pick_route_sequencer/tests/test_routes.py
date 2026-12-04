import copy
from unittest.mock import patch

from odoo.exceptions import AccessError, UserError

from .common import RouteCase
from ..services import engine


class TestPickingRoutes(RouteCase):
    def fixture(self, operation=None):
        manager = self.manager
        layout = self.layout()
        nodes = {code: self.node(layout, code, x, y) for code, x, y in
                 [('S', 0, 0), ('A', 0, 10), ('C', 10, 0), ('B', 10, 10)]}
        self.env['gt.pick.route.edge'].with_user(manager).create([
            {'layout_id': layout.id, 'from_node_id': nodes[a].id, 'to_node_id': nodes[b].id}
            for a, b in [('S', 'A'), ('A', 'B'), ('B', 'C'), ('C', 'S')]])
        locations = self.env['stock.location'].create([
            {'name': code, 'location_id': self.warehouse.lot_stock_id.id, 'usage': 'internal',
             'company_id': self.company_a.id} for code in ('A', 'C', 'B')])
        self.env['gt.pick.route.bin'].with_user(manager).create([
            {'name': loc.name, 'layout_id': layout.id, 'location_id': loc.id, 'node_id': nodes[loc.name].id}
            for loc in locations])
        layout.write({'start_node_id': nodes['S'].id, 'end_node_id': nodes['S'].id})
        layout.action_activate()
        operation = operation or self.warehouse.out_type_id
        operation.with_user(manager).write({'gt_route_sequencing_enabled': True})
        picking = self.env['stock.picking'].with_user(manager).create({
            'picking_type_id': operation.id, 'location_id': self.warehouse.lot_stock_id.id,
            'location_dest_id': self.env.ref('stock.stock_location_customers').id,
        })
        for location in locations:
            product = self.env['product.product'].create({'name': 'Product ' + location.name, 'is_storable': True})
            self.env['stock.quant']._update_available_quantity(product, location, 1)
            self.env['stock.move'].with_user(manager).create({
                'product_id': product.id, 'product_uom_qty': 1, 'uom_id': product.uom_id.id,
                'picking_id': picking.id, 'location_id': location.id, 'location_dest_id': picking.location_dest_id.id,
            })
        picking.action_confirm()
        picking.action_assign()
        self.assertEqual(picking.state, 'assigned')
        return picking, layout

    def generate(self, picking):
        action = picking.action_generate_pick_route()
        return self.env['gt.pick.route.plan'].with_user(self.manager).browse(action['res_id'])

    def stock_snapshot(self, picking):
        self.env.flush_all()
        return {
            'picking': picking.read(['state', 'write_date']),
            'moves': picking.move_ids.read(['state', 'sequence', 'quantity', 'product_uom_qty', 'picked']),
            'lines': picking.move_line_ids.read(['product_id', 'quantity', 'uom_id', 'location_id', 'location_dest_id',
                                               'lot_id', 'owner_id', 'package_id', 'result_package_id', 'picked']),
            'quants': self.env['stock.quant'].search([('product_id', 'in', picking.move_ids.product_id.ids)]).read(
                ['product_id', 'quantity', 'reserved_quantity', 'location_id', 'lot_id', 'owner_id', 'package_id']),
        }

    def test_reference_generation_publication_and_no_stock_effects(self):
        picking, layout = self.fixture()
        before = self.stock_snapshot(picking)
        plan = self.generate(picking)
        self.assertEqual((plan.original_distance_m, plan.suggested_distance_m, plan.distance_saved_m), (60, 40, 20))
        self.assertAlmostEqual(plan.saving_percentage, 100 / 3)
        self.assertEqual(plan.estimated_time_saved_seconds, 20)
        self.assertEqual(len(plan.line_ids), 6)
        self.assertEqual(len(plan.leg_ids), 8)
        self.assertEqual(before, self.stock_snapshot(picking))
        plan.action_apply_route()
        self.assertEqual(plan.state, 'applied')
        self.assertEqual(plan.applied_by, self.manager)
        self.assertEqual(before, self.stock_snapshot(picking))
        self.assertFalse(plan._current_instructions()['historical'])
        self.assertTrue(plan._historical_snapshot()['historical'])
        self.assertEqual(picking.action_current_pick_route()['res_id'], plan.id)

    def test_duplicate_generation_and_application(self):
        picking, _ = self.fixture()
        plan = self.generate(picking)
        self.assertEqual(self.generate(picking), plan)
        plan.action_apply_route()
        timestamp = plan.applied_at
        self.assertEqual(self.generate(picking), plan)
        plan.action_apply_route()
        self.assertEqual(plan.applied_at, timestamp)
        self.assertEqual(len(picking.gt_route_plan_ids), 1)

    def test_partial_coverage_and_revision_history(self):
        picking, _ = self.fixture()
        first = self.generate(picking)
        first.action_apply_route()
        picking.move_ids[0].write({'product_uom_qty': 10})
        self.assertEqual(first._check_route_freshness()['status'], 'stale')
        with self.assertRaises(UserError):
            first.action_current_instructions()
        with self.assertRaises(UserError):
            first.action_apply_route()
        new = self.generate(picking)
        self.assertEqual(new.revision, 2)
        self.assertEqual(first.state, 'applied')
        warning = new.exception_ids.filtered(lambda e: e.code == 'PARTIAL_RESERVATION')
        self.assertTrue(warning)
        row = new.coverage_ids.filtered(lambda c: c.required_quantity == 10)
        self.assertEqual((row.reserved_quantity, row.unreserved_quantity, row.coverage_percentage), (1, 9, 10))
        new.action_apply_route()
        self.assertEqual(first.state, 'superseded')
        self.assertEqual(first.superseded_by_id, new)
        self.assertEqual(first.original_distance_m, 60)
        with self.assertRaises(UserError):
            first.action_apply_route()

    def test_user_supervisor_permissions_and_snapshot_bypasses(self):
        picking, _ = self.fixture()
        with self.assertRaises(AccessError):
            picking.with_user(self.reader).action_generate_pick_route()
        plan = self.generate(picking.with_user(self.supervisor))
        self.assertEqual(plan.generated_by, self.supervisor)
        for user in (self.reader, self.supervisor):
            with self.assertRaises(AccessError):
                plan.with_user(user).action_apply_route()
        for record in (plan, plan.stop_ids[0], plan.line_ids[0], plan.leg_ids[0], plan.coverage_ids[0]):
            with self.assertRaises(AccessError):
                record.with_context(route_manager=True, skip_security=True).write({'snapshot': {}})
            with self.assertRaises(AccessError):
                record.unlink()
            with self.assertRaises(AccessError):
                self.env[record._name].with_user(self.manager).create({})
        with self.assertRaises(AccessError):
            plan.write({'state': 'applied'})
        with self.assertRaises(AccessError):
            plan.write({'line_ids': [(5, 0, 0)]})

    def test_disabled_draft_empty_and_started(self):
        picking, _ = self.fixture()
        picking.picking_type_id.with_user(self.manager).write({'gt_route_sequencing_enabled': False})
        with self.assertRaisesRegex(UserError, 'ROUTING_DISABLED'):
            self.generate(picking)
        picking.picking_type_id.with_user(self.manager).write({'gt_route_sequencing_enabled': True})
        picking.move_ids[0].picked = True
        with self.assertRaisesRegex(UserError, 'PICKING_ALREADY_STARTED'):
            self.generate(picking)
        picking.move_ids.picked = False
        picking.do_unreserve()
        with self.assertRaisesRegex(UserError, 'NO_RESERVED_OPERATIONS'):
            self.generate(picking)

    def test_cancelled_and_completed_freshness_standard_validation(self):
        picking, _ = self.fixture()
        plan = self.generate(picking)
        plan.action_apply_route()
        picking.move_ids.picked = True
        picking.button_validate()
        self.assertEqual(picking.state, 'done')
        self.assertEqual(plan.state, 'applied')
        self.assertEqual(plan._check_route_freshness()['status'], 'stale')
        with self.assertRaises(UserError):
            plan.action_current_instructions()
        self.assertEqual(plan.original_distance_m, 60)

    def test_cancelled_preserves_historical_evidence(self):
        picking, _ = self.fixture()
        plan = self.generate(picking)
        picking.action_cancel()
        self.assertEqual(plan._check_route_freshness()['status'], 'stale')
        self.assertTrue(plan._historical_snapshot()['historical'])
        self.assertFalse(plan.line_ids.stock_move_line_id)
        self.assertTrue(all(plan.line_ids.mapped('move_line_identity_snapshot')))

    def test_layout_change_and_disabled_freshness(self):
        picking, layout = self.fixture()
        plan = self.generate(picking)
        new = self.env['gt.pick.route.layout'].with_user(self.manager).browse(layout.action_new_revision()['res_id'])
        new.action_activate()
        self.assertEqual(plan._check_route_freshness()['status'], 'stale')
        newer = self.generate(picking)
        self.assertEqual(newer.layout_revision, 2)
        picking.picking_type_id.with_user(self.manager).write({'gt_route_sequencing_enabled': False})
        self.assertIn('ROUTING_DISABLED', newer._check_route_freshness()['reason_codes'])

    def test_missing_bin_and_unreachable_error(self):
        picking, layout = self.fixture()
        picking.move_line_ids[0].location_id = self.warehouse.lot_stock_id
        with self.assertRaisesRegex(UserError, 'MISSING_BIN_MAPPING'):
            self.generate(picking)
        self.assertFalse(picking.gt_route_plan_ids)

    def test_generation_rollback_on_programming_error(self):
        picking, _ = self.fixture()
        with patch.object(type(self.env['gt.pick.route.line']), '_insert', side_effect=RuntimeError('injected persistence failure')):
            with self.assertRaisesRegex(RuntimeError, 'injected'):
                self.generate(picking)
        self.assertFalse(picking.gt_route_plan_ids)

    def test_result_integrity_detects_sql_damage(self):
        picking, _ = self.fixture()
        plan = self.generate(picking)
        line = plan.line_ids[0]
        line.flush_recordset()
        self.cr.execute('UPDATE gt_pick_route_line SET reserved_quantity=99 WHERE id=%s', [line.id])
        self.env.invalidate_all()
        self.assertIn('ROUTE_INTEGRITY_FAILURE', plan._check_route_freshness()['reason_codes'])
        with self.assertRaises(UserError):
            plan.action_apply_route()

    def test_stock_access_rules_protect_parent_and_children(self):
        picking, _ = self.fixture()
        plan = self.generate(picking)
        records_to_check = (plan, plan.stop_ids, plan.line_ids, plan.leg_ids, plan.coverage_ids)
        self.env['ir.access'].create({'name': 'Fixture restrictive stock rule', 'model_id': self.env['ir.model']._get_id('stock.picking'),
                                      'operation': 'crud', 'domain': "[('id','!=',%s)]" % picking.id})
        for record in records_to_check:
            with self.assertRaises(AccessError):
                record.with_user(self.reader).read(['id'])
            self.assertFalse(self.env[record._name].with_user(self.reader).search([('id', 'in', record.ids)]))
        with self.assertRaises(AccessError):
            picking.with_user(self.manager).action_generate_pick_route()

    def test_archive_rejects_current_use(self):
        picking, _ = self.fixture()
        plan = self.generate(picking)
        plan.action_apply_route()
        plan.action_archive_route()
        self.assertEqual(plan.state, 'archived')
        with self.assertRaises(UserError):
            plan.action_current_instructions()
        self.assertEqual(self.generate(picking).revision, 2)

    def test_incoming_return_entire_pack_and_crosswarehouse_rejection(self):
        picking, _ = self.fixture()
        picking.return_id = picking.copy().id
        with self.assertRaisesRegex(UserError, 'UNSUPPORTED_OPERATION'):
            self.generate(picking)
        picking.return_id = False
        picking.move_line_ids[0].is_entire_pack = True
        with self.assertRaisesRegex(UserError, 'UNSUPPORTED_OPERATION'):
            self.generate(picking)
        picking.move_line_ids[0].is_entire_pack = False
        picking.move_line_ids[0].location_id = self.warehouse_a2.lot_stock_id
        with self.assertRaisesRegex(UserError, 'WAREHOUSE_MISMATCH'):
            self.generate(picking)

    def test_internal_picking(self):
        picking, _ = self.fixture(self.warehouse.int_type_id)
        picking.location_dest_id = self.warehouse.lot_stock_id
        picking.move_ids.location_dest_id = self.warehouse.lot_stock_id
        picking.move_line_ids.location_dest_id = self.warehouse.lot_stock_id
        plan = self.generate(picking)
        self.assertEqual(plan.state, 'draft')


class TestEngine(RouteCase):
    def test_pure_engine_zero_shared_repeated_and_integrity(self):
        source = {'layout': {'nodes': [{'id': 1, 'code': 'S', 'x': 0, 'y': 0}], 'edges': [],
                             'bins': [{'location_id': 1, 'location_name': 'A', 'node_id': 1, 'priority': 10},
                                      {'location_id': 2, 'location_name': 'B', 'node_id': 1, 'priority': 10}],
                             'start': 1, 'finish': 1, 'speed': 1},
                  'lines': [{'id': i, 'position': i, 'source_location_id': loc} for i, loc in enumerate([1, 2, 1], 1)]}
        result = engine.calculate(source)
        self.assertEqual(result['original']['mm'], 0)
        self.assertEqual(result['suggested']['mm'], 0)
        self.assertEqual(len(result['original']['stops']), 3)
        self.assertEqual(len(result['suggested']['stops']), 2)
        self.assertEqual(len(result['original']['legs']), 4)
        self.assertEqual(result, engine.calculate(copy.deepcopy(source)))
        damaged = copy.deepcopy(result)
        damaged['suggested']['stops'][0]['lines'].pop()
        with self.assertRaises(engine.RouteError):
            engine.validate(source, damaged)

    def test_engine_empty_missing_and_unreachable(self):
        with self.assertRaisesRegex(engine.RouteError, 'No positive'):
            engine.calculate({'layout': {'nodes': [], 'edges': []}, 'lines': []})
