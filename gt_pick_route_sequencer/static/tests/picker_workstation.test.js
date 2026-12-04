import { after, animationFrame, expect, getFixture, test } from "@odoo/hoot";
import { App } from "@odoo/owl";
import { translatedTerms, translationLoaded } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { getTemplate } from "@web/core/templates";

test("a late verification result cannot replace the newest workstation state", async () => {
    const previouslyLoaded = translatedTerms[translationLoaded];
    translatedTerms[translationLoaded] = true;
    after(() => { translatedTerms[translationLoaded] = previouslyLoaded; });
    const pending = [];
    const orm = {
        call(model, method) {
            expect(model).toBe("gt.pick.route.plan");
            expect(method).toBe("get_picker_instructions");
            const response = Promise.withResolvers();
            pending.push(response);
            return response.promise;
        },
    };
    const tag = "gt_pick_route_sequencer.picker_workstation";
    const Workstation = registry.category("actions").get(tag);
    const app = new App({ getTemplate, test: true });
    after(() => app.destroy());
    const component = await app.createRoot(Workstation, {
        env: { services: { orm, action: {}, notification: {} } },
        props: { action: { tag, params: { recordId: 1 } } },
    }).mount(getFixture());
    const second = component.load();
    expect(pending).toHaveLength(2);
    pending[1].resolve({ mode: "unavailable", message: "Newer stale route", actions: {} });
    await second;
    pending[0].resolve({ mode: "unavailable", message: "Older verification result", actions: {} });
    await animationFrame();
    expect(component.payload.message).toBe("Newer stale route");
    const reloads = [];
    component.load = () => reloads.push("unexpected post-destroy refresh");
    app.destroy();
    window.dispatchEvent(new Event("focus"));
    document.dispatchEvent(new Event("visibilitychange"));
    expect(component.destroyed).toBe(true);
    expect(reloads).toHaveLength(0);
});
