from odoo.tests import TransactionCase, tagged
from odoo.tests.common import new_test_user


@tagged('post_install', '-at_install')
class RouteCase(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.manager=new_test_user(cls.env,login='route_manager_test',groups='gt_pick_route_sequencer.group_manager')
        cls.reader=new_test_user(cls.env,login='route_reader_test',groups='gt_pick_route_sequencer.group_user')
        cls.supervisor=new_test_user(cls.env,login='route_supervisor_test',groups='gt_pick_route_sequencer.group_supervisor')
        cls.warehouse=cls.env['stock.warehouse'].search([('company_id','=',cls.env.company.id)],limit=1)
        cls.company_a=cls.env.company
        cls.company_b=cls.env['res.company'].create({'name':'Fixture Company B'})
        cls.warehouse_a2=cls.env['stock.warehouse'].create({'name':'Fixture A2','code':'FXA2','company_id':cls.company_a.id})
        cls.warehouse_b1=cls.env['stock.warehouse'].with_company(cls.company_b).create({'name':'Fixture B1','code':'FXB1','company_id':cls.company_b.id})

    def layout(self, code='TEST'):
        return self.env['gt.pick.route.layout'].with_user(self.manager).create({'name':'Test layout','code':code,'company_id':self.env.company.id,'warehouse_id':self.warehouse.id})

    def node(self, layout, code='N', x=0, y=0):
        return layout.env['gt.pick.route.node'].with_user(self.manager).create({'name':code,'code':code,'layout_id':layout.id,'x_coordinate':x,'y_coordinate':y})

    def connected(self):
        layout=self.layout()
        node=self.node(layout)
        self.env['gt.pick.route.bin'].with_user(self.manager).create({'name':'Stock','layout_id':layout.id,'location_id':self.warehouse.lot_stock_id.id,'node_id':node.id})
        layout.write({'start_node_id':node.id,'end_node_id':node.id})
        return layout
