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
