import { expect, test } from "@odoo/hoot";
import { Deferred } from "@web/core/utils/concurrency";
import { registry } from "@web/core/registry";
import { mockService, mountWithCleanup } from "@web/../tests/web_test_helpers";

test("a late verification result cannot replace the newest workstation state", async () => {
    const pending = [];
    mockService("orm", {
        call(model, method) {
            expect(model).toBe("gt.pick.route.plan");
            expect(method).toBe("get_picker_instructions");
            const response = new Deferred();
            pending.push(response);
            return response;
        },
    });
    const tag = "gt_pick_route_sequencer.picker_workstation";
    const Workstation = registry.category("actions").get(tag);
    const component = await mountWithCleanup(Workstation, {
        props: { action: { tag, params: { recordId: 1 } } },
    });
    const second = component.load();
    pending[1].resolve({ mode: "unavailable", message: "Newer stale route", actions: {} });
    await second;
    pending[0].resolve({ mode: "unavailable", message: "Older verification result", actions: {} });
    await pending[0];
    expect(component.payload.message).toBe("Newer stale route");
});
