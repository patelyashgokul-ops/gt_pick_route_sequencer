import { after, expect, getFixture, test } from "@odoo/hoot";
import { App } from "@odoo/owl";
import { arrowPath, legPath, projectGeometry, setZoom } from "@gt_pick_route_sequencer/map_geometry";
import { RouteMap } from "@gt_pick_route_sequencer/route_map";
import { translatedTerms, translationLoaded } from "@web/core/l10n/translation";
import { getTemplate } from "@web/core/templates";

test("stored paths preserve every junction and return traversal", () => {
    const geometry = { bounds: [-10, -10, 0, 0], nodes: [
        { id: 1, x: -10, y: -10 }, { id: 2, x: -10, y: 0 }, { id: 3, x: 0, y: 0 },
    ] };
    const nodes = projectGeometry(geometry);
    expect(nodes.get(2).screenY).toBeLessThan(nodes.get(1).screenY);
    expect(legPath([{ nodes: [1, 2, 3, 2, 1] }, { nodes: [1] }], nodes))
        .toBe("M225 425 L225 75 L575 75 L225 75 L225 425 M225 425");
    expect(arrowPath([{ nodes: [1] }], nodes)).toBe("");
    expect(arrowPath([{ nodes: [1, 2, 3] }], nodes, true).split("M")).toHaveLength(3);
});

test("map zoom is bounded and retains its anchor", () => {
    const view = { x: 0, y: 0, zoom: 1 };
    setZoom(view, 2, 100, 100);
    expect(view).toEqual({ x: 50, y: 50, zoom: 2 });
    setZoom(view, 50, 0, 0);
    expect(view.zoom).toBe(8);
    setZoom(view, 0.01);
    expect(view.zoom).toBe(0.5);
});

test("one marker exposes and selects individual visits at a shared access node", async () => {
    const previouslyLoaded = translatedTerms[translationLoaded];
    translatedTerms[translationLoaded] = true;
    after(() => { translatedTerms[translationLoaded] = previouslyLoaded; });
    const node = { id: 1, code: "SHARED", x: 0, y: 0 };
    const bin = { location_name: "Warehouse/Stock/A", node_id: 1 };
    const app = new App({ getTemplate, test: true });
    after(() => app.destroy());
    const component = await app.createRoot(RouteMap, {
        props: {
            title: "Original", kind: "original",
            geometry: { nodes: [node], edges: [], bins: [bin], bounds: [0, 0, 0, 0], start: node, finish: node },
            route: { stops: [{ sequence: 1, bin }, { sequence: 2, bin }], legs: [] },
            view: { x: 0, y: 0, zoom: 1 }, selection: 1, labels: true,
            select: (sequence) => expect.step(sequence),
        },
    }).mount(getFixture());
    const marker = "[data-route-marker]";
    expect(marker).toHaveCount(1);
    expect(marker).toHaveAttribute("aria-label", "Picking stops 1, 2");
    component.selectMarker([...component.groups.values()][0]);
    expect.verifySteps([2]);
});
