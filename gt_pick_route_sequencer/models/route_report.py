"""QWeb rendering contexts. Each registered report has a fixed access mode."""
from odoo import _, models
from odoo.exceptions import UserError
from odoo.tools.image import image_data_uri

from .visualization import MODULE


class PickListReport(models.AbstractModel):
    _name = 'gt.pick.route.report.context'
    _description = 'Authorized pick list report context'

    def _build_report(self, docids, *, historical):
        if not docids or len(docids) > 20 or len(docids) != len(set(docids)):
            raise UserError(_('Select between 1 and 20 distinct route revisions.'))
        documents = []
        for plan in self.env['gt.pick.route.plan'].browse(docids):
            payload = plan._pick_list_payload(historical=historical)
            plan.company_id.check_access('read')
            logo = plan.company_id.logo_web if not plan.company_id.uses_default_logo else False
            documents.append({'route': payload, 'logo': image_data_uri(logo) if logo else False})
        return {'documents': documents, 'historical': historical}


class OptimizedPickList(models.AbstractModel):
    _name = 'report.' + MODULE + '.optimized_pick_list'
    _inherit = 'gt.pick.route.report.context'
    _description = 'Optimized Pick List'

    def _get_report_values(self, docids, data=None):
        return self._build_report(docids, historical=False)


class HistoricalPickList(models.AbstractModel):
    _name = 'report.' + MODULE + '.historical_pick_list'
    _inherit = 'gt.pick.route.report.context'
    _description = 'Historical Picking Route — Reference Only'

    def _get_report_values(self, docids, data=None):
        return self._build_report(docids, historical=True)
