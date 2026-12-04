export const MAP_WIDTH = 800;
export const MAP_HEIGHT = 500;

export function projectGeometry(geometry) {
    if (!geometry.bounds) {
        return new Map();
    }
    const [minX, minY, maxX, maxY] = geometry.bounds;
    const scale = Math.min(640 / Math.max(maxX - minX, 1), 350 / Math.max(maxY - minY, 1));
    const centerX = (minX + maxX) / 2;
    const centerY = (minY + maxY) / 2;
    return new Map(geometry.nodes.map((node) => [node.id, {
        ...node,
        screenX: MAP_WIDTH / 2 + (node.x - centerX) * scale,
        screenY: MAP_HEIGHT / 2 - (node.y - centerY) * scale,
    }]));
}

export function legPath(legs, nodes) {
    return legs.map((leg) => leg.nodes.map((id, index) => {
        const node = nodes.get(id);
        return `${index ? "L" : "M"}${node.screenX} ${node.screenY}`;
    }).join(" ")).join(" ");
}

export function arrowPath(legs, nodes, detailed = false) {
    return legs.flatMap((leg) => {
        const count = leg.nodes.length - 1;
        if (!count) {
            return [];
        }
        const indexes = detailed ? leg.nodes.slice(1).map((_, index) => index) : [Math.floor(count / 2)];
        return indexes.map((index) => {
            const a = nodes.get(leg.nodes[index]);
            const b = nodes.get(leg.nodes[index + 1]);
            const dx = b.screenX - a.screenX;
            const dy = b.screenY - a.screenY;
            const x = a.screenX + dx * 0.58;
            const y = a.screenY + dy * 0.58;
            const length = Math.hypot(dx, dy);
            if (!length) {
                return "";
            }
            const u = dx / length;
            const v = dy / length;
            const size = Math.min(7, length / 3);
            return `M${x - size * u + size / 2 * v} ${y - size * v - size / 2 * u}L${x} ${y}L${x - size * u - size / 2 * v} ${y - size * v + size / 2 * u}`;
        });
    }).join(" ");
}

export function setZoom(view, value, anchorX = MAP_WIDTH / 2, anchorY = MAP_HEIGHT / 2) {
    const zoom = Math.max(0.5, Math.min(8, value));
    const ratio = view.zoom / zoom;
    view.x = anchorX - (anchorX - view.x) * ratio;
    view.y = anchorY - (anchorY - view.y) * ratio;
    view.zoom = zoom;
}
