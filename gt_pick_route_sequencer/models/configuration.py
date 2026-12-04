import math

from odoo import api, fields, models, _

from odoo.exceptions import AccessError, ValidationError





def manager(env):

    if not env.su and not env.user.has_group('gt_pick_route_sequencer.group_manager'):

        raise AccessError(_('Pick Route Manager permission is required.'))





class Guard(models.AbstractModel):

    _name = 'gt.pick.route.guard'

    _description = 'Configuration protection'



    def _guard(self):

        manager(self.env)

        self.check_access('write')

        layouts = self if self._name == 'gt.pick.route.layout' else self.mapped('layout_id')

        if layouts:

            self.env.cr.execute('SELECT id FROM gt_pick_route_layout WHERE id IN %s ORDER BY id FOR UPDATE', [tuple(layouts.ids)])

            layouts.invalidate_recordset()

        if any(r.state != 'draft' for r in layouts):

            raise ValidationError(_('Activated geometry is immutable. Create a new revision.'))



    @api.model_create_multi

    def create(self, vals_list):

        manager(self.env)

        if self._name != 'gt.pick.route.layout':

            self.env['gt.pick.route.layout'].browse([v['layout_id'] for v in vals_list if v.get('layout_id')])._guard()

        result = super().create(vals_list)

        result._guard()

        return result



    def write(self, vals):

        self._guard()

        if self._name == 'gt.pick.route.edge' and 'distance_m' in vals:

            raise ValidationError(_('Distance is derived from endpoint geometry.'))

        if self._name == 'gt.pick.route.node' and any(k in vals and (vals[k] is None or vals[k] is False) for k in ('x_coordinate','y_coordinate')):

            raise ValidationError(_('Explicit coordinates are required; use numeric zero.'))

        if self._name == 'gt.pick.route.node':

            if any(k in vals and (not math.isfinite(vals[k]) or abs(vals[k]) > 100000) for k in ('x_coordinate','y_coordinate')):

                raise ValidationError(_('Coordinates must be finite within +/-100,000 metres.'))

            vals = dict(vals)

            for key in ('x_coordinate','y_coordinate'):

                if key in vals: vals[key] = round(vals[key], 3)

        if vals.get('layout_id'):

            self.env['gt.pick.route.layout'].browse(vals['layout_id'])._guard()

        result = super().write(vals)

        if self._name == 'gt.pick.route.layout':

            for layout in self:

                layout.node_ids._coordinates()

                layout.edge_ids._geometry()

                layout.bin_ids._relations()

        elif self._name == 'gt.pick.route.node':

            self.env['gt.pick.route.edge'].search(['|', ('from_node_id','in',self.ids), ('to_node_id','in',self.ids)])._geometry()

            self.env['gt.pick.route.bin'].search([('node_id','in',self.ids)])._relations()

        return result



    def unlink(self):

        self._guard()

        return super().unlink()





class Layout(models.Model):

    _name = 'gt.pick.route.layout'

    _inherit = 'gt.pick.route.guard'

    _description = 'Warehouse walking layout'

    _order = 'warehouse_id,code,revision desc,id'

    name = fields.Char(required=True)

    code = fields.Char(required=True,index=True)

    active = fields.Boolean(default=True)

    company_id = fields.Many2one('res.company',required=True,default=lambda s:s.env.company,index=True)

    warehouse_id = fields.Many2one('stock.warehouse',required=True,ondelete='restrict',index=True)

    # Native forms must omit lifecycle state from create; workflow actions own it.
    state = fields.Selection([('draft','Draft'),('active','Active'),('archived','Archived')],default='draft',required=True,readonly=True,copy=False)

    revision = fields.Integer(default=1,readonly=True,copy=False)

    aisle_ids = fields.One2many('gt.pick.route.aisle','layout_id')

    node_ids = fields.One2many('gt.pick.route.node','layout_id')

    edge_ids = fields.One2many('gt.pick.route.edge','layout_id')

    bin_ids = fields.One2many('gt.pick.route.bin','layout_id')

    start_node_id = fields.Many2one('gt.pick.route.node',ondelete='restrict',copy=False)

    end_node_id = fields.Many2one('gt.pick.route.node',ondelete='restrict',copy=False)

    walking_speed_mps = fields.Float(string='Walking Speed (m/s)',default=1.0,required=True,help='Metres per second; supported range 0.1 to 3.0.')

    validation_status = fields.Selection([('unchecked','Unchecked'),('valid','Valid'),('invalid','Invalid')],default='unchecked',readonly=True,copy=False)

    validation_summary = fields.Text(readonly=True,copy=False)

    validated_by = fields.Many2one('res.users',readonly=True,copy=False)

    validated_at = fields.Datetime(readonly=True,copy=False)

    activated_by = fields.Many2one('res.users',readonly=True,copy=False)

    activated_at = fields.Datetime(readonly=True,copy=False)

    notes = fields.Text()

    _identity = models.Constraint('unique(company_id,warehouse_id,code,revision)','Code and revision must be unique within a warehouse.')



    def init(self):

        self.env.cr.execute("CREATE UNIQUE INDEX IF NOT EXISTS gt_route_one_active ON gt_pick_route_layout(warehouse_id) WHERE state='active'")



    @api.model_create_multi

    def create(self, vals_list):

        if any(self._protected().intersection(v) for v in vals_list):

            raise AccessError(_('Workflow metadata cannot be supplied directly.'))

        return super().create(vals_list)



    def _protected(self):

        return {'state','revision','validation_status','validation_summary','validated_by','validated_at','activated_by','activated_at'}



    def write(self, vals):

        if self._protected().intersection(vals):

            raise AccessError(_('Use workflow actions to update metadata.'))

        return super().write(vals)



    def _metadata(self, vals):

        return super(Guard,self).write(vals)



    @api.constrains('company_id','warehouse_id','start_node_id','end_node_id','walking_speed_mps')

    def _relations(self):

        for r in self:

            r.warehouse_id.check_access('read')

            if r.company_id not in self.env.companies or r.warehouse_id.company_id != r.company_id:

                raise ValidationError(_('Warehouse and allowed company must match.'))

            if not math.isfinite(r.walking_speed_mps) or not 0.1 <= r.walking_speed_mps <= 3:

                raise ValidationError(_('Walking speed must be finite and between 0.1 and 3 m/s.'))

            if any(n.layout_id != r for n in r.start_node_id | r.end_node_id):

                raise ValidationError(_('Start and finish must belong to this layout.'))



    def _findings(self):

        self.ensure_one()

        self._relations()

        self.node_ids._coordinates()

        self.edge_ids._geometry()

        errors=[]

        nodes=self.node_ids.filtered('active')

        edges=self.edge_ids.filtered('active')

        bins=self.bin_ids.filtered('active')

        if not nodes: errors.append(_('Configure walking nodes.'))

        if not bins: errors.append(_('Configure storage bin mappings.'))

        if not self.start_node_id or not self.end_node_id: errors.append(_('Configure start and finish.'))

        graph={n.id:set() for n in nodes}

        for e in edges:

            if e.from_node_id.id not in graph or e.to_node_id.id not in graph:

                errors.append(_('Active connection references inactive nodes.'))

                continue

            graph[e.from_node_id.id].add(e.to_node_id.id)

            graph[e.to_node_id.id].add(e.from_node_id.id)

        seen=set()

        todo=[self.start_node_id.id] if self.start_node_id.id in graph else []

        while todo:

            n=todo.pop()

            if n not in seen:

                seen.add(n)

                todo.extend(graph[n]-seen)

        if self.end_node_id.id not in seen: errors.append(_('Finish is inactive or unreachable.'))

        bins._relations()

        for b in bins:

            if b.node_id.id not in seen: errors.append(_('Bin %s is inactive or disconnected.') % b.name)

        if any(n.aisle_id and not n.aisle_id.active for n in nodes): errors.append(_('Active nodes reference inactive aisles.'))

        if len(nodes)>5000 or len(edges)>10000 or len(bins)>10000: errors.append(_('Supported limits: 5,000 nodes, 10,000 edges and 10,000 bins.'))

        return list(dict.fromkeys(errors))



    def action_validate(self):

        self._guard()

        for r in self:

            errors=r._findings()

            r._metadata({'validation_status':'invalid' if errors else 'valid','validation_summary':'\n'.join(errors) if errors else _('Valid connected configuration.'),'validated_by':self.env.uid,'validated_at':fields.Datetime.now()})

        return True



    def _lock_warehouse(self):

        manager(self.env)

        self.check_access('write')

        self.env.cr.execute('SELECT id FROM stock_warehouse WHERE id IN %s ORDER BY id FOR UPDATE',[tuple(self.warehouse_id.ids)])
        # Version custom layout rows so a concurrent repeatable-read snapshot
        # retries instead of allocating a revision from an obsolete snapshot.
        self.flush_model()
        self.env.cr.execute('UPDATE gt_pick_route_layout SET revision=revision WHERE warehouse_id IN %s', [tuple(self.warehouse_id.ids)])



    def action_activate(self):

        self.ensure_one()

        self._lock_warehouse()

        self._guard()

        self.action_validate()

        if self.validation_status!='valid': raise ValidationError(self.validation_summary)

        previous = self.with_context(active_test=False).search([('warehouse_id','=',self.warehouse_id.id),('state','=','active')])
        previous._metadata({'state':'archived'})
        previous.flush_recordset(['state'])

        self._metadata({'state':'active','activated_by':self.env.uid,'activated_at':fields.Datetime.now()})

        return True



    def action_archive(self):

        self._lock_warehouse()

        self._metadata({'state':'archived'})

        return True



    def action_new_revision(self):

        self.ensure_one()

        self._lock_warehouse()

        revisions=self.with_context(active_test=False).search([('warehouse_id','=',self.warehouse_id.id),('code','=',self.code)])

        vals={k:self[k] for k in ('name','code','walking_speed_mps','notes')}

        vals.update(warehouse_id=self.warehouse_id.id,company_id=self.company_id.id,revision=max(revisions.mapped('revision'))+1)

        new=super(Layout,self).create([vals])

        aisles={a.id:a.copy({'layout_id':new.id}).id for a in self.with_context(active_test=False).aisle_ids}

        nodes={n.id:n.copy({'layout_id':new.id,'aisle_id':aisles.get(n.aisle_id.id)}).id for n in self.with_context(active_test=False).node_ids}

        for e in self.with_context(active_test=False).edge_ids:

            e.copy({'layout_id':new.id,'from_node_id':nodes[e.from_node_id.id],'to_node_id':nodes[e.to_node_id.id]})

        for b in self.with_context(active_test=False).bin_ids:

            b.copy({'layout_id':new.id,'node_id':nodes[b.node_id.id],'aisle_id':aisles.get(b.aisle_id.id)})

        new.write({'start_node_id':nodes.get(self.start_node_id.id),'end_node_id':nodes.get(self.end_node_id.id)})

        return {'type':'ir.actions.act_window','res_model':self._name,'res_id':new.id,'view_mode':'form'}



    def copy(self, default=None):

        raise ValidationError(_('Use Create New Revision.'))





class Child(models.AbstractModel):

    _name='gt.pick.route.child'

    _inherit='gt.pick.route.guard'

    _description='Layout component'

    layout_id=fields.Many2one('gt.pick.route.layout',required=True,ondelete='cascade',index=True)

    company_id=fields.Many2one(related='layout_id.company_id',store=True,index=True)

    warehouse_id=fields.Many2one(related='layout_id.warehouse_id',store=True,index=True)

    active=fields.Boolean(default=True)

    notes=fields.Text()



    @api.constrains('layout_id')

    def _relations(self):

        for r in self:

            r.layout_id.check_access('read')

            if r.company_id not in self.env.companies: raise ValidationError(_('Company is not allowed.'))

            for key in ('aisle_id','node_id','from_node_id','to_node_id'):

                if key in r._fields and r[key] and r[key].layout_id!=r.layout_id:

                    raise ValidationError(_('References must belong to the same layout.'))





class Aisle(models.Model):

    _name='gt.pick.route.aisle'

    _inherit='gt.pick.route.child'

    _description='Walking aisle'

    _order='sequence,code,id'

    name=fields.Char(required=True)

    code=fields.Char(required=True)

    sequence=fields.Integer(default=10)

    _code=models.Constraint('unique(layout_id,code)','Aisle code must be unique per layout.')

    _seq=models.Constraint('CHECK(sequence>=0)','Sequence must be nonnegative.')





class Node(models.Model):

    _name='gt.pick.route.node'

    _inherit='gt.pick.route.child'

    _description='Traversable walking access point'

    _order='code,id'

    name=fields.Char(required=True)

    code=fields.Char(required=True)

    aisle_id=fields.Many2one('gt.pick.route.aisle',ondelete='restrict')

    node_type=fields.Selection([('junction','Junction'),('aisle','Aisle access'),('bin','Bin access'),('station','Start/finish station')],required=True,default='junction')

    x_coordinate=fields.Float(string='X Coordinate (m)',required=True,digits=(12,3))

    y_coordinate=fields.Float(string='Y Coordinate (m)',required=True,digits=(12,3))

    _code=models.Constraint('unique(layout_id,code)','Node code must be unique per layout.')



    @api.model_create_multi

    def create(self, vals_list):

        if any(any(k not in v or v[k] is None or v[k] is False for k in ('x_coordinate','y_coordinate')) for v in vals_list):

            raise ValidationError(_('Explicit X/Y coordinates are required; zero is valid.'))

        if any(any(not math.isfinite(v[k]) or abs(v[k]) > 100000 for k in ('x_coordinate','y_coordinate')) for v in vals_list):

            raise ValidationError(_('Coordinates must be finite within +/-100,000 metres.'))

        vals_list = [dict(v, x_coordinate=round(v['x_coordinate'],3), y_coordinate=round(v['y_coordinate'],3)) for v in vals_list]

        return super().create(vals_list)



    @api.constrains('x_coordinate','y_coordinate','aisle_id','layout_id')

    def _coordinates(self):

        self._relations()

        for r in self:

            if any(not math.isfinite(v) or abs(v)>100000 for v in (r.x_coordinate,r.y_coordinate)):

                raise ValidationError(_('Coordinates must be finite within +/-100,000 metres.'))





class Edge(models.Model):

    _name='gt.pick.route.edge'

    _inherit='gt.pick.route.child'

    _description='Bidirectional rectilinear connection'

    from_node_id=fields.Many2one('gt.pick.route.node',required=True,ondelete='restrict')

    to_node_id=fields.Many2one('gt.pick.route.node',required=True,ondelete='restrict')

    distance_m=fields.Float(string='Walking Distance (m)',compute='_distance',store=True,digits=(12,3))

    @api.depends('from_node_id.code', 'to_node_id.code')
    def _compute_display_name(self):
        for edge in self:
            edge.display_name = '%s → %s' % (edge.from_node_id.code or '?', edge.to_node_id.code or '?')

    _self=models.Constraint('CHECK(from_node_id<>to_node_id)','Self connections are forbidden.')



    def init(self):

        self.env.cr.execute('CREATE UNIQUE INDEX IF NOT EXISTS gt_route_edge_pair ON gt_pick_route_edge(layout_id,LEAST(from_node_id,to_node_id),GREATEST(from_node_id,to_node_id))')



    @api.depends('from_node_id.x_coordinate','from_node_id.y_coordinate','to_node_id.x_coordinate','to_node_id.y_coordinate')

    def _distance(self):

        for r in self:

            r.distance_m=abs(r.from_node_id.x_coordinate-r.to_node_id.x_coordinate)+abs(r.from_node_id.y_coordinate-r.to_node_id.y_coordinate)



    @api.constrains('from_node_id','to_node_id','distance_m','layout_id')

    def _geometry(self):

        self._relations()

        for r in self:

            dx=round(r.from_node_id.x_coordinate-r.to_node_id.x_coordinate,3)

            dy=round(r.from_node_id.y_coordinate-r.to_node_id.y_coordinate,3)

            if (dx and dy) or not math.isfinite(r.distance_m) or r.distance_m<=0:

                raise ValidationError(_('Use positive rectilinear segments and an intermediate junction at every turn.'))





class Bin(models.Model):

    _name='gt.pick.route.bin'

    _inherit='gt.pick.route.child'

    _description='Storage bin access mapping'

    _order='manual_sequence,id'

    name=fields.Char(required=True)

    aisle_id=fields.Many2one('gt.pick.route.aisle',ondelete='restrict')

    location_id=fields.Many2one('stock.location',required=True,ondelete='restrict')

    node_id=fields.Many2one('gt.pick.route.node',required=True,ondelete='restrict')

    rack_code=fields.Char()

    shelf_code=fields.Char()

    bin_code=fields.Char()

    manual_sequence=fields.Integer(default=10)

    x_coordinate=fields.Float(related='node_id.x_coordinate')

    y_coordinate=fields.Float(related='node_id.y_coordinate')

    _bin_code=models.Constraint('unique(layout_id,bin_code)','Bin code must be unique within a layout when supplied.')
    _location=models.Constraint('unique(layout_id,location_id)','Location must be unique per layout.')

    _seq=models.Constraint('CHECK(manual_sequence>=0)','Priority must be nonnegative.')



    @api.constrains('layout_id','location_id','node_id','aisle_id')

    def _relations(self):

        super()._relations()

        self.location_id.check_access('read')

        for warehouse, mappings in self.grouped('warehouse_id').items():

            valid = self.env['stock.location'].search([('id','in',mappings.location_id.ids),('id','child_of',warehouse.view_location_id.id),('usage','=','internal'),'|',('company_id','=',False),('company_id','=',warehouse.company_id.id)])

            if set(valid.ids) != set(mappings.location_id.ids):

                raise ValidationError(_('Use an internal location within this warehouse and company.'))

        for r in self:

            if r.aisle_id and r.node_id.aisle_id!=r.aisle_id:

                raise ValidationError(_('Bin aisle must match the access node aisle.'))

