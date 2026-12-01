"""Compact building workflow: one building, one cell and one state at a time."""
import bpy
import json
from bpy.props import BoolProperty,EnumProperty,PointerProperty,StringProperty,IntProperty
from sr_impex.utilities.building_export import (
    find_building,create_grid,state_collections,child,CELL_ID,STATE_ID,TRANSITIONS,
)
from .bmg_state_editor import MESHGRID_BLOB_KEY,switch_meshset_state,stop_damage_preview

_CACHE={}
STATE_NAMES={0:'Intact',1:'Damage Stage 1',2:'Damaged',3:'Destroyed'}


def inventory(context):
    root=find_building(context)
    signature=(root.get(MESHGRID_BLOB_KEY),tuple((c.as_pointer(),c.get(CELL_ID),c.get(STATE_ID),
        c.get(TRANSITIONS),c.get('bmg_state_fx')) for c in root.children_recursive))
    cached=_CACHE.get(root.as_pointer())
    if cached and cached[0]==signature:return cached[1]
    grid=create_grid(root);states=state_collections(root)
    cells=[i for i,m in enumerate(grid.mesh_modules) if m.has_mesh_set]
    center=len(grid.mesh_modules)//2
    if not cells:cells=[center]
    cell_items=[];state_items={}
    for i in cells:
        x,z=i//grid.expanded_width-grid.grid_width,i%grid.expanded_width-grid.grid_height
        cell_items.append((str(i),f'Cell ({x}, {z})',f'Building cell at X {x}, Z {z}',i))
        meshset=grid.mesh_modules[i].state_based_mesh_set
        ids=sorted({sid for cell,sid in states if cell==i} |
            ({s.state_id for s in meshset.mesh_states}|{t.target_state for t in meshset.transitions} if meshset else set()))
        if not ids:ids=[0]
        state_items[i]=[(str(sid),STATE_NAMES.get(sid,f'State {sid}'),
            f'Building state {sid}; only existing state resources are displayed',n) for n,sid in enumerate(ids)]
    result=(root,grid,states,cell_items,state_items)
    _CACHE[root.as_pointer()]=(signature,result)
    return result


def selected(context):
    root,grid,states,cells,items=inventory(context)
    cell=int(root.get('_bmg_edit_cell',cells[0][0]))
    if cell not in items:cell=int(cells[0][0])
    state=int(root.get('_bmg_edit_state',items[cell][0][0]))
    if str(state) not in {r[0] for r in items[cell]}:state=int(items[cell][0][0])
    return root,grid,states,cell,state


def _cell_items(self,context):
    try:return inventory(context)[3]
    except (ValueError,KeyError,ReferenceError):return [('NONE','Select a building','',0)]


def _cell_get(self):
    try:return selected(bpy.context)[3]
    except (ValueError,KeyError,ReferenceError):return 0


def _cell_set(self,value):
    try:find_building(bpy.context)['_bmg_edit_cell']=value
    except ValueError:pass


def _state_items(self,context):
    try:
        root,grid,states,cell,state=selected(context)
        return inventory(context)[4][cell]
    except (ValueError,KeyError,ReferenceError):return [('NONE','No states','',0)]


def _state_get(self):
    try:
        root,grid,states,cell,state=selected(bpy.context)
        return next(r[3] for r in inventory(bpy.context)[4][cell] if r[0]==str(state))
    except (ValueError,KeyError,ReferenceError,StopIteration):return 0


def _state_set(self,value):
    try:
        row=next(r for r in _state_items(self,bpy.context) if r[3]==value)
        find_building(bpy.context)['_bmg_edit_state']=row[0]
    except (ValueError,StopIteration):pass


def _rotation_get(self):
    try:
        root,grid,states,cell,state=selected(bpy.context)
        return grid.mesh_modules[cell].rotation
    except (ValueError,ReferenceError,KeyError):return 0


def _rotation_set(self,value):
    root,grid,states,cell,state=selected(bpy.context)
    stop_damage_preview(bpy.context,root)
    blob=json.loads(root[MESHGRID_BLOB_KEY])
    cells=blob.setdefault('cells',[])
    record=next((r for r in cells if int(r['index'])==cell),None)
    if record is None:record={'index':cell};cells.append(record)
    record['rotation']=int(value)
    root[MESHGRID_BLOB_KEY]=json.dumps(blob)
    from sr_impex.blender.building_placement import ensure
    ensure(root)


class BuildingSelection(bpy.types.PropertyGroup):
    cell:EnumProperty(name='Cell',items=_cell_items,get=_cell_get,set=_cell_set,
        description='Choose the part of this building to edit')
    state:EnumProperty(name='State',items=_state_items,get=_state_get,set=_state_set,
        description='Choose an existing intact, damaged or destroyed state')
    all_cells:BoolProperty(name='All Cells',default=False,
        description='Show this state in every cell of the selected building that defines it')
    cell_rotation:IntProperty(name='Cell Rotation',min=0,max=65535,soft_max=360,
        get=_rotation_get,set=_rotation_set,
        description='Rotate this modular cell in degrees; all its states and deformation follow. Shared-origin buildings ignore cell rotation')


class BMG_OT_EditSelectedState(bpy.types.Operator):
    bl_idname='bmg.edit_selected_state';bl_label='Show State';bl_options={'UNDO','INTERNAL'}
    bl_description='Display the chosen state; Select Meshes also selects its editable render meshes'
    select_meshes:BoolProperty(default=False,options={'HIDDEN'})

    def execute(self,context):
        try:
            root,grid,states,cell,state=selected(context)
            stop_damage_preview(context,root)
            all_cells=context.window_manager.bmg_authoring.all_cells and not self.select_meshes
            ids={i for i in inventory(context)[4] if str(state) in {r[0] for r in inventory(context)[4][i]}} if all_cells else {cell}
            for module in root.children_recursive:
                if module.get(CELL_ID) in ids and child(module,'States_Collection'):
                    switch_meshset_state(module,f'S{state}')
            if self.select_meshes:
                state_col=states.get((cell,state))
                meshes=child(state_col,'Meshes_Collection') if state_col else None
                if not meshes:raise ValueError('This state has no editable meshes')
                for obj in list(context.selected_objects):obj.select_set(False)
                objects=[o for o in meshes.all_objects if o.type=='MESH']
                for obj in objects:obj.select_set(True)
                if objects:context.view_layer.objects.active=objects[0]
        except (ValueError,KeyError) as exc:
            self.report({'ERROR'},str(exc));return {'CANCELLED'}
        return {'FINISHED'}


class BMG_OT_DuplicateSelectedState(bpy.types.Operator):
    bl_idname='bmg.duplicate_selected_state';bl_label='Duplicate State';bl_options={'REGISTER','UNDO'}
    bl_description='Copy this state with independent mesh data, collision shapes and preserved resource metadata'
    target:EnumProperty(name='New state',items=[('1','Damage Stage 1',''),('2','Damaged',''),('3','Destroyed','')],default='2')

    def invoke(self,context,event):return context.window_manager.invoke_props_dialog(self)

    def execute(self,context):
        try:
            root,grid,states,cell,state=selected(context);target=int(self.target)
            stop_damage_preview(context,root)
            if (cell,target) in states:raise ValueError('That state already exists in this cell')
            original=states.get((cell,state))
            if original is None:raise ValueError('Choose a state with editable meshes')
            native=grid.mesh_modules[cell].state_based_mesh_set
            if native and any(s.state_id==target for s in native.mesh_states):
                raise ValueError('That state already has an external resource; import it before replacing it')
            parent=next(c for c in root.children_recursive if original.name in c.children)
            from sr_impex.utilities.helpers import copy
            result=copy(parent,original);result.name=f'S{target}_{STATE_NAMES.get(target,"State").replace(" ","_")}'
            result[STATE_ID]=target;result['state_type']=f'S{target}'
            root['_bmg_edit_state']=str(target)
            owner=next(c for c in root.children_recursive if c.get(CELL_ID)==cell and child(c,'States_Collection'))
            stop_damage_preview(context,root);switch_meshset_state(owner,f'S{target}')
        except (ValueError,KeyError,StopIteration) as exc:
            self.report({'ERROR'},str(exc));return {'CANCELLED'}
        return {'FINISHED'}


def draw(layout,context):
    layout.operator('bmg.new_building',text='Set Up Building',icon='ADD')
    try:root,grid,states,cell,state=selected(context)
    except (ValueError,KeyError) as exc:
        layout.label(text='Select a building mesh or collection.',icon='INFO');return
    layout.label(text=root.name.removeprefix('DRSModel_'),icon='OUTLINER_COLLECTION')
    settings=context.window_manager.bmg_authoring
    header,body=layout.panel('bmg_states',default_closed=False);header.label(text='States',icon='OUTLINER_OB_GROUP_INSTANCE')
    if body:
        body.use_property_split=True;body.use_property_decorate=False
        if len(inventory(context)[3])>1:body.prop(settings,'cell')
        if not grid.is_center_pivoted:body.prop(settings,'cell_rotation')
        body.prop(settings,'state')
        row=body.row(align=True);row.operator('bmg.edit_selected_state',text='Show',icon='HIDE_OFF')
        represented=(cell,state) in states
        sub=row.row(align=True);sub.enabled=represented
        sub.operator('bmg.edit_selected_state',text='Select Meshes',icon='RESTRICT_SELECT_OFF').select_meshes=True
        if len(inventory(context)[3])>1:body.prop(settings,'all_cells')
        row=body.row(align=True);row.operator('bmg.add_building_state',text='From Selection',icon='ADD')
        sub=row.row(align=True);sub.enabled=represented;sub.operator('bmg.duplicate_selected_state',text='Duplicate',icon='DUPLICATE')
        row=body.row(align=True)
        row.enabled=grid.mesh_modules[cell].state_based_mesh_set is not None
        op=row.operator('bmg.building_state_effects',text='State Effects',icon='PARTICLES');op.cell_index=cell;op.state_key=str(state)
        if represented:
            op=row.operator('bmg.remove_building_state',text='Remove',icon='TRASH');op.cell_index=cell;op.state_key=str(state)
        else:body.label(text='This state has no imported mesh.',icon='INFO')
        native=grid.mesh_modules[cell].state_based_mesh_set
        transition=next((s.fx_file for s in native.transitions if s.target_state==state),'') if native else ''
        if transition.lower().endswith('.xml'):
            body.operator('drs.edit_resource_xml',text='Edit Destruction',icon='TEXT').reference=transition
    header,body=layout.panel('bmg_grid',default_closed=True);header.label(text='Grid & Helpers',icon='SNAP_INCREMENT')
    if body:
        body.label(text=f'{grid.expanded_width} × {grid.expanded_height} cells')
        body.operator('bmg.building_settings',text='Edit Grid',icon='PREFERENCES')
        body.prop(root,'sr_model_size',text='Building Size')
        body.prop(context.window_manager,'bmg_show_meshgrid',text='Grid Overlay')
        body.prop(context.window_manager,'bmg_show_collision_shapes',text='Collision Shapes')
        body.prop(context.window_manager,'bmg_show_slocators',text='Locators')
    header,body=layout.panel('bmg_damage',default_closed=True);header.label(text='Damage Preview',icon='MOD_EXPLODE')
    if body:
        from sr_impex.blender.building_damage_preview import SESSIONS,key,TAG
        preview=SESSIONS.get(key(context.scene,root))
        body.operator('bmg.damage_preview',text='Update Preview' if preview else 'Build Preview',icon='FILE_REFRESH')
        if preview:
            body.prop(context.window_manager,'bmg_damage',text='Damage',slider=True)
            row=body.row(align=True);row.operator('bmg.replay_damage',text='Replay',icon='FILE_REFRESH')
            row.operator('bmg.clear_damage',text='Clear',icon='X')
        elif any(TAG+'_visibility' in c for c in root.children_recursive):body.operator('bmg.clear_damage')
    header,body=layout.panel('bmg_external_resources',default_closed=True);header.label(text='External Resources',icon='FILE_FOLDER')
    if body:
        from sr_impex.blender.external_resources import draw as draw_resources
        draw_resources(body,context)


CLASSES=(BuildingSelection,BMG_OT_EditSelectedState,BMG_OT_DuplicateSelectedState)


def register():
    for cls in CLASSES:bpy.utils.register_class(cls)
    bpy.types.WindowManager.bmg_authoring=PointerProperty(type=BuildingSelection)


def unregister():
    _CACHE.clear()
    del bpy.types.WindowManager.bmg_authoring
    for cls in reversed(CLASSES):bpy.utils.unregister_class(cls)
