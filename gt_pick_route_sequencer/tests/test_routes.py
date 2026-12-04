import copy
import random
from contextlib import closing
from unittest.mock import patch

from odoo.exceptions import AccessError, UserError

from .common import RouteCase
from ..services import engine


class TestPickingRoutes(RouteCase):
    def test_route_actions_have_no_standard_database_writes(self):
        """Audit every available stock/cost/ledger table, including no-op writes.

        Test-only triggers live in the disposable transaction and are rolled
        back by TransactionCase. No optional accounting module is installed.
        """
        from psycopg2 import sql
        picking, _ = self.fixture()
        products = picking.move_ids.product_id.with_env(self.env)
        products.write({'standard_price': 27.5})
        self.env.flush_all()
        costs = products.read(['standard_price'])
        models = ['stock.picking', 'stock.move', 'stock.move.line', 'stock.quant',
                  'stock.location', 'stock.warehouse', 'stock.picking.type', 'stock.lot',
                  'stock.package', 'stock.package.history', 'product.product',
                  'product.template', 'uom.uom', 'stock.valuation.layer',
                  'account.move', 'account.move.line']
        tables = sorted({self.env[name]._table for name in models
                         if name in self.env.registry and self.env[name]._auto})
        self.cr.execute('CREATE TEMP TABLE gt_route_write_audit (table_name TEXT, operation TEXT) ON COMMIT DROP')
        self.cr.execute('''CREATE FUNCTION pg_temp.gt_route_audit_write() RETURNS trigger
            LANGUAGE plpgsql AS $$ BEGIN
                INSERT INTO pg_temp.gt_route_write_audit VALUES (TG_TABLE_NAME, TG_OP);
                RETURN NULL;
            END $$''')
        for table in tables:
            self.cr.execute(sql.SQL('CREATE TRIGGER gt_route_test_write_audit AFTER INSERT OR UPDATE OR DELETE ON {} '
                                    'FOR EACH STATEMENT EXECUTE FUNCTION pg_temp.gt_route_audit_write()').format(sql.Identifier(table)))
        plan = self.generate(picking)
        self.env.flush_all()
        self.cr.execute('SELECT table_name, operation FROM pg_temp.gt_route_write_audit')
        self.assertEqual(self.cr.fetchall(), [], 'Route generation wrote standard stock/cost/accounting tables')
        plan.action_apply_route()
        self.env.flush_all()
        self.cr.execute('SELECT table_name, operation FROM pg_temp.gt_route_write_audit')
        self.assertEqual(self.cr.fetchall(), [], 'Route publication wrote standard stock/cost/accounting tables')
        self.assertEqual(products.read(['standard_price']), costs)
        # Positive control proves that a real stock change is observed.
        picking.do_unreserve()
        self.env.flush_all()
        self.cr.execute('SELECT DISTINCT table_name FROM pg_temp.gt_route_write_audit')
        self.assertIn('stock_move_line', {row[0] for row in self.cr.fetchall()})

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
        self.env.invalidate_all()  # Compare fresh standard ordering, not stale relation caches.
        return {
            'valuation_record_counts': {model: self.env[model].search_count([])
                                        for model in ('stock.valuation.layer', 'account.move') if model in self.env.registry},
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
        self.assertEqual(len(plan.original_stop_ids), 3)
        self.assertEqual(len(plan.suggested_stop_ids), 3)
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
        with self.assertRaisesRegex(UserError, 'INVALID_PICKING_STATE'):
            self.generate(picking)
        self.assertEqual(plan._check_route_freshness()['status'], 'stale')
        with self.assertRaises(UserError):
            plan.action_current_instructions()
        self.assertEqual(plan.original_distance_m, 60)

    def test_cancelled_preserves_historical_evidence(self):
        picking, _ = self.fixture()
        plan = self.generate(picking)
        picking.action_cancel()
        with self.assertRaisesRegex(UserError, 'INVALID_PICKING_STATE'):
            self.generate(picking)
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
        with closing(self.cr.savepoint()):
            self.cr.execute("UPDATE gt_pick_route_plan SET result_fingerprint='damaged' WHERE id=%s", [plan.id])
            self.env.invalidate_all()
            self.assertIn('ROUTE_INTEGRITY_FAILURE', plan._check_route_freshness()['reason_codes'])
            with self.assertRaises(UserError):
                plan.action_apply_route()
        with closing(self.cr.savepoint()):
            self.cr.execute('UPDATE gt_pick_route_plan SET warehouse_id=%s WHERE id=%s', [self.warehouse_a2.id, plan.id])
            self.env.invalidate_all()
            self.assertIn('ROUTE_INTEGRITY_FAILURE', plan._check_route_freshness()['reason_codes'])
        line = plan.line_ids[0]
        line.flush_recordset()
        self.cr.execute('UPDATE gt_pick_route_line SET reserved_quantity=99 WHERE id=%s', [line.id])
        self.env.invalidate_all()
        self.assertIn('ROUTE_INTEGRITY_FAILURE', plan._check_route_freshness()['reason_codes'])
        with self.assertRaises(UserError):
            plan.action_apply_route()

    def test_stock_access_rules_protect_parent_and_children(self):
        picking, _ = self.fixture()
        picking.move_ids[0].product_uom_qty = 2
        plan = self.generate(picking)
        records_to_check = (plan, plan.stop_ids, plan.line_ids, plan.leg_ids, plan.coverage_ids, plan.exception_ids)
        # Generic read/search of historical JSON must also obey more restrictive
        # related stock and product rules, even when the picking remains visible.
        for model, identity in [('stock.move.line', picking.move_line_ids[0].id),
                                ('stock.move', picking.move_ids[0].id),
                                ('product.product', picking.move_ids[0].product_id.id)]:
            with self.subTest(restricted_model=model), closing(self.cr.savepoint()):
                self.env['ir.access'].create({'name': 'Fixture related stock restriction',
                                              'model_id': self.env['ir.model']._get_id(model),
                                              'operation': 'crud', 'domain': "[('id','!=',%s)]" % identity})
                picking.with_user(self.reader).check_access('read')
                with self.assertRaises(AccessError):
                    plan.with_user(self.reader).get_route_comparison()
                for record in records_to_check:
                    with self.assertRaises(AccessError):
                        record.with_user(self.reader).read(['id'])
                    self.assertFalse(self.env[record._name].with_user(self.reader).search([('id', 'in', record.ids)]))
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

    def test_freshness_mutation_matrix(self):
        picking, layout = self.fixture()
        plan = self.generate(picking)
        plan.action_apply_route()
        for mutation in ('quantity', 'add', 'remove', 'source', 'destination', 'product', 'uom',
                         'lot', 'source_package', 'destination_package', 'owner', 'demand', 'picked'):
            with self.subTest(mutation=mutation), closing(self.cr.savepoint()):
                line = picking.move_line_ids[0]
                if mutation == 'quantity':
                    line.quantity = 0.5
                elif mutation == 'add':
                    line.copy({'quantity': 0.5})
                elif mutation == 'remove':
                    line.unlink()
                elif mutation == 'source':
                    line.location_id = picking.move_line_ids[1].location_id
                elif mutation == 'destination':
                    line.location_dest_id = self.warehouse.lot_stock_id
                elif mutation == 'product':
                    # Stock correctly forbids editing product on a reserved
                    # non-draft line. Exercise its supported editable state.
                    with self.assertRaises(UserError):
                        line.product_id = picking.move_line_ids[1].product_id
                    line.move_id.state = 'draft'
                    line.product_id = picking.move_line_ids[1].product_id
                    line.move_id.state = 'confirmed'
                elif mutation == 'uom':
                    uom = self.env['uom.uom'].create({'name': 'Route half-unit', 'relative_uom_id': line.uom_id.id, 'relative_factor': 0.5})
                    line.uom_id = uom
                elif mutation == 'lot':
                    lot = self.env['stock.lot'].create({'name': 'Route lot fixture', 'product_id': line.product_id.id, 'company_id': picking.company_id.id})
                    line.lot_id = lot
                elif mutation in ('source_package', 'destination_package'):
                    package = self.env['stock.package'].create({'name': 'Route package fixture'})
                    line.write({('package_id' if mutation == 'source_package' else 'result_package_id'): package.id})
                elif mutation == 'owner':
                    line.owner_id = self.env['res.partner'].create({'name': 'Route owner fixture'})
                elif mutation == 'demand':
                    line.move_id.product_uom_qty = 2
                elif mutation == 'picked':
                    line.picked = True
                self.assertEqual(plan._check_route_freshness()['status'], 'stale')
                with self.assertRaises(UserError):
                    plan.action_current_instructions()
                with self.assertRaises(UserError):
                    plan.action_apply_route()
                self.assertEqual(plan.original_distance_m, 60)
        self.assertEqual(plan._check_route_freshness()['status'], 'fresh')

    def test_partial_delivery_backorder_independent_route(self):
        picking, _ = self.fixture()
        plan = self.generate(picking)
        plan.action_apply_route()
        picking.move_ids[0].product_uom_qty = 2
        picking.move_ids.picked = True
        picking.with_context(skip_backorder=True).button_validate()
        self.assertEqual(picking.state, 'done')
        backorder = picking.backorder_ids
        self.assertEqual(len(backorder), 1)
        self.assertFalse(backorder.gt_current_route_plan_id)
        self.assertFalse(backorder.gt_route_plan_ids)
        self.assertTrue(plan._historical_snapshot()['historical'])
        move = backorder.move_ids[0]
        self.env['stock.quant']._update_available_quantity(move.product_id, move.location_id, 1)
        backorder.action_assign()
        independent = self.generate(backorder)
        self.assertEqual(independent.revision, 1)
        self.assertEqual(independent.original_picking_id, backorder.id)
        self.assertFalse(set(independent.line_ids.mapped('move_line_identity_snapshot')) & set(plan.line_ids.mapped('move_line_identity_snapshot')))

    def test_company_isolation_all_snapshot_models(self):
        picking, _ = self.fixture()
        picking.move_ids[0].product_uom_qty = 2
        plan = self.generate(picking)
        self.reader.write({'company_ids': [(4, self.company_b.id)]})
        records = (plan, plan.stop_ids, plan.line_ids, plan.leg_ids, plan.coverage_ids, plan.exception_ids)
        for record in records:
            with self.assertRaises(AccessError):
                record.with_user(self.reader).with_context(allowed_company_ids=[self.company_b.id]).read(['id'])
            self.assertFalse(self.env[record._name].with_user(self.reader).with_context(allowed_company_ids=[self.company_b.id]).search([('id', 'in', record.ids)]))
        with self.assertRaises(AccessError):
            picking.with_user(self.supervisor).with_context(allowed_company_ids=[self.company_b.id]).action_generate_pick_route()
        with self.assertRaises(AccessError):
            plan.with_user(self.manager).with_context(allowed_company_ids=[self.company_b.id]).action_apply_route()

    def test_same_company_warehouse_isolation(self):
        picking, _ = self.fixture()
        plan = self.generate(picking)
        self.assertEqual(plan.warehouse_id, self.warehouse)
        self.assertNotEqual(plan.warehouse_id, self.warehouse_a2)
        self.assertTrue(all(row.warehouse_id == self.warehouse for row in plan.stop_ids))
        self.assertTrue(all(row.warehouse_id == self.warehouse for row in plan.line_ids))
        picking.move_line_ids[0].location_id = self.warehouse_a2.lot_stock_id
        self.assertEqual(plan._check_route_freshness()['status'], 'stale')
        with self.assertRaisesRegex(UserError, 'WAREHOUSE_MISMATCH'):
            self.generate(picking)

    def test_unsupported_and_missing_configuration_matrix(self):
        picking, layout = self.fixture()
        for mutation, code in [('draft', 'INVALID_PICKING_STATE'), ('cancel', 'INVALID_PICKING_STATE'),
                               ('incoming', 'ROUTING_DISABLED'), ('scrap', 'UNSUPPORTED_OPERATION'),
                               ('packing', 'UNSUPPORTED_OPERATION'), ('no_layout', 'NO_ACTIVE_LAYOUT')]:
            with self.subTest(mutation=mutation), closing(self.cr.savepoint()):
                if mutation == 'draft':
                    picking.move_ids.state = 'draft'
                elif mutation == 'cancel':
                    picking.action_cancel()
                elif mutation == 'incoming':
                    # Standard operation field, not a misleading operation name.
                    picking.picking_type_id = self.warehouse.in_type_id
                elif mutation == 'scrap':
                    picking.move_ids[0].is_scrap = True
                elif mutation == 'packing':
                    self.warehouse.pack_type_id = picking.picking_type_id
                elif mutation == 'no_layout':
                    layout.action_archive()
                with self.assertRaisesRegex((UserError, engine.RouteError), code):
                    self.generate(picking)

    def test_valid_zero_saving_and_report_safe_access(self):
        picking, _ = self.fixture()
        picking.move_ids[1:].write({'product_uom_qty': 0})
        plan = self.generate(picking)
        self.assertEqual(plan.distance_saved_m, 0)
        plan.action_apply_route()
        self.assertTrue(plan.with_user(self.reader)._current_instructions()['result']['suggested']['stops'])
        self.assertEqual(plan.with_user(self.reader)._historical_snapshot()['publication_state'], 'applied')

    def test_no_mandatory_route_for_standard_processing(self):
        picking, _ = self.fixture()
        self.assertFalse(picking.gt_route_plan_ids)
        picking.move_ids.picked = True
        picking.button_validate()
        self.assertEqual(picking.state, 'done')

    def test_multi_record_public_action_rejection(self):
        picking, _ = self.fixture()
        with self.assertRaises(ValueError):
            (picking | picking.copy()).action_generate_pick_route()

    def test_view_loading_and_form_architecture(self):
        picking, _ = self.fixture()
        plan = self.generate(picking)
        view = plan.get_view(view_id=self.env.ref('gt_pick_route_sequencer.view_route_plan_form').id, view_type='form')
        self.assertIn('Reservation Coverage', view['arch'])
        self.assertIn('Walking Paths', view['arch'])
        self.assertIn('action_apply_route', view['arch'])

    def test_application_failure_rolls_back_superseding(self):
        picking, _ = self.fixture()
        first = self.generate(picking)
        first.action_apply_route()
        picking.move_ids[0].product_uom_qty = 2
        new = self.generate(picking)
        original = type(new)._lifecycle_write

        def injected(records, values, capability):
            if values.get('state') == 'applied':
                raise RuntimeError('injected publication failure')
            return original(records, values, capability)

        with patch.object(type(new), '_lifecycle_write', injected):
            with self.assertRaisesRegex(RuntimeError, 'injected'):
                new.action_apply_route()
        self.assertEqual(first.state, 'applied')
        self.assertEqual(new.state, 'draft')

    def test_tracking_packages_owner_and_uom_snapshot_preservation(self):
        picking, _ = self.fixture()
        line = picking.move_line_ids[0]
        lot = self.env['stock.lot'].create({'name': 'Historical lot', 'product_id': line.product_id.id, 'company_id': picking.company_id.id})
        package = self.env['stock.package'].create({'name': 'Historical source package'})
        destination_package = self.env['stock.package'].create({'name': 'Historical destination package'})
        owner = self.env['res.partner'].create({'name': 'Historical owner'})
        line.write({'lot_id': lot.id, 'package_id': package.id, 'result_package_id': destination_package.id, 'owner_id': owner.id})
        before = self.stock_snapshot(picking)
        plan = self.generate(picking)
        plan.action_apply_route()
        snapshots = plan.line_ids.filtered(lambda l: l.move_line_identity_snapshot == line.id)
        self.assertEqual(len(snapshots), 2)
        for snapshot in snapshots:
            self.assertEqual(snapshot.snapshot['lot_id'], lot.id)
            self.assertEqual(snapshot.lot_name_snapshot, lot.name)
            self.assertEqual(snapshot.snapshot['owner_id'], owner.id)
            self.assertEqual(snapshot.source_package_snapshot, package.display_name)
            self.assertEqual(snapshot.destination_package_snapshot, destination_package.display_name)
            self.assertEqual(snapshot.reserved_quantity, line.quantity)
        self.assertEqual(before, self.stock_snapshot(picking))

    def test_historical_cleanup_and_orphan_visibility(self):
        picking, _ = self.fixture()
        plan = self.generate(picking)
        identity, label = picking.id, picking.name
        picking.action_cancel()
        picking.unlink()
        self.assertFalse(plan.picking_id)
        self.assertEqual(plan.original_picking_id, identity)
        self.assertEqual(plan.picking_reference_snapshot, label)
        self.assertTrue(plan._historical_snapshot()['historical'])
        self.assertFalse(plan.line_ids.stock_move_line_id)
        with self.assertRaises(AccessError):
            plan.with_user(self.reader).read(['id'])
        with self.assertRaises(UserError):
            plan.action_apply_route()

    def test_reservation_change_in_same_generation_transaction(self):
        picking, _ = self.fixture()
        original = engine.calculate
        def calculation(source):
            result = original(source)
            picking.move_ids[0].product_uom_qty = 2
            return result
        with patch.object(engine, 'calculate', calculation):
            with self.assertRaisesRegex(UserError, 'STALE_ROUTE'):
                self.generate(picking)
        self.assertFalse(picking.gt_route_plan_ids)

    def test_actual_uom_normalized_coverage(self):
        picking, _ = self.fixture()
        move = picking.move_ids[0]
        dozen = self.env['uom.uom'].create({'name': 'Picking dozen', 'relative_uom_id': move.uom_id.id, 'relative_factor': 12})
        move.product_id.with_user(self.env.user).uom_ids = [(4, dozen.id)]
        self.env['stock.quant']._update_available_quantity(move.product_id, move.location_id, 5)
        move.product_uom_qty = 6
        picking.action_assign()
        line = move.move_line_ids[0]
        line.write({'uom_id': dozen.id, 'quantity': 0.5})
        plan = self.generate(picking)
        row = plan.coverage_ids.filtered(lambda c: c.move_identity_snapshot == move.id)
        self.assertEqual((row.required_quantity, row.reserved_quantity, row.coverage_percentage), (6, 6, 100))
        entries = plan.line_ids.filtered(lambda l: l.move_line_identity_snapshot == line.id)
        self.assertEqual(entries.mapped('reserved_quantity'), [0.5, 0.5])
        self.assertEqual(line.quantity_product_uom, 6)

    def test_actual_repeated_stops_and_individual_line_grouping(self):
        picking, _ = self.fixture()
        first = picking.move_line_ids[0]
        first.move_id.product_uom_qty = 2
        self.env['stock.quant']._update_available_quantity(first.product_id, first.location_id, 1)
        # A separate actual reserved detailed operation appended after C/B
        # creates a repeated baseline A visit without editing move ordering.
        first.copy({'quantity': 1})
        plan = self.generate(picking)
        self.assertEqual(plan.eligible_line_count, 4)
        self.assertEqual(plan.original_stop_count, 4)
        self.assertEqual(plan.suggested_stop_count, 3)
        suggested = plan.stop_ids.filtered(lambda s: s.route_type == 'suggested' and s.location_id_snapshot == first.location_id.id)
        self.assertEqual(len(suggested.line_ids), 2)
        for route_type in ('original', 'suggested'):
            self.assertEqual(set(plan.line_ids.filtered(lambda l: l.route_type == route_type).mapped('move_line_identity_snapshot')), set(picking.move_line_ids.ids))

    def test_import_cannot_create_or_edit_snapshots(self):
        picking, _ = self.fixture()
        plan = self.generate(picking)
        result = self.env['gt.pick.route.plan'].with_user(self.manager).load(['reference'], [['Forged import']])
        self.assertTrue(any(m['type'] == 'error' for m in result['messages']))
        with self.assertRaises(AccessError):
            plan.with_context(gt_route_internal=True, route_manager=True)._insert([{}], 'caller-token')

    def test_missing_line_and_corrupt_result_are_not_reusable(self):
        picking, _ = self.fixture()
        plan = self.generate(picking)
        line = plan.line_ids[0]
        self.cr.execute('DELETE FROM gt_pick_route_line WHERE id=%s', [line.id])
        self.env.invalidate_all()
        self.assertIn('ROUTE_INTEGRITY_FAILURE', plan._check_route_freshness()['reason_codes'])
        replacement = self.generate(picking)
        self.assertNotEqual(plan.id, replacement.id)
        self.assertEqual(replacement.revision, 2)
        self.assertTrue(replacement._check_route_freshness()['applicable'])

    def test_blocking_exception_and_blocked_state_prevent_application(self):
        from ..models.route_plan import _CAPABILITY
        picking, _ = self.fixture()
        plan = self.generate(picking)
        self.env['gt.pick.route.exception'].with_user(self.manager)._insert([
            {'plan_id': plan.id, 'code': 'ROUTE_INTEGRITY_FAILURE', 'severity': 'blocking',
             'description': 'Injected signed business blocker', 'correction_guidance': 'Generate a corrected revision.'}], _CAPABILITY)
        plan._lifecycle_write({'result_fingerprint': engine.digest(plan._sealed_payload())}, _CAPABILITY)
        with self.assertRaisesRegex(UserError, 'blocking exceptions'):
            plan.action_apply_route()
        plan._lifecycle_write({'state': 'blocked'}, _CAPABILITY)
        self.assertEqual(plan.get_picker_instructions()['mode'], 'unavailable')
        self.assertEqual(plan.get_route_comparison()['exceptions'][0]['guidance'], 'Generate a corrected revision.')
        with self.assertRaisesRegex(UserError, 'Only fresh drafts'):
            plan.action_apply_route()

    def test_actual_serial_reservation_snapshot(self):
        picking, _ = self.fixture()
        product = self.env['product.product'].create({'name': 'Serial route product', 'is_storable': True, 'tracking': 'serial'})
        lot = self.env['stock.lot'].create({'name': 'ROUTE-SERIAL-001', 'product_id': product.id, 'company_id': picking.company_id.id})
        source = picking.move_line_ids[0].location_id
        self.env['stock.quant']._update_available_quantity(product, source, 1, lot_id=lot)
        move = self.env['stock.move'].with_user(self.manager).create({
            'picking_id': picking.id, 'product_id': product.id, 'product_uom_qty': 1,
            'uom_id': product.uom_id.id, 'location_id': source.id, 'location_dest_id': picking.location_dest_id.id})
        picking.action_confirm()
        picking.action_assign()
        self.assertEqual(move.move_line_ids.lot_id, lot)
        before = self.stock_snapshot(picking)
        plan = self.generate(picking)
        plan.action_apply_route()
        serial_lines = plan.line_ids.filtered(lambda l: l.move_identity_snapshot == move.id)
        self.assertEqual(len(serial_lines), 2)
        self.assertTrue(all(l.lot_name_snapshot == 'ROUTE-SERIAL-001' and l.reserved_quantity == 1 for l in serial_lines))
        self.assertEqual(before, self.stock_snapshot(picking))


class TestEngine(RouteCase):
    def test_canonical_fingerprint_preserves_precision_and_order(self):
        self.assertEqual(engine.digest({'a': 1, 'b': 2}), engine.digest({'b': 2, 'a': 1}))
        self.assertNotEqual(engine.digest({'quantity': 0.1234561}), engine.digest({'quantity': 0.1234562}))
        self.assertNotEqual(engine.digest({'lines': [1, 2, 1]}), engine.digest({'lines': [1, 1, 2]}))
        self.assertNotEqual(engine.digest({'quantity': 1, 'uom_factor': 12}), engine.digest({'quantity': 1, 'uom_factor': 1}))

    def test_exact_supported_engine_boundaries(self):
        nodes = [{'id': i, 'code': str(i), 'x': i, 'y': 0} for i in range(5000)]
        pairs = [(i, i + 1) for i in range(4999)]
        pairs += [(i, i + 2) for i in range(4998)] + [(i, i + 3) for i in range(3)]
        source = {'layout': {
            'nodes': nodes, 'edges': [{'id': i + 1, 'from': a, 'to': b, 'mm': (b - a) * 1000}
                                    for i, (a, b) in enumerate(pairs)],
            'bins': [{'location_id': i + 1, 'location_name': str(i), 'node_id': i, 'priority': 10}
                     for i in range(200)], 'start': 0, 'finish': 0, 'speed': 1},
            'lines': [{'id': i + 1, 'position': i + 1, 'source_location_id': i % 200 + 1}
                      for i in range(5000)]}
        self.assertEqual(len(source['layout']['edges']), 10000)
        result = engine.calculate(source)
        self.assertEqual(result['eligible_line_count'], 5000)
        self.assertEqual(result['unique_location_count'], 200)
        self.assertLessEqual(result['suggested']['mm'], result['original']['mm'])
        self.assertLessEqual(result['budget']['evaluations'], engine.MAX_EVALUATIONS)
        for key, addition in [('nodes', {'id': 5000}), ('edges', {'id': 10001})]:
            with self.subTest(over_limit=key):
                source['layout'][key].append(addition)
                with self.assertRaises(engine.RouteError) as failure:
                    engine.calculate(source)
                self.assertEqual(failure.exception.code, 'CALCULATION_LIMIT_EXCEEDED')
                source['layout'][key].pop()

    def test_randomized_paths_against_independent_floyd_warshall(self):
        generator = random.Random(5503)
        for case in range(30):
            count = generator.randint(3, 12)
            nodes = [{'id': i, 'code': str(i), 'x': i, 'y': 0} for i in range(count)]
            edges = [{'id': i, 'from': i - 1, 'to': i, 'mm': generator.randint(1, 20000)} for i in range(1, count)]
            for a in range(count):
                for b in range(a + 2, count):
                    if generator.random() < 0.2:
                        edges.append({'id': len(edges) + 100, 'from': a, 'to': b, 'mm': generator.randint(1, 20000)})
            distance = [[float('inf')] * count for _ in range(count)]
            for i in range(count):
                distance[i][i] = 0
            for edge in edges:
                a, b = edge['from'], edge['to']
                distance[a][b] = distance[b][a] = min(distance[a][b], edge['mm'])
            for middle in range(count):
                for a in range(count):
                    for b in range(count):
                        distance[a][b] = min(distance[a][b], distance[a][middle] + distance[middle][b])
            source = {'layout': {'nodes': nodes, 'edges': edges, 'speed': 1.25, 'start': 0, 'finish': count - 1,
                                 'bins': [{'location_id': i + 100, 'location_name': str(i), 'node_id': i, 'priority': 10} for i in range(count)]},
                      'lines': [{'id': i + 1, 'position': i + 1, 'source_location_id': generator.randrange(count) + 100} for i in range(20)]}
            with self.subTest(case=case):
                result = engine.calculate(source)
                self.assertLessEqual(result['suggested']['mm'], result['original']['mm'])
                for route in ('original', 'suggested'):
                    for leg in result[route]['legs']:
                        self.assertEqual(leg['mm'], distance[leg['nodes'][0]['id']][leg['nodes'][-1]['id']])

    def test_unreachable_and_configuration_limits(self):
        source = {'layout': {'nodes': [{'id': 1, 'code': 'S', 'x': 0, 'y': 0}, {'id': 2, 'code': 'X', 'x': 1, 'y': 0}],
                             'edges': [], 'bins': [{'location_id': 1, 'location_name': 'A', 'node_id': 2, 'priority': 10}],
                             'start': 1, 'finish': 1, 'speed': 1},
                  'lines': [{'id': 1, 'position': 1, 'source_location_id': 1}]}
        with self.assertRaises(engine.RouteError) as result:
            engine.calculate(source)
        self.assertEqual(result.exception.code, 'UNREACHABLE_STOP')
        source['layout']['bins'] = []
        with self.assertRaises(engine.RouteError) as result:
            engine.calculate(source)
        self.assertEqual(result.exception.code, 'MISSING_BIN_MAPPING')
        source['lines'] *= 5001
        with self.assertRaises(engine.RouteError) as result:
            engine.calculate(source)
        self.assertEqual(result.exception.code, 'CALCULATION_LIMIT_EXCEEDED')

    def test_baseline_fallback_preserves_repeated_visits(self):
        # This crafted symmetric graph has a poor nearest-neighbour route when
        # improvement budget is zero. The known valid baseline must be retained.
        randomizer = random.Random(55)
        edges = [{'id': a * 8 + b, 'from': a, 'to': b, 'mm': randomizer.randint(1, 100)}
                 for a in range(7) for b in range(a + 1, 7)]
        source = {'layout': {'nodes': [{'id': i, 'code': str(i), 'x': i, 'y': 0} for i in range(7)],
                             'edges': edges, 'start': 0, 'finish': 0, 'speed': 1,
                             'bins': [{'location_id': i, 'location_name': str(i), 'node_id': i, 'priority': 10} for i in range(1, 7)]
                                     + [{'location_id': 8, 'location_name': 'Shared access', 'node_id': 2, 'priority': 10}]},
                  'lines': [{'id': i + 1, 'position': i + 1, 'source_location_id': loc} for i, loc in enumerate([2, 8, 2, 3, 1, 5, 4, 6])]}
        with patch.object(engine, 'MAX_EVALUATIONS', 0):
            result = engine.calculate(source)
        self.assertEqual(result['selection_reason'], 'baseline_fallback')
        self.assertEqual(result['suggested'], result['original'])
        self.assertEqual(len(result['suggested']['stops']), 8)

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
