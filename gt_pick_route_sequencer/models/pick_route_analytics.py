"""Authorized, bounded reporting over immutable publication projections."""
from collections import defaultdict
from datetime import datetime, time, timedelta
from math import fsum, isfinite

import pytz

from odoo import api, fields, models
from odoo.fields import Domain
from odoo.exceptions import AccessError, ValidationError

from .picking_adapter import role
from ..services import engine


LIMIT = 10000
PRESETS = ('today', 'yesterday', 'this_week', 'last_week', 'this_month', 'last_month', 'custom')


def reporting_dates(preset, today, start=None, end=None, week_start=0):
    """Locale-first calendar periods; inclusive calendar end."""
    if preset == 'custom':
        try:
            first, last = fields.Date.to_date(start), fields.Date.to_date(end)
        except (ValueError, TypeError) as error:
            raise ValidationError('Enter valid custom calendar dates.') from error
        if not first or not last or first > last:
            raise ValidationError('The start date must be on or before the end date.')
        return first, last
    if preset in ('today', 'yesterday'):
        day = today - timedelta(days=preset == 'yesterday')
        return day, day
    if preset in ('this_week', 'last_week'):
        first = today - timedelta(days=(today.weekday() - week_start) % 7 + (7 if preset == 'last_week' else 0))
        return first, first + timedelta(days=6)
    first = today.replace(day=1)
    if preset == 'last_month':
        last = first - timedelta(days=1)
        return last.replace(day=1), last
    return first, (first.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)


def utc_boundary(day, timezone):
    # Ambiguous midnight: earliest occurrence. Missing midnight: first actual
    # instant after the timezone jump (also handles skipped calendar days).
    naive = datetime.combine(day, time.min)
    try:
        aware = timezone.localize(naive, is_dst=None)
    except pytz.AmbiguousTimeError:
        aware = min(timezone.localize(naive, is_dst=True), timezone.localize(naive, is_dst=False))
    except pytz.NonExistentTimeError:
        aware = max(timezone.localize(naive, is_dst=True), timezone.localize(naive, is_dst=False))
    return aware.astimezone(pytz.UTC).replace(tzinfo=None)


def totals(rows):
    original_mm = sum(r['original_mm'] for r in rows)
    suggested_mm = sum(r['suggested_mm'] for r in rows)
    original, suggested = original_mm / 1000, suggested_mm / 1000
    saved = (original_mm - suggested_mm) / 1000
    return dict(pickings=len(rows), original_m=original, suggested_m=suggested,
                saved_m=saved, saved_seconds=fsum(r['saved_seconds'] for r in rows),
                improvement=100 * (original_mm - suggested_mm) / original_mm if original_mm else 0)


def verified_projection(plan):
    row = plan.reporting_projection
    if not isinstance(row, dict) or row.get('version') != 1:
        return None
    if not all(type(row.get(k)) in (int, float) and isfinite(row[k]) and row[k] >= 0
               for k in ('original_mm', 'suggested_mm', 'saved_seconds')):
        return None
    if (row['suggested_mm'] > row['original_mm'] or type(row.get('warehouse')) is not int
            or row.get('snapshot_seal') != plan.result_fingerprint
            or row.get('company') != plan.company_id.id
            or row.get('picking') != plan.original_picking_id
            or row.get('published') != (str(plan.applied_at) if plan.applied_at else None)):
        return None
    try:
        return row if engine.digest(row) == plan.reporting_digest else None
    except (TypeError, ValueError):
        return None


class Analytics(models.AbstractModel):
    _name = 'gt.pick.route.analytics'
    _description = 'Authorized warehouse route analytics'

    @api.model
    def _get_reporting_scope(self, filters):
        role(self.env, 'supervisor')
        if not isinstance(filters, dict) or set(filters) - {'period', 'start', 'end', 'company_ids', 'warehouse_ids'}:
            raise ValidationError('Unsupported reporting parameters.')
        preset = filters.get('period', 'this_month')
        if preset not in PRESETS:
            raise ValidationError('Unsupported reporting period.')
        if preset != 'custom' and ({'start', 'end'} & filters.keys()):
            raise ValidationError('Calendar start and end dates require the custom date range.')
        def identifiers(key, default):
            values = filters.get(key, default)
            if not isinstance(values, list) or any(type(v) is not int or v <= 0 for v in values):
                raise ValidationError('Reporting identifiers must be positive integer lists.')
            return sorted(set(values))
        companies = identifiers('company_ids', [self.env.company.id])
        if not companies or not set(companies) <= set(self.env.companies.filtered('active').ids):
            raise AccessError('Requested reporting scope is not authorized.')
        warehouse_ids = identifiers('warehouse_ids', [])
        # Archived live warehouses retain authorized historical publications.
        warehouses = self.env['stock.warehouse'].with_context(active_test=False).search([('company_id', 'in', companies)])
        if not set(warehouse_ids) <= set(warehouses.ids):
            raise AccessError('Requested reporting scope is not authorized.')
        timezone_name = self.env.user.tz or 'UTC'
        try:
            timezone = pytz.timezone(timezone_name)
        except pytz.UnknownTimeZoneError:
            timezone_name, timezone = 'UTC', pytz.UTC
        today = fields.Datetime.context_timestamp(self.with_context(tz=timezone_name), fields.Datetime.now()).date()
        lang = self.env['res.lang']._lang_get(self.env.user.lang or 'en_US')
        week_start = int(lang.week_start or '1') - 1 if lang else 0
        first, last = reporting_dates(preset, today, filters.get('start'), filters.get('end'), week_start)
        if last.year >= 9999 or (last - first).days > 3660:
            raise ValidationError('Choose a reporting interval of at most 3,661 calendar days with an end year below 9999.')
        return dict(company_ids=companies, warehouse_ids=warehouse_ids,
                    start=utc_boundary(first, timezone), end=utc_boundary(last + timedelta(days=1), timezone),
                    first=first, last=last, timezone=timezone_name, week_start=week_start, warehouses=warehouses)

    @api.model
    def _bounded(self, model, domain, names, order='id'):
        records = self.env[model].with_context(prefetch_fields=False).search_fetch(domain, names, order=order, limit=LIMIT + 1)
        if len(records) > LIMIT:
            raise ValidationError('Reporting scope exceeds 10,000 records. Narrow the dates or company scope.')
        return records

    @api.model
    def _collect(self, filters):
        scope = self._get_reporting_scope(filters)
        base = Domain('company_id', 'in', scope['company_ids']) & Domain('warehouse_id', 'in', scope['warehouses'].ids)
        base &= ~Domain('operation_type_id', 'any!', ~self.env['stock.picking.type']._access_domain('read'))
        # Honor independently tightened child rules before computing any count.
        for relation, model in (('stop_ids', 'stop'), ('line_ids', 'line'), ('leg_ids', 'leg'),
                                ('coverage_ids', 'coverage'), ('exception_ids', 'exception')):
            base &= ~Domain(relation, 'any!', ~self.env['gt.pick.route.' + model]._component_access_domain('read'))
        start, end = scope['start'], scope['end']
        # Select latest BEFORE warehouse filtering. Live state is deliberately
        # absent: archived/superseded publications retain genuine timestamps.
        publications = self._bounded('gt.pick.route.plan', base & Domain('applied_at', '<', end),
            ['company_id', 'original_picking_id', 'applied_at', 'warehouse_id', 'warehouse_name_snapshot',
             'reporting_projection', 'reporting_digest', 'result_fingerprint'], 'applied_at desc,id desc')
        latest = {}
        for plan in publications:
            latest.setdefault((plan.company_id.id, plan.original_picking_id), plan)
        rows, excluded, cohort_ids = [], 0, []
        for plan in latest.values():
            if plan.applied_at < start:
                continue
            row = verified_projection(plan)
            # A missing projection cannot safely establish historical warehouse
            # dimensions: disclose rather than silently report valid zero.
            if row is None:
                excluded += 1
                continue
            if scope['warehouse_ids'] and row['warehouse'] not in scope['warehouse_ids']:
                continue
            # Historical warehouse must still be authorized. Removed warehouses
            # fail closed; the existing orphan-plan policy remains unchanged.
            if row['warehouse'] not in scope['warehouses'].ids:
                excluded += 1
                continue
            rows.append(dict(row, id=plan.id, label=plan.warehouse_name_snapshot,
                             date=fields.Datetime.context_timestamp(self.with_context(tz=scope['timezone']), plan.applied_at).date()))
            cohort_ids.append(plan.id)
        filtered = base & (Domain('warehouse_id', 'in', scope['warehouse_ids']) if scope['warehouse_ids'] else Domain.TRUE)
        generated = self._bounded('gt.pick.route.plan', filtered & Domain('generated_at', '>=', start) & Domain('generated_at', '<', end),
                                  ['state', 'calculation_succeeded', 'warehouse_id', 'reference', 'revision', 'generated_at', 'applied_at',
                                   'generated_by', 'applied_by'], 'generated_at desc,id desc')
        events = publications.filtered(lambda p: p.applied_at >= start and
                    (not scope['warehouse_ids'] or p.warehouse_id.id in scope['warehouse_ids']))
        exceptions = self._bounded('gt.pick.route.exception', Domain('plan_id', 'any', filtered) & Domain('detected_at', '>=', start) & Domain('detected_at', '<', end),
                                   ['code', 'severity', 'plan_id', 'warehouse_id'])
        successful = generated.filtered('calculation_succeeded')
        blocked = generated - successful
        return scope, rows, excluded, successful, blocked, events, exceptions, generated, cohort_ids

    @api.model
    def get_dashboard(self, filters=None):
        scope, rows, excluded, generated, blocked, events, exceptions, activity, cohort = self._collect({} if filters is None else filters)
        metrics = totals(rows)
        metrics.update(generated=len(generated), publications=len(events),
                       applied_pickings=len({(p.company_id.id, p.original_picking_id) for p in events}),
                       blocked=len(blocked), exceptions=len(exceptions), excluded=excluded)
        weekly = (scope['last'] - scope['first']).days > 62
        buckets = defaultdict(list)
        for row in rows:
            day = row['date'] - timedelta(days=(row['date'].weekday() - scope['week_start']) % 7) if weekly else row['date']
            buckets[str(day)].append(row)
        trend = [dict(key=key, **totals(value)) for key, value in sorted(buckets.items())]
        warehouses = []
        keys = {(r['company'], r['warehouse']) for r in rows}
        keys.update((p.company_id.id, p.warehouse_id.id) for p in events | blocked if p.warehouse_id)
        for company, warehouse in sorted(keys):
            group = [r for r in rows if (r['company'], r['warehouse']) == (company, warehouse)]
            warehouses.append(dict(key=f'{company}:{warehouse}', warehouse_id=warehouse,
                name=next((r['label'] for r in group), scope['warehouses'].browse(warehouse).display_name),
                **totals(group), publications=len(events.filtered(lambda p: p.company_id.id == company and p.warehouse_id.id == warehouse)),
                blocked=len(blocked.filtered(lambda p: p.company_id.id == company and p.warehouse_id.id == warehouse))))
        categories = defaultdict(list)
        for exception in exceptions:
            categories[(exception.code, exception.severity)].append(exception)
        return dict(version=1, generated_at=fields.Datetime.to_string(fields.Datetime.now()),
            drilldowns=['generated', 'publications', 'applied_pickings', 'savings', 'blocked', 'exceptions', 'warehouse', 'trend', 'activity'],
            scope={k: v for k, v in scope.items() if k not in ('warehouses', 'first', 'last', 'start', 'end')},
            interval=dict(start=str(scope['start']), end=str(scope['end']), first=str(scope['first']), last=str(scope['last']),
                          week_start=('Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday')[scope['week_start']],
                          grouping='week' if weekly else 'day'),
            companies=[dict(id=c.id, name=c.name) for c in self.env.companies.filtered('active')],
            warehouses=[dict(id=w.id, name=w.display_name, company_id=w.company_id.id) for w in scope['warehouses']],
            metrics=metrics, trend=trend, comparison=warehouses,
            exceptions=[dict(code=k[0], severity=k[1], count=len(v), attempts=len({e.plan_id.id for e in v}))
                        for k, v in sorted(categories.items())],
            activity=[dict(id=p.id, reference=p.reference, revision=p.revision, state=p.state,
                           generated=str(p.generated_at), applied=str(p.applied_at) if p.applied_at else '',
                           warehouse=p.warehouse_id.display_name, generated_by=p.generated_by.display_name,
                           applied_by=p.applied_by.display_name or '',
                           original_m=projection['original_mm'] / 1000 if projection else None,
                           suggested_m=projection['suggested_mm'] / 1000 if projection else None)
                      for p in activity[:20] for projection in [verified_projection(p)]],
            warnings=([f'{excluded} selected publications excluded: missing or invalid verified reporting metrics. Ask an administrator to inspect the upgrade/reporting evidence.'] if excluded else []) +
                ['Blocked attempts include persisted records only. Legacy generation API errors are not persisted.',
                 'Historical exception occurrences do not indicate current unresolved issues.'])

    @api.model
    def get_drilldown(self, filters, kind, selector=None):
        scope, rows, excluded, generated, blocked, events, exceptions, activity, cohort = self._collect(filters)
        model = 'gt.pick.route.plan'
        if kind == 'generated':
            ids = generated.ids
        elif kind == 'publications':
            ids = events.ids
        elif kind == 'blocked':
            ids = blocked.ids
        elif kind == 'applied_pickings':
            unique = {}
            for p in events:
                unique.setdefault((p.company_id.id, p.original_picking_id), p.id)
            ids = list(unique.values())
        elif kind == 'savings':
            ids = cohort
        elif kind == 'warehouse':
            if type(selector) is not int or selector not in scope['warehouses'].ids:
                raise AccessError('Requested reporting scope is not authorized.')
            ids = [r['id'] for r in rows if r['warehouse'] == selector]
        elif kind == 'trend':
            if not isinstance(selector, str):
                raise ValidationError('Invalid trend selector.')
            weekly = (scope['last'] - scope['first']).days > 62
            ids = [r['id'] for r in rows if str(r['date'] - timedelta(days=(r['date'].weekday() - scope['week_start']) % 7) if weekly else r['date']) == selector]
        elif kind == 'exceptions':
            model = 'gt.pick.route.exception'
            if selector is not None and (not isinstance(selector, list) or len(selector) != 2 or
                                         any(not isinstance(v, str) for v in selector)):
                raise ValidationError('Invalid exception selector.')
            ids = exceptions.filtered(lambda e: selector is None or [e.code, e.severity] == selector).ids
        elif kind == 'activity':
            if type(selector) is not int or selector not in activity[:20].ids:
                raise AccessError('Requested activity is unavailable.')
            ids = [selector]
        else:
            raise ValidationError('Unsupported drill-down.')
        return dict(type='ir.actions.act_window', name='Authorized route reporting records', res_model=model,
                    view_mode='list,form', views=[(False, 'list'), (False, 'form')],
                    domain=[('id', 'in', ids)], context={'create': False, 'edit': False, 'delete': False})
