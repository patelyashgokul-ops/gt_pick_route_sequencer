import { Component, onMounted, onWillDestroy, proxy, t, useProps } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { binCode, formatMetric, routeError, useRouteData } from "./route_data";
import { RouteMap } from "./route_map";
import { MAP_HEIGHT, MAP_WIDTH, setZoom } from "./map_geometry";

const PREFIX = "gt_pick_route_sequencer.";
const CHECK_INTERVAL = 45_000;

class RouteScreen extends Component {
    props = useProps({ action: t.object() });

    setup() {
        this.recordId = this.props.action.params?.recordId;
        this.data = useRouteData(this.recordId);
        this.notification = useService("notification");
        this.state = proxy({ payload: null, error: "", loading: true, busy: false });
        this.request = 0;
        this.destroyed = false;
        onWillDestroy(() => {
            this.destroyed = true;
            this.request++;
        });
        onMounted(() => this.load());
    }

    format = formatMetric;
    binCode = binCode;

    get payload() {
        return this.state.payload;
    }

    get partial() {
        return this.payload.coverage.some((row) => row.partial);
    }

    get lifecycleLabel() {
        return ({
            draft: _t("Draft"), active: _t("Active"), applied: _t("Applied"),
            superseded: _t("Superseded"), archived: _t("Archived"),
        })[this.payload.identity.state] || _t("Blocked");
    }

    get freshnessLabel() {
        return this.payload.freshness.status === "fresh" ? _t("Snapshot matches observed stock") : _t("Stale snapshot");
    }

    async load() {
        const token = ++this.request;
        this.state.loading = true;
        this.state.error = "";
        try {
            const result = await this.retrieve();
            if (token === this.request) {
                this.state.payload = result;
                this.onPayload(result);
            }
        } catch (error) {
            if (token === this.request) {
                this.state.payload = null;
                this.state.error = routeError(error);
            }
        } finally {
            if (token === this.request) {
                this.state.loading = false;
            }
        }
    }

    onPayload() {}

    async run(method) {
        if (this.state.busy) {
            return;
        }
        this.state.busy = true;
        try {
            await this.data[method]();
        } catch (error) {
            if (!this.destroyed) {
                this.notification.add(routeError(error), { type: "warning" });
                await this.load();
            }
        } finally {
            if (!this.destroyed) {
                this.state.busy = false;
            }
        }
    }

    openPicking() {
        return this.data.picking(this.payload.actions.picking);
    }
}

class MapScreen extends RouteScreen {
    static components = { RouteMap };

    setup() {
        super.setup();
        this.view = proxy({ x: 0, y: 0, zoom: 1 });
        this.map = proxy({ mode: "both", labels: true, kind: "suggested", original: 1, suggested: 1 });
    }

    zoomIn() { setZoom(this.view, this.view.zoom * 1.25); }
    zoomOut() { setZoom(this.view, this.view.zoom / 1.25); }
    fit() { Object.assign(this.view, { x: 0, y: 0, zoom: 1 }); }

    reset() {
        this.fit();
        this.map.labels = true;
    }

    pan(x, y) {
        this.view.x += x * MAP_WIDTH / this.view.zoom / 10;
        this.view.y += y * MAP_HEIGHT / this.view.zoom / 10;
    }

    switchMode(mode) {
        this.map.mode = mode;
        if (mode !== "both") {
            this.map.kind = mode;
        }
    }

    select(kind, sequence) {
        this.map.kind = kind;
        this.map[kind] = sequence;
    }

    selectFromList(event) {
        this.select(this.map.kind, Number(event.target.value));
    }

    get route() { return this.payload[this.map.kind]; }
    get leg() { return this.route.legs[this.map[this.map.kind] - 1]; }
    get stop() { return this.route.stops[this.map[this.map.kind] - 1]; }
    get nodeById() { return new Map(this.payload.geometry.nodes.map((node) => [node.id, node])); }

    get pathLabel() {
        const nodes = this.nodeById;
        return this.leg.nodes.map((id) => nodes.get(id).code).join(" → ");
    }
}

class LayoutPreview extends MapScreen {
    static template = PREFIX + "LayoutPreview";
    get title() { return _t("Warehouse Layout Preview"); }
    retrieve() { return this.data.layout(); }
}

class RouteComparison extends MapScreen {
    static template = PREFIX + "RouteComparison";
    get title() { return _t("Route Comparison"); }
    retrieve() {
        return this.props.action.tag === PREFIX + "route_reference" ? this.data.reference() : this.data.comparison();
    }

    get metricCards() {
        const m = this.payload.metrics;
        return [
            [_t("Original Distance"), m.originalM, _t("m")],
            [_t("Suggested Distance"), m.suggestedM, _t("m")],
            [_t("Distance Saved"), m.savedM, _t("m")],
            [_t("Distance Improvement"), m.percent, "%"],
            [_t("Original Walking Time"), m.originalSeconds, _t("s")],
            [_t("Estimated Walking Time Saved"), m.savedSeconds, _t("s")],
        ];
    }
}

class PickerWorkstation extends RouteScreen {
    static template = PREFIX + "PickerWorkstation";
    get title() { return _t("Picker Workstation"); }

    setup() {
        super.setup();
        this.reader = proxy({ index: 0, query: "", expanded: true, lastCheck: "", recovery: null });
        let timer;
        const recheckOnReturn = () => {
            if (!document.hidden && !this.state.loading) {
                this.load();
            }
        };
        onMounted(() => {
            window.addEventListener("focus", recheckOnReturn);
            document.addEventListener("visibilitychange", recheckOnReturn);
            timer = window.setInterval(() => {
                if (!document.hidden && !this.state.loading && this.payload?.mode === "current") {
                    this.load();
                }
            }, CHECK_INTERVAL);
        });
        onWillDestroy(() => {
            window.clearInterval(timer);
            window.removeEventListener("focus", recheckOnReturn);
            document.removeEventListener("visibilitychange", recheckOnReturn);
        });
    }

    retrieve() { return this.data.instructions(); }

    onPayload(result) {
        this.reader.recovery = result.actions;
        if (result.mode === "current") {
            this.reader.lastCheck = result.freshness.checkedAt;
            this.reader.index = Math.min(this.reader.index, result.suggested.stops.length - 1);
        }
    }

    get visibleStops() {
        const query = this.reader.query.trim().toLocaleLowerCase();
        const stops = this.payload.suggested.stops;
        if (!query) {
            return stops;
        }
        return stops.filter((stop) => [String(stop.sequence), stop.bin.location_name, binCode(stop.bin),
            ...stop.lines.map((line) => line.product_name)].some((text) => text.toLocaleLowerCase().includes(query)));
    }

    jump(index) {
        this.reader.index = index;
        this.reader.expanded = true;
        this.reader.query = "";
        requestAnimationFrame(() => {
            if (!this.destroyed) {
                document.getElementById(`gt-picker-${this.recordId}-${index + 1}`)?.focus({ preventScroll: true });
                document.getElementById(`gt-picker-${this.recordId}-${index + 1}`)?.scrollIntoView({ block: "nearest" });
            }
        });
    }

    toggle(index) {
        if (this.reader.index === index) {
            this.reader.expanded = !this.reader.expanded;
        } else {
            this.reader.index = index;
            this.reader.expanded = true;
        }
    }

    async print() {
        await this.load();
        if (!this.destroyed && !this.state.loading && this.payload?.mode === "current") {
            await this.run("printCurrent");
        }
    }

    openPicking() {
        return this.data.picking(this.reader.recovery.picking);
    }
}

registry.category("actions").add(PREFIX + "layout_preview", LayoutPreview);
registry.category("actions").add(PREFIX + "route_comparison", RouteComparison);
registry.category("actions").add(PREFIX + "route_reference", RouteComparison);
registry.category("actions").add(PREFIX + "picker_workstation", PickerWorkstation);
