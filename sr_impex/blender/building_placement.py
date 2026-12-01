"""BMG resource frames and shared pose instances; no playback Python handler.

CDrwDestructibleGrid::InitializeGrid places a cell outside its shared skeleton
controller. Blender needs a deformation rig in that same cell space: moving a
mesh alone around one world-space armature applies rotations in the wrong order.
"""
import math
import bpy
from mathutils import Matrix,Vector

GRID='_sr_bmg_grid_frame'
CELL='_sr_bmg_cell_frame'
FRAME='_sr_bmg_resource_frame'
PROXY='_sr_bmg_pose_instance'
MASTER='_sr_bmg_pose_master'
_BUSY=set()


def master(root):
    rigs=[o for o in root.all_objects if o.type=='ARMATURE' and not o.get(PROXY)
          and 'Control_Rig' not in o.name]
    return next((o for o in rigs if o.get(MASTER)),rigs[0] if rigs else None)


def cell_matrix(grid,index):
    place=grid.cell_placement(index)
    # Native RotateZX stores basis vectors as rows. Blender's column matrix
    # therefore uses the inverse yaw, just like the whole-grid display rotation.
    return Matrix.Translation(Vector(place['translation']))@Matrix.Rotation(
        -math.radians(place['rotation_degrees']),4,'Y')


def _empty(collection,name,tag,parent):
    obj=bpy.data.objects.new(name,None);collection.objects.link(obj)
    obj[tag]=True;obj.parent=parent;obj.empty_display_size=.001
    obj.hide_select=True;obj.hide_render=True;obj.hide_set(True)
    return obj


def _link_pose(pose,rig,cell):
    from sr_impex.utilities.skeleton_metadata import SOURCE_KEY
    targets={str(b.get(SOURCE_KEY,b.name)):b.name for b in rig.data.bones}
    pose.parent=cell;pose.matrix_parent_inverse.identity();pose.matrix_basis=Matrix.Identity(4)
    for bone in pose.pose.bones:
        name=targets.get(str(bone.bone.get(SOURCE_KEY,bone.name)))
        if name is None:raise ValueError(f'Building state joint {bone.name} is missing from the shared armature')
        constraint=next((c for c in bone.constraints if c.type=='COPY_TRANSFORMS' and c.name=='Building Pose'),None)
        if constraint is None:constraint=bone.constraints.new('COPY_TRANSFORMS');constraint.name='Building Pose'
        if constraint.target!=rig:constraint.target=rig
        if constraint.subtarget!=name:constraint.subtarget=name
        if constraint.owner_space!='POSE':constraint.owner_space='POSE'
        if constraint.target_space!='POSE':constraint.target_space='POSE'


def _restore_state_binding(state,rig):
    """Upgrade old .blend imports from retained bytes, once per state."""
    if state.get('_sr_bmg_binding_checked'):return
    from sr_impex.utilities.building_export import original_bytes,child
    from sr_impex.utilities.resource_container import container_nodes,payload_bytes
    from sr_impex.definitions.skeleton_definitions import CSkSkeleton
    from sr_impex.utilities.drs_utility import setup_armature
    from io import BytesIO
    from types import SimpleNamespace
    raw=original_bytes(state)
    if raw:
        entry=next((e for e in container_nodes(raw)[-1].values() if e[0]=='CSkSkeleton'),None)
        if entry:
            skeleton=CSkSkeleton().read(BytesIO(raw[entry[1]:entry[1]+entry[2]]))
            source=payload_bytes(skeleton).hex()
            baseline=rig.data.get('_sr_bmg_control_skeleton')
            # Old scenes do not identify which state supplied their control
            # rig. Never assume collection iteration returns that state first.
            # Without proof of equality, restore this state's own binding.
            if source!=baseline:
                binding,_=setup_armature(state,SimpleNamespace(csk_skeleton=skeleton),locator_prefix='State Bind ')
                binding[PROXY]=True;binding['_sr_bmg_binding_rig']=True
                binding.hide_select=True;binding.hide_render=True;binding.hide_set(True)
                meshes=child(state,'Meshes_Collection')
                for obj in meshes.all_objects if meshes else []:
                    for modifier in obj.modifiers:
                        if modifier.type=='ARMATURE':
                            # Older imports assigned groups using the control
                            # rig's source joint indices, even when this state's
                            # original skeleton used different names/order.
                            from sr_impex.utilities.skeleton_metadata import SOURCE_INDEX
                            previous=modifier.object
                            names={b.get(SOURCE_INDEX,i):b.name for i,b in enumerate(binding.data.bones)}
                            renames=[]
                            if previous:
                                indices={b.name:b.get(SOURCE_INDEX,i) for i,b in enumerate(previous.data.bones)}
                                for group in obj.vertex_groups:
                                    name=names.get(indices.get(group.name))
                                    if name and name!=group.name:renames.append((group,name))
                            for group,_ in renames:group.name=f'_sr_binding_{group.index}'
                            for group,name in renames:group.name=name
                            modifier.object=binding
    state['_sr_bmg_binding_checked']=True


def resource_matrix(obj):
    frame=obj.get(FRAME)
    if isinstance(frame,bpy.types.Object):
        # Uniform model size is baked into each DRS as well as the grid spacing.
        from sr_impex.utilities.model_size import object_factor
        scale=object_factor(frame)
        # Hidden state collections do not receive fresh evaluated world
        # matrices. Their authoring hierarchy is still authoritative on export.
        local=obj.matrix_basis.copy();parent=obj.parent
        inverse=obj.matrix_parent_inverse.copy()
        while parent and parent!=frame:
            local=parent.matrix_basis@inverse@local
            inverse=parent.matrix_parent_inverse.copy();parent=parent.parent
        if parent==frame:local=inverse@local
        else:local=frame.matrix_world.inverted_safe()@obj.matrix_world
        return Matrix.Diagonal((scale,scale,scale,1.))@local
    return None


def ensure(root,grid=None,importing=False):
    pointer=root.as_pointer()
    if pointer in _BUSY:return
    _BUSY.add(pointer)
    try:return _ensure(root,grid,importing)
    finally:_BUSY.discard(pointer)


def _ensure(root,grid=None,importing=False):
    from sr_impex.utilities.building_export import create_grid,child,CELL_ID,game_matrix
    from sr_impex.blender.transform_utils import find_game_orientation
    from sr_impex.blender.model_size import helper
    grid=grid or create_grid(root)
    go=find_game_orientation(root)
    if go is None:return
    parent=helper(root) or go
    frame=next((o for o in root.objects if o.get(GRID)),None)
    if frame is None:frame=_empty(root,'Building Placement',GRID,parent)
    frame.parent=parent
    frame.matrix_basis=Matrix.Rotation(-math.radians(grid.grid_rotation),4,'Y')
    rig=master(root)
    if rig:
        rig[MASTER]=True
        if rig.parent!=frame:
            # Imported bone transforms are resource-local; grid yaw is separate.
            rig.parent=frame;rig.matrix_parent_inverse.identity()
            rig.matrix_basis=Matrix.Identity(4)
            if '_bmg_display_yaw' in rig:del rig['_bmg_display_yaw']
    bpy.context.view_layer.update()
    for group in root.children_recursive:
        if CELL_ID not in group or not child(group,'States_Collection'):continue
        index=int(group[CELL_ID])
        cell=next((o for o in group.objects if o.get(CELL)),None)
        if cell is None:cell=_empty(group,f'Cell Placement {index}',CELL,frame)
        cell.parent=frame;cell.matrix_basis=cell_matrix(grid,index)
        cell_world=frame.matrix_world@cell.matrix_basis
        cell['bmg_cell_index']=index
        pose=next((o for o in group.objects if o.get(PROXY)),None)
        if rig and pose is None:
            pose=rig.copy();pose.name=f'Cell Pose {index}'
            # Rest skeleton edits are shared. Evaluated poses are independent
            # of object placement and follow the single artist-controlled rig.
            pose.data=rig.data;pose.animation_data_clear();group.objects.link(pose)
            pose[PROXY]=True
            if MASTER in pose:del pose[MASTER]
            pose.hide_select=True;pose.hide_render=True;pose.hide_set(True)
            for constraint in list(pose.constraints):pose.constraints.remove(constraint)
            for bone in pose.pose.bones:
                for constraint in list(bone.constraints):bone.constraints.remove(constraint)
        if pose:
            _link_pose(pose,rig,cell)
        for state in child(group,'States_Collection').children:
            if state.name.startswith('Debris_Collection'):continue
            if rig:_restore_state_binding(state,rig)
            for obj in state.all_objects:
                if obj.type!='MESH':continue
                if obj.get(FRAME)!=cell or obj.parent!=cell:
                    local=game_matrix(obj) if importing else None
                    world=obj.matrix_world.copy()
                    obj.parent=cell;obj.matrix_parent_inverse.identity()
                    if local is not None:obj.matrix_basis=local
                    else:obj.matrix_basis=cell_world.inverted_safe()@world
                    obj[FRAME]=cell
                    for key in ('_bmg_display_yaw','_bmg_import_basis','_bmg_import_transform'):
                        if key in obj:del obj[key]
                if pose:
                    for modifier in obj.modifiers:
                        if modifier.type=='ARMATURE':
                            binding=modifier.object
                            if binding and binding.get('_sr_bmg_binding_rig'):
                                _link_pose(binding,rig,cell)
                            else:modifier.object=pose
    # Decals, root collisions and construction belong to the grid, not a cell.
    for col in root.children:
        if not col.name.startswith(('GroundDecal_Collection','CollisionShapes_Collection','SLocators_Collection')):continue
        for obj in col.all_objects:
            if obj.type!='MESH' or obj.get(FRAME)==frame:continue
            local=game_matrix(obj) if importing else None;world=obj.matrix_world.copy()
            obj.parent=frame;obj.matrix_parent_inverse.identity()
            if local is not None:obj.matrix_basis=local
            else:obj.matrix_basis=frame.matrix_world.inverted_safe()@world
            obj[FRAME]=frame
    bpy.context.view_layer.update()
    return frame
