"""Immutable calculation snapshots and controlled advisory publication."""
from odoo import api, fields, models
from odoo.fields import Domain
from odoo.exceptions import AccessError, UserError, ValidationError

from ..services import engine
from .picking_adapter import role

_CAPABILITY = object()  # Python-only authority; never a context or RPC flag.
ROUTES = [('original', 'Original'), ('suggested', 'Suggested')]


class Snapshot(models.AbstractModel):
    _name = 'gt.pick.route.snapshot'
    _description = 'Immutable route evidence guard'

    @api.model_create_multi
    def create(self, vals_list):
        raise AccessError('Route snapshots can only be created by the authorized calculation service.')

    def write(self, vals):
        raise AccessError('Route snapshots are immutable. Use controlled lifecycle actions.')

    def unlink(self):
        raise AccessError('Route history cannot be deleted. Archive it through the workflow.')

    @api.model
    def _insert(self, vals_list, capability):
        if capability is not _CAPABILITY:
            raise AccessError('Internal snapshot authority is required.')
        # ACLs deliberately grant only read. Source reads were authorized before
        # this narrowly scoped custom-record insertion. Discard caller defaults.
        return super(Snapshot, self.with_context({}).sudo()).create(vals_list).with_env(self.env)

    def _lifecycle_write(self, vals, capability):
        if capability is not _CAPABILITY:
            raise AccessError('Internal lifecycle authority is required.')
        return super(Snapshot, self.sudo()).write(vals)


class Plan(models.Model):
    _name = 'gt.pick.route.plan'
    _inherit = 'gt.pick.route.snapshot'
    _description = 'Picking walking route revision'
    _order = 'id desc'
    _rec_name = 'reference'

    reference = fields.Char(required=True, index=True)
    name = fields.Char(related='reference', string='Route Name')
    revision = fields.Integer(required=True)
    picking_id = fields.Many2one('stock.picking', ondelete='set null', index=True)
    original_picking_id = fields.Integer(required=True, index=True)
    picking_reference_snapshot = fields.Char(required=True)
    operation_type_id = fields.Many2one('stock.picking.type', ondelete='set null')
    company_id = fields.Many2one('res.company', required=True, ondelete='restrict', index=True)
    warehouse_id = fields.Many2one('stock.warehouse', ondelete='set null', index=True)
    warehouse_name_snapshot = fields.Char()
    layout_id = fields.Many2one('gt.pick.route.layout', ondelete='set null')
    layout_revision = fields.Integer()
    algorithm_version = fields.Char(required=True)
    fingerprint_schema_version = fields.Integer(required=True)
    input_fingerprint = fields.Char(required=True, index=True)
    result_fingerprint = fields.Char(required=True)
    input_snapshot = fields.Json(required=True)
    result_snapshot = fields.Json(required=True)
    state = fields.Selection([('draft', 'Draft'), ('blocked', 'Blocked'), ('applied', 'Applied'),
                              ('superseded', 'Superseded'), ('archived', 'Archived')], required=True, default='draft', index=True)
    calculation_succeeded = fields.Boolean(default=True, readonly=True, copy=False)
    generated_by = fields.Many2one('res.users', ondelete='set null')
    generated_user_identity = fields.Integer(required=True)
    generated_user_name_snapshot = fields.Char(required=True)
    generated_at = fields.Datetime(required=True, index=True)
    applied_by = fields.Many2one('res.users', ondelete='set null')
    applied_at = fields.Datetime()
    reporting_projection = fields.Json(readonly=True, copy=False)
    reporting_digest = fields.Char(readonly=True, copy=False)
    superseded_by_id = fields.Many2one('gt.pick.route.plan', ondelete='set null')
    superseded_at = fields.Datetime()
    archived_by = fields.Many2one('res.users', ondelete='set null')
    archived_at = fields.Datetime()
    reservation_coverage_snapshot = fields.Json(compute='_metrics')
    original_ordering_description = fields.Char(compute='_metrics')
    walking_speed_mps = fields.Float(compute='_metrics')
    selection_reason = fields.Char(compute='_metrics')
    optimization_budget_status = fields.Char(compute='_metrics')
    original_distance_m = fields.Float(compute='_metrics', string='Original estimated walking distance (m)')
    suggested_distance_m = fields.Float(compute='_metrics', string='Suggested estimated walking distance (m)')
    distance_saved_m = fields.Float(compute='_metrics', string='Estimated walking distance saved (m)')
    saving_percentage = fields.Float(compute='_metrics')
    original_walking_time_seconds = fields.Float(compute='_metrics')
    suggested_walking_time_seconds = fields.Float(compute='_metrics')
    estimated_time_saved_seconds = fields.Float(compute='_metrics')
    original_stop_count = fields.Integer(compute='_metrics')
    suggested_stop_count = fields.Integer(compute='_metrics')
    unique_location_count = fields.Integer(compute='_metrics')
    eligible_line_count = fields.Integer(compute='_metrics')
    stop_ids = fields.One2many('gt.pick.route.stop', 'plan_id')
    original_stop_ids = fields.One2many('gt.pick.route.stop', 'plan_id', domain=[('route_type', '=', 'original')])
    suggested_stop_ids = fields.One2many('gt.pick.route.stop', 'plan_id', domain=[('route_type', '=', 'suggested')])
    line_ids = fields.One2many('gt.pick.route.line', 'plan_id')
    leg_ids = fields.One2many('gt.pick.route.leg', 'plan_id')
    exception_ids = fields.One2many('gt.pick.route.exception', 'plan_id')
    coverage_ids = fields.One2many('gt.pick.route.coverage', 'plan_id')
    freshness_status = fields.Char(compute='_freshness', compute_sudo=False)
    freshness_message = fields.Text(compute='_freshness', compute_sudo=False)
    _revision = models.Constraint('unique(original_picking_id,revision)', 'Picking revisions must be unique.')

    def init(self):
        self.env.cr.execute("CREATE UNIQUE INDEX IF NOT EXISTS gt_route_one_publication ON gt_pick_route_plan(original_picking_id) WHERE state='applied'")
        self.env.cr.execute('CREATE TABLE IF NOT EXISTS gt_pick_route_mutex (picking_identity INTEGER PRIMARY KEY, epoch BIGINT NOT NULL DEFAULT 0)')

    @api.model
    def _access_domain(self, operation):
        base = super()._access_domain(operation)
        picking_domain = self.env['stock.picking']._access_domain('read')
        # Historical JSON must not bypass tighter rules on still-live detailed
        # operations or their display sources. Explicit trusted any! queries
        # find forbidden relations; ordinary any would hide those very rows.
        line_domain = self.env['stock.move.line']._access_domain('read')
        for field, model in (
            ('product_id', 'product.product'), ('uom_id', 'uom.uom'),
            ('location_id', 'stock.location'), ('location_dest_id', 'stock.location'),
            ('lot_id', 'stock.lot'), ('package_id', 'stock.package'),
            ('result_package_id', 'stock.package'), ('owner_id', 'res.partner'),
        ):
            line_domain &= ~Domain(field, 'any!', ~self.env[model]._access_domain('read'))
        move_domain = self.env['stock.move']._access_domain('read')
        picking_domain &= ~Domain('move_ids', 'any!', ~move_domain)
        picking_domain &= ~Domain('move_line_ids', 'any!', ~line_domain)
        access = Domain('picking_id', 'any', picking_domain)
        if self.env.user.has_group('gt_pick_route_sequencer.group_manager'):
            access |= Domain('picking_id', '=', False)
        return base & access & ~Domain('warehouse_id', 'any!', ~self.env['stock.warehouse']._access_domain('read'))

    @api.depends('result_snapshot', 'input_snapshot')
    def _metrics(self):
        for plan in self:
            result, source = plan.result_snapshot or {}, plan.input_snapshot or {}
            original, suggested = result.get('original', {}), result.get('suggested', {})
            plan.original_distance_m = original.get('mm', 0) / 1000
            plan.suggested_distance_m = suggested.get('mm', 0) / 1000
            plan.distance_saved_m = result.get('saved_mm', 0) / 1000
            plan.saving_percentage = result.get('saving_percentage', 0)
            plan.original_walking_time_seconds = original.get('seconds', 0)
            plan.suggested_walking_time_seconds = suggested.get('seconds', 0)
            plan.estimated_time_saved_seconds = original.get('seconds', 0) - suggested.get('seconds', 0)
            plan.original_stop_count = len(original.get('stops', []))
            plan.suggested_stop_count = len(suggested.get('stops', []))
            plan.unique_location_count = result.get('unique_location_count', 0)
            plan.eligible_line_count = result.get('eligible_line_count', 0)
            plan.selection_reason = {'nearest_neighbour_2opt': 'Nearest neighbour with bounded 2-opt',
                                     'already_efficient': 'Original baseline already efficient',
                                     'equal_distance_fewer_visits': 'Equal walking distance with fewer picking visits',
                                     'baseline_fallback': 'Original baseline retained for safety'}.get(result.get('selection_reason'), '')
            budget = result.get('budget', {})
            plan.optimization_budget_status = '%s / %s comparisons; %s' % (
                budget.get('evaluations', 0), budget.get('limit', 0),
                'budget reached' if budget.get('exhausted') else 'completed within budget')
            plan.reservation_coverage_snapshot = source.get('coverage', [])
            plan.walking_speed_mps = source.get('layout', {}).get('speed', 0)
            plan.original_ordering_description = source.get('ordering', '')

    def _freshness(self):
        for plan in self:
            status = plan._check_route_freshness()
            plan.freshness_status = status['status']
            plan.freshness_message = '\n'.join(status['messages'])

    @api.model
    def _lock(self, picking):
        picking.ensure_one()
        picking.check_access('read')
        # A custom row version ensures competing repeatable-read transactions
        # conflict and retry, without writing to any standard inventory table.
        self.env.cr.execute('INSERT INTO gt_pick_route_mutex(picking_identity,epoch) VALUES (%s,1) '
                            'ON CONFLICT(picking_identity) DO UPDATE SET epoch=gt_pick_route_mutex.epoch+1', [picking.id])
        self.env.flush_all()
        self.env.invalidate_all()

    @api.model
    def _generate(self, picking):
        role(self.env, 'supervisor')
        picking.ensure_one()
        with self.env.cr.savepoint():
            self._lock(picking)
            try:
                source = self.env['gt.pick.route.adapter']._collect(picking)
                fingerprint = engine.digest(source)
                for existing in self.search([('picking_id', '=', picking.id), ('input_fingerprint', '=', fingerprint),
                                              ('state', 'in', ['draft', 'applied'])]):
                    try:
                        existing._verify_integrity()
                    except engine.RouteError:
                        continue  # Never reuse a corrupted calculation.
                    return existing
                result = engine.calculate(source)
                self.env.flush_all()
                self.env.invalidate_all()
                if engine.digest(self.env['gt.pick.route.adapter']._collect(picking)) != fingerprint:
                    raise engine.RouteError('STALE_ROUTE', 'Reservations or configuration changed during calculation. Generate again.')
                return self._persist(picking, source, result)
            except engine.RouteError as error:
                raise UserError('%s: %s' % (error.code, error)) from error

    @api.model
    def _generate_recorded(self, picking):
        """UI entry preserving the legacy raising generation API for callers.

        Expected planning failures return immutable blocked evidence, so the
        normal request can commit it without an independent transaction.
        Access failures and unexpected programming failures still propagate.
        """
        try:
            return self._generate(picking)
        except UserError as error:
            cause = error.__cause__
            if not isinstance(cause, engine.RouteError):
                raise
            role(self.env, 'supervisor')
            picking.check_access('read')
            operation = picking.picking_type_id
            operation.check_access('read')
            warehouse = operation.warehouse_id
            warehouse.check_access('read')
            if not warehouse or picking.company_id not in self.env.companies or warehouse.company_id != picking.company_id:
                raise AccessError('The requested route attempt is not authorized.') from error
            with self.env.cr.savepoint():
                self._lock(picking)
                latest = self.search([('original_picking_id', '=', picking.id)], order='revision desc', limit=1)
                source = {'blocked': True, 'picking': {'id': picking.id, 'company_id': picking.company_id.id,
                          'warehouse_id': warehouse.id, 'operation_id': operation.id}}
                values = {'reference': '%s / R%s' % (picking.name, latest.revision + 1),
                    'revision': latest.revision + 1, 'picking_id': picking.id, 'original_picking_id': picking.id,
                    'picking_reference_snapshot': picking.name, 'company_id': picking.company_id.id,
                    'warehouse_id': warehouse.id, 'warehouse_name_snapshot': warehouse.display_name,
                    'operation_type_id': operation.id, 'algorithm_version': engine.VERSION,
                    'fingerprint_schema_version': engine.SCHEMA, 'input_snapshot': source,
                    'input_fingerprint': engine.digest(source), 'result_snapshot': {'blocked': True},
                    'result_fingerprint': 'unsealed', 'state': 'blocked', 'calculation_succeeded': False,
                    'generated_by': self.env.uid, 'generated_user_identity': self.env.uid,
                    'generated_user_name_snapshot': self.env.user.display_name, 'generated_at': fields.Datetime.now()}
                plan = self._insert([values], _CAPABILITY)
                self.env['gt.pick.route.exception']._insert([{'plan_id': plan.id, 'code': cause.code,
                    'severity': 'blocking', 'description': str(cause),
                    'correction_guidance': 'Resolve the reported planning condition using warehouse configuration or standard stock operations, then generate a new revision.'}], _CAPABILITY)
                plan._lifecycle_write({'result_fingerprint': engine.digest(plan._sealed_payload())}, _CAPABILITY)
                return plan

    @api.model
    def _persist(self, picking, source, result):
        engine.validate(source, result)
        latest = self.search([('original_picking_id', '=', picking.id)], order='revision desc', limit=1)
        revision = latest.revision + 1  # Protected by versioned custom picking mutex.
        values = {'reference': '%s / R%s' % (picking.name, revision), 'revision': revision,
                  'picking_id': picking.id, 'original_picking_id': picking.id,
                  'picking_reference_snapshot': picking.name, 'operation_type_id': picking.picking_type_id.id,
                  'company_id': picking.company_id.id, 'warehouse_id': picking.picking_type_id.warehouse_id.id,
                  'warehouse_name_snapshot': picking.picking_type_id.warehouse_id.display_name,
                  'layout_id': source['layout']['id'], 'layout_revision': source['layout']['revision'],
                  'algorithm_version': engine.VERSION, 'fingerprint_schema_version': engine.SCHEMA,
                  'input_fingerprint': engine.digest(source), 'result_fingerprint': 'unsealed',
                  'input_snapshot': source, 'result_snapshot': result, 'state': 'draft',
                  'generated_by': self.env.uid, 'generated_user_identity': self.env.uid,
                  'generated_user_name_snapshot': self.env.user.display_name, 'generated_at': fields.Datetime.now()}
        plan = self._insert([values], _CAPABILITY)
        for route_type in ('original', 'suggested'):
            route = result[route_type]
            stops = self.env['gt.pick.route.stop']._insert([
                dict(plan_id=plan.id, route_type=route_type, **self.env['gt.pick.route.stop']._projection(s))
                for s in route['stops']], _CAPABILITY)
            by_sequence = {s.sequence: s for s in stops}
            line_values = []
            for stop, snapshot in zip(stops, route['stops']):
                for line in snapshot['lines']:
                    line_values.append(dict(plan_id=plan.id, stop_id=stop.id, route_type=route_type,
                                            stock_move_id=line['move_id'], stock_move_line_id=line['id'],
                                            **self.env['gt.pick.route.line']._projection(line)))
            self.env['gt.pick.route.line']._insert(line_values, _CAPABILITY)
            self.env['gt.pick.route.leg']._insert([
                dict(plan_id=plan.id, route_type=route_type,
                     from_stop_id=by_sequence[leg['from_sequence']].id if leg['from_sequence'] else False,
                     to_stop_id=by_sequence[leg['to_sequence']].id if leg['to_sequence'] else False,
                     **self.env['gt.pick.route.leg']._projection(leg)) for leg in route['legs']], _CAPABILITY)
        self.env['gt.pick.route.coverage']._insert([
            dict(plan_id=plan.id, **self.env['gt.pick.route.coverage']._projection(c)) for c in source['coverage']], _CAPABILITY)
        warnings = []
        if any(c['partial'] for c in source['coverage']):
            warnings.append({'plan_id': plan.id, 'code': 'PARTIAL_RESERVATION', 'severity': 'warning',
                             'description': 'Only currently reserved quantities are covered. See move-level reservation coverage.',
                             'correction_guidance': 'Reserve remaining demand using standard stock operations, then generate a new revision.'})
        self.env['gt.pick.route.exception']._insert(warnings, _CAPABILITY)
        plan._lifecycle_write({'result_fingerprint': engine.digest(plan._sealed_payload())}, _CAPABILITY)
        plan._verify_integrity()
        plan._prepare_reporting_projection(verified=True)
        return plan

    def _sealed_payload(self):
        self.ensure_one()
        # Live references are intentionally excluded: standard cleanup may set
        # them null without changing historical evidence.
        return {'input': self.input_snapshot, 'result': self.result_snapshot,
                'reference': self.reference, 'revision': self.revision,
                'picking_identity': self.original_picking_id, 'picking_label': self.picking_reference_snapshot,
                'layout_revision': self.layout_revision, 'algorithm': self.algorithm_version,
                'schema': self.fingerprint_schema_version,
                'generated_actor': self.generated_user_identity, 'generated_actor_label': self.generated_user_name_snapshot,
                'generated_at': str(self.generated_at), 'warehouse_label': self.warehouse_name_snapshot,
                'exceptions': [{'code': e.code, 'severity': e.severity, 'description': e.description,
                                'correction_guidance': e.correction_guidance} for e in self.exception_ids.sorted('id')]}

    def _verify_integrity(self):
        self.ensure_one()
        self.check_access('read')
        if not self.calculation_succeeded:
            raise engine.RouteError('BLOCKED_ATTEMPT', 'This recorded attempt did not produce a successful route. Resolve its exception and generate again.')
        def require(condition, message):
            if not condition:
                raise engine.RouteError('ROUTE_INTEGRITY_FAILURE', message)
        require(engine.digest(self.input_snapshot) == self.input_fingerprint, 'Input snapshot seal mismatch.')
        require(engine.digest(self._sealed_payload()) == self.result_fingerprint, 'Result snapshot seal mismatch.')
        engine.validate(self.input_snapshot, self.result_snapshot)
        require(self.original_picking_id == self.input_snapshot['picking']['id'], 'Picking snapshot mismatch.')
        require(self.company_id.id == self.input_snapshot['picking']['company_id'], 'Company snapshot mismatch.')
        require(not self.picking_id or self.picking_id.id == self.original_picking_id, 'Live picking reference mismatch.')
        require(not self.warehouse_id or self.warehouse_id.id == self.input_snapshot['picking']['warehouse_id'], 'Warehouse snapshot mismatch.')
        require(not self.operation_type_id or self.operation_type_id.id == self.input_snapshot['picking']['operation_id'], 'Operation snapshot mismatch.')
        require(not self.layout_id or self.layout_id.id == self.input_snapshot['layout']['id'], 'Layout snapshot mismatch.')
        require(self.layout_revision == self.input_snapshot['layout']['revision'], 'Layout revision mismatch.')
        require(self.algorithm_version in engine.SUPPORTED_VERSIONS
                and self.algorithm_version == self.input_snapshot['algorithm'] == self.result_snapshot['algorithm_version']
                and self.fingerprint_schema_version == engine.SCHEMA, 'Version mismatch.')
        for children in (self.stop_ids, self.line_ids, self.leg_ids, self.coverage_ids, self.exception_ids):
            require(all(c.company_id == self.company_id and c.warehouse_id == self.warehouse_id for c in children), 'Snapshot component ownership mismatch.')
        for route_type in ('original', 'suggested'):
            route = self.result_snapshot[route_type]
            stops = self.stop_ids.filtered(lambda s: s.route_type == route_type).sorted('sequence')
            legs = self.leg_ids.filtered(lambda s: s.route_type == route_type).sorted('sequence')
            lines = self.line_ids.filtered(lambda s: s.route_type == route_type)
            require(len(stops) == len(route['stops']) and len(legs) == len(route['legs']), 'Incomplete materialized route.')
            require(len(lines) == len(self.input_snapshot['lines']), 'Incomplete line coverage.')
            for stop, expected in zip(stops, route['stops']):
                require(stop._matches(expected), 'Picking stop snapshot mismatch.')
                entries = stop.line_ids.sorted('original_input_position')
                require(len(entries) == len(expected['lines']), 'Incorrect stop line coverage.')
                for entry, line in zip(entries, expected['lines']):
                    require(entry.plan_id == self and entry.route_type == route_type and entry._matches(line), 'Individual line snapshot mismatch.')
            for leg, expected in zip(legs, route['legs']):
                require(leg._matches(expected), 'Walking leg snapshot mismatch.')
                require(all(s.plan_id == self and s.route_type == route_type for s in leg.from_stop_id | leg.to_stop_id), 'Foreign leg endpoint.')
                require((leg.from_stop_id.sequence or None) == expected['from_sequence']
                        and (leg.to_stop_id.sequence or None) == expected['to_sequence'], 'Walking leg linkage mismatch.')
        require(len(self.coverage_ids) == len(self.input_snapshot['coverage']), 'Missing coverage rows.')
        for row, expected in zip(self.coverage_ids.sorted('move_identity_snapshot'), self.input_snapshot['coverage']):
            require(row._matches(expected), 'Coverage snapshot mismatch.')
        if self.exception_ids.filtered(lambda e: e.severity == 'blocking'):
            raise engine.RouteError('ROUTE_INTEGRITY_FAILURE', 'The route contains blocking exceptions.')
        return True

    def _check_route_freshness(self):
        self.ensure_one()
        self.check_access('read')
        try:
            self._verify_integrity()
            if not self.picking_id:
                raise engine.RouteError('MISSING_SOURCE', 'The original picking was removed. Historical review only.')
            self.env.flush_all()
            self.env.invalidate_all()
            source = self.env['gt.pick.route.adapter']._collect(self.picking_id)
            if engine.digest(source) != self.input_fingerprint:
                raise engine.RouteError('STALE_ROUTE', 'Reservations, demand, eligibility or walking configuration changed. Generate a new revision.')
        except engine.RouteError as error:
            return {'status': 'stale', 'reason_codes': [error.code], 'messages': [str(error)], 'applicable': False}
        return {'status': 'fresh', 'reason_codes': [], 'messages': ['Snapshot matches the currently observed stock and layout.'],
                'applicable': self.state in ('draft', 'applied')}

    def action_apply_route(self):
        self.ensure_one()
        role(self.env, 'manager')
        self.check_access('read')
        if not self.picking_id:
            raise UserError('Historical orphaned routes cannot be applied.')
        with self.env.cr.savepoint():
            self._lock(self.picking_id)
            if self.state not in ('draft', 'applied'):
                raise UserError('Only fresh drafts or the currently applied revision can be applied.')
            freshness = self._check_route_freshness()
            if not freshness['applicable']:
                raise UserError(' / '.join(freshness['reason_codes'] + freshness['messages']))
            if self.state == 'applied':
                return self._review_action()
            previous = self.search([('original_picking_id', '=', self.original_picking_id), ('state', '=', 'applied')])
            now = fields.Datetime.now()
            previous._lifecycle_write({'state': 'superseded', 'superseded_by_id': self.id, 'superseded_at': now}, _CAPABILITY)
            previous.flush_recordset(['state'])
            self._lifecycle_write({'state': 'applied', 'applied_by': self.env.uid, 'applied_at': now}, _CAPABILITY)
            self._prepare_reporting_projection(verified=True)
            self.flush_recordset(['state'])
            return self._review_action()

    def action_archive_route(self):
        self.ensure_one()
        role(self.env, 'manager')
        self.check_access('read')
        if self.picking_id:
            self._lock(self.picking_id)
        if self.state != 'archived':
            self._lifecycle_write({'state': 'archived', 'archived_by': self.env.uid,
                                   'archived_at': fields.Datetime.now()}, _CAPABILITY)
        return self._review_action()

    def _prepare_reporting_projection(self, verified=False):
        """Private upgrade/publication projection; never invent publication dates."""
        for plan in self:
            if not verified:
                plan._verify_integrity()
            source, result = plan.input_snapshot, plan.result_snapshot
            projection = {
                'version': 1, 'company': source['picking']['company_id'],
                'warehouse': source['picking']['warehouse_id'],
                'operation': source['picking']['operation_id'],
                'picking': plan.original_picking_id, 'published': str(plan.applied_at) if plan.applied_at else None,
                'original_mm': result['original']['mm'], 'suggested_mm': result['suggested']['mm'],
                'saved_seconds': result['original']['seconds'] - result['suggested']['seconds'],
                'snapshot_seal': plan.result_fingerprint,
            }
            plan._lifecycle_write({'reporting_projection': projection,
                                   'reporting_digest': engine.digest(projection)}, _CAPABILITY)

    def _review_action(self):
        self.ensure_one()
        self.check_access('read')
        return {'type': 'ir.actions.act_window', 'name': 'Route Review / Historical Snapshot',
                'res_model': self._name, 'res_id': self.id, 'view_mode': 'form'}

    def action_review_route(self):
        return self._review_action()

    def _historical_snapshot(self):
        self.ensure_one()
        role(self.env, 'user')
        self.check_access('read')
        try:
            self._verify_integrity()
        except engine.RouteError as error:
            raise ValidationError('%s: %s' % (error.code, error)) from error
        return {'historical': True, 'publication_state': self.state,
                'freshness': self._check_route_freshness(), 'input': self.input_snapshot, 'result': self.result_snapshot}

    def _current_instructions(self):
        self.ensure_one()
        role(self.env, 'user')
        self.check_access('read')
        if self.state != 'applied':
            raise UserError('Only an applied, fresh route can be current picking instructions.')
        freshness = self._check_route_freshness()
        if not freshness['applicable']:
            raise UserError(' / '.join(freshness['reason_codes'] + freshness['messages']))
        return {'historical': False, 'publication_state': self.state, 'freshness': freshness,
                'input': self.input_snapshot, 'result': self.result_snapshot}

    def action_current_instructions(self):
        self._current_instructions()
        return self._review_action()


class RouteChild(models.AbstractModel):
    _name = 'gt.pick.route.plan.child'
    _inherit = 'gt.pick.route.snapshot'
    _description = 'Immutable route component'
    plan_id = fields.Many2one('gt.pick.route.plan', required=True, ondelete='cascade', index=True)
    company_id = fields.Many2one(related='plan_id.company_id', store=True, index=True)
    warehouse_id = fields.Many2one(related='plan_id.warehouse_id', store=True, index=True)
    snapshot = fields.Json(required=True)

    @api.model
    def _access_domain(self, operation):
        return self._component_access_domain(operation) & Domain('plan_id', 'any', self.env['gt.pick.route.plan']._access_domain('read'))

    @api.model
    def _component_access_domain(self, operation):
        """Own effective ACL/rules; parent access is enforced by the caller.

        Analytics checks parent access once rather than repeating the same
        stock hierarchy inside each child exclusion subquery.
        """
        return super()._access_domain(operation)

    def _matches(self, expected):
        self.ensure_one()
        return all(self[key] == value for key, value in self._projection(expected).items())


class Stop(models.Model):
    _name = 'gt.pick.route.stop'
    _inherit = 'gt.pick.route.plan.child'
    _description = 'Logical picking stop snapshot'
    _order = 'route_type,sequence,id'
    route_type = fields.Selection(ROUTES, required=True)
    sequence = fields.Integer(required=True)
    location_id_snapshot = fields.Integer(required=True)
    location_name_snapshot = fields.Char(required=True, string='Picking Location')
    aisle_code_snapshot = fields.Char()
    rack_code_snapshot = fields.Char()
    shelf_code_snapshot = fields.Char()
    bin_code_snapshot = fields.Char(string='Bin')
    access_node_id_snapshot = fields.Integer()
    access_node_code_snapshot = fields.Char()
    x_coordinate_snapshot = fields.Float()
    y_coordinate_snapshot = fields.Float()
    arrival_distance_m = fields.Float()
    cumulative_distance_m = fields.Float()
    line_ids = fields.One2many('gt.pick.route.line', 'stop_id')
    _sequence = models.Constraint('unique(plan_id,route_type,sequence)', 'Stop sequence must be unique.')

    @api.model
    def _projection(self, stop):
        b = stop['bin']
        # Geometry is held by exact leg node snapshots; logical stop retains access ID.
        return {'sequence': stop['sequence'], 'location_id_snapshot': stop['location_id'],
                'location_name_snapshot': b['location_name'], 'aisle_code_snapshot': b['aisle_code'] or False,
                'rack_code_snapshot': b['rack_code'] or False, 'shelf_code_snapshot': b['shelf_code'] or False,
                'bin_code_snapshot': b['bin_code'] or False, 'access_node_id_snapshot': b['node_id'],
                'access_node_code_snapshot': b['node_code'], 'x_coordinate_snapshot': b['x'], 'y_coordinate_snapshot': b['y'],
                'arrival_distance_m': stop['arrival_mm'] / 1000,
                'cumulative_distance_m': stop['cumulative_mm'] / 1000, 'snapshot': stop}


class Line(models.Model):
    _name = 'gt.pick.route.line'
    _inherit = 'gt.pick.route.plan.child'
    _description = 'Individual reserved detailed-operation snapshot'
    _order = 'original_input_position,id'
    route_type = fields.Selection(ROUTES, required=True)
    stop_id = fields.Many2one('gt.pick.route.stop', required=True, ondelete='cascade', index=True)
    original_input_position = fields.Integer(required=True)
    move_identity_snapshot = fields.Integer(required=True)
    move_line_identity_snapshot = fields.Integer(required=True)
    stock_move_id = fields.Many2one('stock.move', ondelete='set null')
    stock_move_line_id = fields.Many2one('stock.move.line', ondelete='set null')
    product_name_snapshot = fields.Char(required=True, string='Product')
    product_code_snapshot = fields.Char()
    reserved_quantity = fields.Float(digits='Product Unit')
    uom_name_snapshot = fields.Char(string='Unit')
    source_location_snapshot = fields.Char()
    destination_location_snapshot = fields.Char()
    lot_name_snapshot = fields.Char()
    source_package_snapshot = fields.Char()
    destination_package_snapshot = fields.Char()
    owner_snapshot = fields.Char()
    _identity = models.Constraint('unique(plan_id,route_type,move_line_identity_snapshot)', 'Every source line appears once per route.')

    @api.constrains('plan_id', 'stop_id', 'route_type')
    def _parent(self):
        for row in self:
            if row.stop_id.plan_id != row.plan_id or row.stop_id.route_type != row.route_type:
                raise ValidationError('Route line and stop must have the same plan and route type.')

    @api.model
    def _projection(self, line):
        return {'original_input_position': line['position'], 'move_identity_snapshot': line['move_id'],
                'move_line_identity_snapshot': line['id'], 'product_name_snapshot': line['product_name'],
                'product_code_snapshot': line['product_code'] or False, 'reserved_quantity': line['quantity'],
                'uom_name_snapshot': line['uom_name'], 'source_location_snapshot': line['source_location'],
                'destination_location_snapshot': line['destination_location'], 'lot_name_snapshot': line['lot_name'] or False,
                'source_package_snapshot': line['source_package'] or False,
                'destination_package_snapshot': line['destination_package'] or False,
                'owner_snapshot': line['owner'] or False, 'snapshot': line}


class Leg(models.Model):
    _name = 'gt.pick.route.leg'
    _inherit = 'gt.pick.route.plan.child'
    _description = 'Exact historical walking path'
    _order = 'route_type,sequence,id'
    route_type = fields.Selection(ROUTES, required=True)
    sequence = fields.Integer(required=True)
    from_stop_id = fields.Many2one('gt.pick.route.stop', ondelete='cascade')
    to_stop_id = fields.Many2one('gt.pick.route.stop', ondelete='cascade')
    source_node_snapshot = fields.Char()
    destination_node_snapshot = fields.Char()
    ordered_node_path = fields.Json()
    ordered_edge_path = fields.Json()
    distance_m = fields.Float()
    cumulative_distance_m = fields.Float()
    _sequence = models.Constraint('unique(plan_id,route_type,sequence)', 'Leg sequence must be unique.')

    @api.constrains('plan_id', 'route_type', 'from_stop_id', 'to_stop_id')
    def _parent(self):
        for row in self:
            if any(s.plan_id != row.plan_id or s.route_type != row.route_type for s in row.from_stop_id | row.to_stop_id):
                raise ValidationError('Walking leg endpoints must belong to this plan and route type.')

    @api.model
    def _projection(self, leg):
        return {'sequence': leg['sequence'], 'source_node_snapshot': leg['nodes'][0]['code'],
                'destination_node_snapshot': leg['nodes'][-1]['code'], 'ordered_node_path': leg['nodes'],
                # Odoo Json normalizes an empty top-level list to False.
                # The canonical nested snapshot still retains the empty edge path.
                'ordered_edge_path': leg['edges'] or False, 'distance_m': leg['mm'] / 1000,
                'cumulative_distance_m': leg['cumulative_mm'] / 1000, 'snapshot': leg}


class Coverage(models.Model):
    _name = 'gt.pick.route.coverage'
    _inherit = 'gt.pick.route.plan.child'
    _description = 'Move-level reservation coverage snapshot'
    _order = 'move_identity_snapshot,id'
    move_identity_snapshot = fields.Integer()
    product_name_snapshot = fields.Char(string='Product')
    required_quantity = fields.Float(digits='Product Unit')
    reserved_quantity = fields.Float(digits='Product Unit')
    unreserved_quantity = fields.Float(digits='Product Unit')
    coverage_percentage = fields.Float()
    uom_name_snapshot = fields.Char(string='Unit')
    _identity = models.Constraint('unique(plan_id,move_identity_snapshot)', 'Coverage is unique per move.')

    @api.model
    def _projection(self, coverage):
        return {'move_identity_snapshot': coverage['move_id'], 'product_name_snapshot': coverage['product_name'],
                'required_quantity': coverage['demand'], 'reserved_quantity': coverage['reserved'],
                'unreserved_quantity': coverage['remaining'], 'coverage_percentage': coverage['percentage'],
                'uom_name_snapshot': coverage['uom_name'], 'snapshot': coverage}


class ExceptionSnapshot(models.Model):
    _name = 'gt.pick.route.exception'
    _inherit = 'gt.pick.route.plan.child'
    _description = 'Historical route findings'
    _rec_name = 'code'
    snapshot = fields.Json(default=dict, required=False)
    picking_id = fields.Many2one(related='plan_id.picking_id', store=True)
    code = fields.Char(required=True, index=True)
    severity = fields.Selection([('information', 'Information'), ('warning', 'Warning'), ('blocking', 'Blocking')], required=True)
    description = fields.Text(required=True)
    correction_guidance = fields.Text()
    detected_at = fields.Datetime(default=fields.Datetime.now, required=True)
