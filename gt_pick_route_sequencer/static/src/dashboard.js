import { Component, onMounted, onWillDestroy, proxy, t, useProps } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { _t } from "@web/core/l10n/translation";

function dashboardError(error) {
    if (error.data?.name === "odoo.exceptions.AccessError") {
        return _t("Requested reporting scope is not authorized.");
    }
    if (error.data?.name === "odoo.exceptions.ValidationError") {
        return error.data.message || _t("Review the reporting dates and filters.");
    }
    return _t("Refresh or adjust the reporting filters and try again.");
}

export const KPI_CARDS = [
    ["generated", "Routes Generated", "generated", ""],
    ["publications", "Applied Publications", "publications", ""],
    ["applied_pickings", "Pickings with Applied Routes", "applied_pickings", ""],
    ["original_m", "Original Walking Distance", "savings", "m"],
    ["suggested_m", "Suggested Walking Distance", "savings", "m"],
    ["saved_m", "Estimated Distance Saved", "savings", "m"],
    ["saved_seconds", "Estimated Walking Time Saved", "savings", "s"],
    ["improvement", "Planned Distance Improvement", "savings", "%"],
    ["blocked", "Recorded Blocked Attempts", "blocked", ""],
    ["exceptions", "Planning Exceptions", "exceptions", ""],
];

export class RouteDashboard extends Component {
    static template = "gt_pick_route_sequencer.Dashboard";
    props = useProps({ action: t.object() });
    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.state = proxy({ payload: null, loading: true, error: "", period: "this_month",
            company: "", warehouse: "", start: "", end: "", companies: [], warehouses: [] });
        this.request = 0;
        this.dead = false;
        onMounted(() => this.load());
        onWillDestroy(() => { this.dead = true; this.request++; });
    }
    cards = KPI_CARDS;
    format(value) {
        return new Intl.NumberFormat(undefined, { maximumFractionDigits: 2 }).format(value);
    }
    timeUnit(seconds) {
        return seconds >= 3600 ? { divisor: 3600, symbol: "h", label: "Hours" }
            : seconds >= 60 ? { divisor: 60, symbol: "min", label: "Minutes" }
                : { divisor: 1, symbol: "s", label: "Seconds" };
    }
    cardValue(card) {
        const value = this.state.payload.metrics[card[0]];
        return this.format(card[0] === "saved_seconds" ? value / this.timeUnit(value).divisor : value);
    }
    cardUnit(card) {
        return card[0] === "saved_seconds" ? this.timeUnit(this.state.payload.metrics.saved_seconds).symbol : card[3];
    }
    filters() {
        const filters = { period: this.state.period };
        if (this.state.company === "all") {
            filters.company_ids = this.state.companies.map((c) => c.id);
        } else if (this.state.company) {
            filters.company_ids = [Number(this.state.company)];
        }
        if (this.state.warehouse) filters.warehouse_ids = [Number(this.state.warehouse)];
        if (filters.period === "custom") {
            filters.start = this.state.start;
            filters.end = this.state.end;
        }
        return filters;
    }
    async load() {
        const token = ++this.request;
        this.state.loading = true;
        this.state.error = "";
        try {
            const filters = this.filters();
            const payload = await this.orm.call("gt.pick.route.analytics", "get_dashboard", [filters]);
            if (!this.dead && token === this.request) {
                this.loadedFilters = filters;
                this.state.payload = payload;
                this.state.companies = payload.companies;
                this.state.warehouses = payload.warehouses;
                if (!this.state.company) this.state.company = String(payload.scope.company_ids[0]);
            }
        } catch (error) {
            if (!this.dead && token === this.request) {
                this.state.payload = null;
                this.state.error = dashboardError(error);
            }
        } finally {
            if (!this.dead && token === this.request) this.state.loading = false;
        }
    }
    changeCompany(event) {
        this.state.company = event.target.value;
        this.state.warehouse = "";
        this.load();
    }
    changePeriod(event) {
        this.state.period = event.target.value;
        if (this.state.period !== "custom") this.load();
    }
    changeWarehouse(event) {
        this.state.warehouse = event.target.value;
        this.load();
    }
    get maximumDistance() {
        return Math.max(1, ...this.state.payload.trend.map((r) => r.original_m));
    }
    get maximumTime() {
        return Math.max(1, ...this.state.payload.trend.map((r) => r.saved_seconds));
    }
    async drill(kind, selector = null) {
        try {
            const result = await this.orm.call("gt.pick.route.analytics", "get_drilldown", [this.loadedFilters, kind, selector]);
            if (!this.dead) await this.action.doAction(result);
        } catch (error) {
            if (!this.dead) this.state.error = dashboardError(error);
        }
    }
}
registry.category("actions").add("gt_pick_route_sequencer.dashboard", RouteDashboard);
