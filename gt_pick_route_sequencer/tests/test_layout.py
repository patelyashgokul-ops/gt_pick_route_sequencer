from odoo.exceptions import AccessError, ValidationError
from .common import RouteCase


class TestFoundation(RouteCase):
    def test_valid_single_node(self):
        layout=self.connected()
        layout.action_validate()
        self.assertEqual(layout.validation_status,'valid')
        layout.action_activate()
        self.assertEqual(layout.state,'active')

    def test_zero_coordinates(self):
        n=self.node(self.layout())
        self.assertEqual((n.x_coordinate,n.y_coordinate),(0,0))

    def test_missing_coordinates(self):
        with self.assertRaises(ValidationError):
            self.env['gt.pick.route.node'].with_user(self.manager).create({'name':'N','code':'N','layout_id':self.layout().id})

    def test_nonfinite_coordinate(self):
        with self.assertRaises(ValidationError), self.cr.savepoint(): self.node(self.layout(),x=float('inf'))

    def test_speed(self):
        with self.assertRaises(ValidationError), self.cr.savepoint(): self.layout().write({'walking_speed_mps':0})

    def test_edge_distance(self):
        l=self.layout(); a=self.node(l); b=self.node(l,'B',x=5)
        e=self.env['gt.pick.route.edge'].with_user(self.manager).create({'layout_id':l.id,'from_node_id':a.id,'to_node_id':b.id})
        self.assertEqual(e.distance_m,5)

    def test_diagonal(self):
        l=self.layout(); a=self.node(l); b=self.node(l,'B',x=5,y=5)
        with self.assertRaises(ValidationError), self.cr.savepoint():
            self.env['gt.pick.route.edge'].with_user(self.manager).create({'layout_id':l.id,'from_node_id':a.id,'to_node_id':b.id})

    def test_invalid_activation(self):
        with self.assertRaises(ValidationError): self.layout().action_activate()

    def test_immutable(self):
        l=self.connected(); l.action_activate()
        with self.assertRaises(ValidationError): l.node_ids.write({'x_coordinate':3})

    def test_direct_state(self):
        with self.assertRaises(AccessError): self.layout().write({'state':'active'})

    def test_reader(self):
        l=self.connected().with_user(self.reader)
        self.assertTrue(l.name)
        with self.assertRaises(AccessError): l.action_activate()
        with self.assertRaises(AccessError): l.node_ids.write({'name':'Changed'})

    def test_supervisor(self):
        with self.assertRaises(AccessError): self.connected().with_user(self.supervisor).write({'name':'Changed'})

    def test_revision(self):
        l=self.connected(); l.action_activate()
        action=l.action_new_revision()
        new=self.env[l._name].browse(action['res_id'])
        self.assertEqual(new.revision,2)
        self.assertEqual(new.start_node_id.layout_id,new)
        self.assertNotEqual(l.node_ids,new.node_ids)

    def test_replacement(self):
        l=self.connected(); l.action_activate()
        action=l.action_new_revision()
        new=self.env[l._name].browse(action['res_id']).with_user(self.manager)
        new.action_activate()
        self.assertEqual(l.state,'archived')
        self.assertEqual(new.state,'active')

    def test_disconnected(self):
        l=self.connected(); n=self.node(l,'Isolated',x=10)
        l.write({'end_node_id':n.id}); l.action_validate()
        self.assertEqual(l.validation_status,'invalid')

    def test_operation_default(self):
        self.assertFalse(self.warehouse.out_type_id.gt_route_sequencing_enabled)

    def test_operation_authorization(self):
        with self.assertRaises(AccessError): self.warehouse.out_type_id.with_user(self.reader).write({'gt_route_sequencing_enabled':True})

    def test_foreign_start(self):
        l=self.layout(); other=self.layout('OTHER'); n=self.node(other)
        with self.assertRaises(ValidationError), self.cr.savepoint(): l.write({'start_node_id':n.id})

    def test_cross_layout_edge(self):
        l=self.layout(); a=self.node(l); b=self.node(self.layout('OTHER'))
        with self.assertRaises(ValidationError), self.cr.savepoint():
            self.env['gt.pick.route.edge'].with_user(self.manager).create({'layout_id':l.id,'from_node_id':a.id,'to_node_id':b.id})

    def test_external_bin(self):
        l=self.layout(); n=self.node(l)
        with self.assertRaises(ValidationError), self.cr.savepoint():
            self.env['gt.pick.route.bin'].with_user(self.manager).create({'name':'External','layout_id':l.id,'node_id':n.id,'location_id':self.env.ref('stock.stock_location_customers').id})

    def test_shared_access(self):
        l=self.connected()
        loc=self.env['stock.location'].create({'name':'Second bin','usage':'internal','location_id':self.warehouse.lot_stock_id.id,'company_id':self.env.company.id})
        self.env['gt.pick.route.bin'].with_user(self.manager).create({'name':'Second','layout_id':l.id,'node_id':l.start_node_id.id,'location_id':loc.id})
        l.action_validate(); self.assertEqual(l.validation_status,'valid')

    def test_reader_create(self):
        with self.assertRaises(AccessError): self.env['gt.pick.route.layout'].with_user(self.reader).create({'name':'X','code':'X','warehouse_id':self.warehouse.id})

    def test_reader_delete(self):
        with self.assertRaises(AccessError): self.connected().node_ids.with_user(self.reader).unlink()

    def test_context_bypass(self):
        with self.assertRaises(AccessError): self.layout().with_user(self.reader).with_context(skip_security=True,route_manager=True).action_archive()

    def test_metadata_create(self):
        with self.assertRaises(AccessError): self.env['gt.pick.route.layout'].with_user(self.manager).create({'name':'X','code':'X','warehouse_id':self.warehouse.id,'state':'active'})

    def test_active_child_create(self):
        l=self.connected(); l.action_activate()
        with self.assertRaises(ValidationError): self.node(l,'NEW')

    def test_archived_immutable(self):
        l=self.connected(); l.action_archive()
        with self.assertRaises(ValidationError): l.write({'notes':'Changed'})

    def test_company_isolation(self):
        company=self.env['res.company'].create({'name':'Route Company B'})
        wh=self.env['stock.warehouse'].with_company(company).create({'name':'Route B','code':'RTB','company_id':company.id})
        manager_b=self.manager.with_user(self.env.user)
        manager_b.write({'company_ids':[(4,company.id)]})
        layout=self.env['gt.pick.route.layout'].with_user(self.manager).with_company(company).create({'name':'B','code':'B','company_id':company.id,'warehouse_id':wh.id})
        visible=self.env['gt.pick.route.layout'].with_user(self.reader).search([('id','=',layout.id)])
        self.assertFalse(visible)
        with self.assertRaises(AccessError): layout.with_user(self.reader).read(['name'])

    def test_warehouse_company_mismatch(self):
        company=self.env['res.company'].create({'name':'Route B'})
        self.manager.write({'company_ids':[(4,company.id)]})
        with self.assertRaises(ValidationError), self.cr.savepoint():
            self.env['gt.pick.route.layout'].with_user(self.manager).with_context(allowed_company_ids=[self.env.company.id,company.id]).create({'name':'Bad','code':'BAD','warehouse_id':self.warehouse.id,'company_id':company.id})

    def test_independent_warehouse(self):
        wh=self.env['stock.warehouse'].create({'name':'Route A2','code':'RTA2','company_id':self.env.company.id})
        l=self.layout()
        other=self.env['gt.pick.route.layout'].with_user(self.manager).create({'name':'A2','code':'TEST','warehouse_id':wh.id,'company_id':self.env.company.id})
        self.assertNotEqual(l.warehouse_id,other.warehouse_id)
        n=self.node(other)
        with self.assertRaises(ValidationError), self.cr.savepoint():
            self.env['gt.pick.route.bin'].with_user(self.manager).create({'name':'Foreign','layout_id':other.id,'node_id':n.id,'location_id':self.warehouse.lot_stock_id.id})

    def test_duplicate_layout(self):
        from psycopg2 import IntegrityError
        self.layout()
        with self.assertRaises(IntegrityError), self.cr.savepoint(): self.layout()

    def test_duplicate_node(self):
        from psycopg2 import IntegrityError
        l=self.layout(); self.node(l)
        with self.assertRaises(IntegrityError), self.cr.savepoint(): self.node(l)

    def test_duplicate_aisle(self):
        from psycopg2 import IntegrityError
        vals={'name':'A','code':'A','layout_id':self.layout().id}
        model=self.env['gt.pick.route.aisle'].with_user(self.manager)
        model.create(vals)
        with self.assertRaises(IntegrityError), self.cr.savepoint(): model.create(vals)

    def test_reversed_duplicate_edge(self):
        from psycopg2 import IntegrityError
        l=self.layout(); a=self.node(l); b=self.node(l,'B',x=5)
        model=self.env['gt.pick.route.edge'].with_user(self.manager)
        model.create({'layout_id':l.id,'from_node_id':a.id,'to_node_id':b.id})
        with self.assertRaises(IntegrityError), self.cr.savepoint(): model.create({'layout_id':l.id,'from_node_id':b.id,'to_node_id':a.id})

    def test_zero_length(self):
        l=self.layout(); a=self.node(l); b=self.node(l,'B')
        with self.assertRaises(ValidationError), self.cr.savepoint(): self.env['gt.pick.route.edge'].with_user(self.manager).create({'layout_id':l.id,'from_node_id':a.id,'to_node_id':b.id})

    def test_duplicate_bin(self):
        from psycopg2 import IntegrityError
        l=self.connected()
        with self.assertRaises(IntegrityError), self.cr.savepoint(): l.bin_ids.copy()

    def test_inactive_node(self):
        l=self.connected(); l.start_node_id.active=False; l.action_validate()
        self.assertEqual(l.validation_status,'invalid')

    def test_manifest(self):
        from odoo.modules.module import get_manifest
        m=get_manifest('gt_pick_route_sequencer')
        self.assertEqual(m['price'],149.0)
        self.assertEqual(m['currency'],'USD')
        self.assertEqual(m['license'],'OPL-1')
        self.assertEqual(m['depends'],['stock', 'web'])

    def test_self_edge(self):
        from psycopg2 import IntegrityError
        l=self.layout(); n=self.node(l)
        with self.assertRaises((IntegrityError,ValidationError)), self.cr.savepoint():
            self.env['gt.pick.route.edge'].with_user(self.manager).create({'layout_id':l.id,'from_node_id':n.id,'to_node_id':n.id})

    def test_duplicate_edge(self):
        from psycopg2 import IntegrityError
        l=self.layout(); a=self.node(l); b=self.node(l,'B',x=2)
        vals={'layout_id':l.id,'from_node_id':a.id,'to_node_id':b.id}
        model=self.env['gt.pick.route.edge'].with_user(self.manager); model.create(vals)
        with self.assertRaises(IntegrityError), self.cr.savepoint(): model.create(vals)

    def test_child_foreign_company(self):
        self.manager.write({'company_ids':[(4,self.company_b.id)]})
        other=self.env['gt.pick.route.layout'].with_user(self.manager).with_company(self.company_b).create({'name':'B','code':'B','company_id':self.company_b.id,'warehouse_id':self.warehouse_b1.id})
        b=self.node(other.with_company(self.company_b))
        l=self.layout(); a=self.node(l)
        with self.assertRaises((AccessError,ValidationError)), self.cr.savepoint():
            self.env['gt.pick.route.edge'].with_user(self.manager).with_context(allowed_company_ids=[self.company_a.id,self.company_b.id]).create({'layout_id':l.id,'from_node_id':a.id,'to_node_id':b.id})

    def test_company_write(self):
        l=self.layout()
        with self.assertRaises((AccessError,ValidationError)), self.cr.savepoint(): l.write({'company_id':self.company_b.id})

    def test_audit_write(self):
        with self.assertRaises(AccessError): self.layout().write({'validated_by':self.manager.id})

    def test_one2many_user(self):
        with self.assertRaises(AccessError): self.layout().with_user(self.reader).write({'node_ids':[(0,0,{'name':'X','code':'X','x_coordinate':0,'y_coordinate':0})]})

    def test_active_delete(self):
        l=self.connected(); l.action_activate()
        with self.assertRaises(ValidationError): l.bin_ids.unlink()

    def test_missing_bin(self):
        l=self.layout(); n=self.node(l); l.write({'start_node_id':n.id,'end_node_id':n.id}); l.action_validate()
        self.assertEqual(l.validation_status,'invalid')

    def test_disconnected_bin(self):
        l=self.connected(); n=self.node(l,'X',x=10); l.bin_ids.write({'node_id':n.id}); l.action_validate()
        self.assertIn('disconnected',l.validation_summary)

    def test_no_stock_mutation(self):
        before=self.warehouse.lot_stock_id.read(['name','location_id','usage','company_id'])
        l=self.connected(); l.action_activate(); l.action_new_revision()
        self.assertEqual(before,self.warehouse.lot_stock_id.read(['name','location_id','usage','company_id']))

    def test_incoming_disabled(self):
        with self.assertRaises(ValidationError), self.cr.savepoint(): self.warehouse.in_type_id.with_user(self.manager).write({'gt_route_sequencing_enabled':True})

    def test_representative_graph(self):
        import time
        l=self.connected()
        nodes=self.env['gt.pick.route.node'].with_user(self.manager).create([{'name':str(i),'code':'P'+str(i),'layout_id':l.id,'x_coordinate':i+1,'y_coordinate':0} for i in range(250)])
        chain=l.start_node_id+nodes
        self.env['gt.pick.route.edge'].with_user(self.manager).create([{'layout_id':l.id,'from_node_id':a.id,'to_node_id':b.id} for a,b in zip(chain,chain[1:])])
        l.write({'end_node_id':nodes[-1].id})
        start=time.monotonic(); l.action_validate(); elapsed=time.monotonic()-start
        self.assertEqual(l.validation_status,'valid')
        self.assertLess(elapsed,10,'251-node connectivity validation exceeded 10 seconds')

    def test_standard_stock_workflow(self):
        product=self.env['product.product'].create({'name':'Route Workflow Product','is_storable':True})
        source=self.warehouse.lot_stock_id
        self.env['stock.quant']._update_available_quantity(product,source,5)
        picking=self.env['stock.picking'].create({'picking_type_id':self.warehouse.out_type_id.id,'location_id':source.id,'location_dest_id':self.env.ref('stock.stock_location_customers').id})
        move=self.env['stock.move'].create({'product_id':product.id,'product_uom_qty':2,'uom_id':product.uom_id.id,'picking_id':picking.id,'location_id':source.id,'location_dest_id':picking.location_dest_id.id})
        picking.action_confirm(); picking.action_assign()
        self.assertEqual(picking.state,'assigned')
        before=move.move_line_ids.read(['product_id','quantity','uom_id','location_id','location_dest_id','lot_id','owner_id','package_id','result_package_id'])
        layout=self.connected(); layout.action_activate(); layout.action_new_revision()
        self.assertEqual(before,move.move_line_ids.read(['product_id','quantity','uom_id','location_id','location_dest_id','lot_id','owner_id','package_id','result_package_id']))
        move.picked=True
        picking.button_validate()
        self.assertEqual(picking.state,'done')

    def test_unauthorized_child_create(self):
        l=self.layout()
        with self.assertRaises(AccessError): self.env['gt.pick.route.node'].with_user(self.reader).create({'layout_id':l.id,'name':'X','code':'X','x_coordinate':0,'y_coordinate':0})

    def test_cross_company_bin(self):
        l=self.layout(); n=self.node(l)
        self.manager.write({'company_ids':[(4,self.company_b.id)]})
        with self.assertRaises((AccessError,ValidationError)), self.cr.savepoint():
            self.env['gt.pick.route.bin'].with_user(self.manager).with_context(allowed_company_ids=[self.company_a.id,self.company_b.id]).create({'name':'Foreign','layout_id':l.id,'node_id':n.id,'location_id':self.warehouse_b1.lot_stock_id.id})


    def test_duplicate_bin_code(self):
        from psycopg2 import IntegrityError
        l=self.connected(); l.bin_ids.write({'bin_code':'UNIQUE'})
        loc=self.env['stock.location'].create({'name':'Second','usage':'internal','location_id':self.warehouse.lot_stock_id.id,'company_id':self.env.company.id})
        with self.assertRaises(IntegrityError), self.cr.savepoint():
            self.env['gt.pick.route.bin'].with_user(self.manager).create({'name':'Second','layout_id':l.id,'node_id':l.start_node_id.id,'location_id':loc.id,'bin_code':'UNIQUE'})
