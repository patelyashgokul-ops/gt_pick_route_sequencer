import { after, animationFrame, expect, getFixture, test } from "@odoo/hoot";
import { App } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { getTemplate } from "@web/core/templates";

test("dashboard retains the newest filter response and does not show errors as zero", async () => {
    const pending = [];
    const orm = { call() {
        const deferred = Promise.withResolvers();
        pending.push(deferred);
        return deferred.promise;
    } };
    const Dashboard = registry.category("actions").get("gt_pick_route_sequencer.dashboard");
    const app = new App({ getTemplate, test: true });
    after(() => app.destroy());
    const component = await app.createRoot(Dashboard, {
        env: { services: { orm, action: {} } }, props: { action: {} },
    }).mount(getFixture());
    const second = component.load();
    const payload = (stamp) => ({ generated_at: stamp, companies: [{ id: 1, name: "Authorized" }],
        warehouses: [], scope: { company_ids: [1], timezone: "UTC" },
        interval: { first: "2026-01-01", last: "2026-01-31" },
        warnings: [], metrics: { generated: 0, publications: 0, exceptions: 0 },
        trend: [], comparison: [], exceptions: [], activity: [] });
    pending[1].resolve(payload("newer"));
    await second;
    pending[0].resolve(payload("older"));
    await animationFrame();
    expect(component.state.payload.generated_at).toBe("newer");
    component.state.payload.metrics.saved_seconds = 200;
    expect(component.cardUnit(["saved_seconds"])).toBe("min");
    expect(component.cardValue(["saved_seconds"])).toBe("3.33");
    expect(component.timeUnit(7200).symbol).toBe("h");
    const failure = component.load();
    pending[2].reject(new Error("unavailable"));
    await failure;
    expect(component.state.payload).toBe(null);
    expect(component.state.error.length > 0).toBe(true);
    expect(component.state.companies).toHaveLength(1);
    app.destroy();
    expect(component.dead).toBe(true);
});
