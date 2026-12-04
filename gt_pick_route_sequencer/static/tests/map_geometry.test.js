import { expect, test } from "@odoo/hoot";
import { arrowPath, legPath, projectGeometry, setZoom } from "@gt_pick_route_sequencer/map_geometry";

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
