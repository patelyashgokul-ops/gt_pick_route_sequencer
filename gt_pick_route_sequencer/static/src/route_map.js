import { Component, onWillDestroy, onWillUpdateProps, signal, t, useProps } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { MAP_HEIGHT, MAP_WIDTH, arrowPath, legPath, projectGeometry, setZoom } from "./map_geometry";

export class RouteMap extends Component {
    static template = "gt_pick_route_sequencer.RouteMap";
    props = useProps({
        title: t.string(), kind: t.string(), geometry: t.object(), route: t.object().optional(),
        view: t.object(), selection: t.number().optional(), labels: t.boolean(),
        select: t.function().optional(),
    });
    svg = signal.ref();

    setup() {
        this.pointers = new Map();
        this.updateDrawing(this.props);
        onWillUpdateProps((next) => {
            if (next.geometry !== this.props.geometry || next.route !== this.props.route) {
                this.updateDrawing(next);
            }
        });
        onWillDestroy(() => this.pointers.clear());
    }

    updateDrawing(props) {
        this.nodes = projectGeometry(props.geometry);
        this.edgePath = legPath(props.geometry.edges.map((e) => ({ nodes: [e.from, e.to] })), this.nodes);
        this.routePath = props.route ? legPath(props.route.legs, this.nodes) : "";
        this.directions = props.route ? arrowPath(props.route.legs, this.nodes) : "";
        this.groups = new Map();
        this.mappings = new Map();
        for (const bin of props.geometry.bins) {
            if (!this.mappings.has(bin.node_id)) {
                this.mappings.set(bin.node_id, []);
            }
            this.mappings.get(bin.node_id).push(bin.bin_code || bin.location_name.split("/").at(-1));
        }
        for (const stop of props.route?.stops || []) {
            const node = this.nodes.get(stop.bin.node_id);
            // Distinct access nodes may also share the exact same coordinates.
            const key = `${node.screenX}/${node.screenY}`;
            if (!this.groups.has(key)) {
                this.groups.set(key, { key, node, stops: [] });
            }
            this.groups.get(key).stops.push(stop.sequence);
        }
    }

    get selectedLeg() {
        const leg = this.props.route?.legs[this.props.selection - 1];
        return leg ? {
            path: legPath([leg], this.nodes),
            arrows: arrowPath([leg], this.nodes, true),
        } : null;
    }

    get viewBox() {
        const { x, y, zoom } = this.props.view;
        return `${x} ${y} ${MAP_WIDTH / zoom} ${MAP_HEIGHT / zoom}`;
    }

    mapPoint(x, y) {
        const inverse = this.svg().getScreenCTM().inverse();
        return new DOMPoint(x, y).matrixTransform(inverse);
    }

    wheel(event) {
        const point = this.mapPoint(event.clientX, event.clientY);
        setZoom(this.props.view, this.props.view.zoom * (event.deltaY < 0 ? 1.16 : 1 / 1.16), point.x, point.y);
    }

    pointerDown(event) {
        if (event.button !== 0 || event.target.closest("[data-route-marker]")) {
            return;
        }
        this.svg().setPointerCapture(event.pointerId);
        this.pointers.set(event.pointerId, [event.clientX, event.clientY]);
    }

    pointerMove(event) {
        const previous = this.pointers.get(event.pointerId);
        if (!previous) {
            return;
        }
        const [x, y] = [event.clientX, event.clientY];
        this.pointers.set(event.pointerId, [x, y]);
        if (this.pointers.size === 2) {
            const [otherX, otherY] = [...this.pointers.entries()].find(([id]) => id !== event.pointerId)[1];
            const before = Math.hypot(previous[0] - otherX, previous[1] - otherY);
            const after = Math.hypot(x - otherX, y - otherY);
            if (before > 0) {
                const center = this.mapPoint((x + otherX) / 2, (y + otherY) / 2);
                setZoom(this.props.view, this.props.view.zoom * after / before, center.x, center.y);
            }
            return;
        }
        const a = this.mapPoint(...previous);
        const b = this.mapPoint(x, y);
        this.props.view.x += a.x - b.x;
        this.props.view.y += a.y - b.y;
    }

    pointerEnd(event) {
        this.pointers.delete(event.pointerId);
    }

    markerLabel(group) {
        return _t("Picking stops %s", group.stops.join(", "));
    }

    locationLabel(node) {
        const labels = this.mappings.get(node.id);
        if (!labels) {
            return node.code;
        }
        const label = labels[0];
        const shortened = label.length > 24 ? `${label.slice(0, 23)}…` : label;
        return labels.length > 1 ? `${shortened} +${labels.length - 1}` : shortened;
    }

    selectMarker(group) {
        const index = group.stops.indexOf(this.props.selection);
        this.props.select(group.stops[(index + 1) % group.stops.length]);
    }

    markerKey(event, group) {
        if (event.key === "Enter" || event.key === " ") {
            event.preventDefault();
            this.selectMarker(group);
        }
    }
}
