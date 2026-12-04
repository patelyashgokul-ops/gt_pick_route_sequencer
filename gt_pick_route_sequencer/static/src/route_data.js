import { _t } from "@web/core/l10n/translation";
import { useService } from "@web/core/utils/hooks";

const PLAN = "gt.pick.route.plan";
const LAYOUT = "gt.pick.route.layout";

export function useRouteData(recordId) {
    const orm = useService("orm");
    const action = useService("action");
    const call = (method, model = PLAN) => orm.call(model, method, [[recordId]]);
    const open = async (method) => action.doAction(await call(method));
    return {
        layout: () => call("get_layout_preview", LAYOUT),
        comparison: () => call("get_route_comparison"),
        reference: () => call("get_historical_route_reference"),
        instructions: () => call("get_picker_instructions"),
        workstation: () => open("action_open_picker_workstation"),
        historical: () => open("action_historical_route_reference"),
        apply: () => open("action_apply_route"),
        printCurrent: () => open("action_print_optimized_pick_list"),
        printHistorical: () => open("action_print_historical_pick_list"),
        picking: (id) => action.doAction({
            type: "ir.actions.act_window",
            name: _t("Standard Picking"),
            res_model: "stock.picking",
            res_id: id,
            views: [[false, "form"]],
        }),
    };
}

export function routeError(error) {
    if (error.data?.name === "odoo.exceptions.AccessError" ||
        error.data?.name === "odoo.exceptions.MissingError") {
        return _t("The requested route is not available to this user.");
    }
    if (error.data?.name === "odoo.exceptions.ValidationError") {
        return _t("Required route snapshot geometry could not be displayed. Ask a route manager to review this revision.");
    }
    return _t("Route information could not be verified. Retry or return to the standard picking.");
}

export function formatMetric(value, precision = 2) {
    return new Intl.NumberFormat(undefined, { maximumFractionDigits: precision }).format(value);
}

export function binCode(bin) {
    return [bin.aisle_code, bin.rack_code, bin.shelf_code, bin.bin_code].filter(Boolean).join(" / ");
}
