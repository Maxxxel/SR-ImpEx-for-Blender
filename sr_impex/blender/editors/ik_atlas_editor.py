"""Artist controls for the engine IK atlas; keep procedural metadata intact."""
import json
from struct import pack
import bpy
from bpy.props import IntProperty,BoolProperty
from sr_impex.definitions.resource_definitions import IKAtlas, Constraint
from sr_impex.utilities.skeleton_metadata import SOURCE_INDEX

SOURCE = '_sr_ik_source'
REMOVED = '_sr_ik_removed'
LIMIT_NAME = 'IK_Atlas_LimitRotation'
PURPOSES = (('look_at', 'Look At', 1), ('curve_walking', 'Curve Walking', 2),
            ('inverted', 'Inverted', 4))


def has_authoring_data(armature):
    return armature is not None and (armature.data.get('_sr_ik_imported',False) or any(SOURCE in pb or REMOVED in pb or any(
        c.type=='LIMIT_ROTATION' and '_LimitRotation' in c.name for c in pb.constraints)
        for pb in armature.pose.bones))


def _active_bone(context):
    rig = context.object
    return (context.active_pose_bone if rig and rig.type=='ARMATURE' and
            'Control_Rig' not in rig.name else None)


def _property(bone, name, value, description='', **bounds):
    bone[name] = value
    bone.id_properties_ui(name).update(description=description, **bounds)


def capture(bone, atlas):
    """Keep the original record even when constraint preview import is disabled."""
    constraints = atlas.constraints or [Constraint() for _ in range(3)]
    record = dict(version=atlas.version, axis=atlas.axis, chain_order=atlas.chain_order,
                  purpose_flags=atlas.purpose_flags if atlas.version >= 2 else 3,
                  constraints=[dict(revision=c.revision, left_angle=c.left_angle,
                      right_angle=c.right_angle, left_damp_start=c.left_damp_start,
                      right_damp_start=c.right_damp_start, damp_ratio=c.damp_ratio)
                      for c in constraints])
    bone[SOURCE] = json.dumps(record)
    bone[REMOVED] = False
    for key, label, bit in PURPOSES:
        _property(bone, '_sr_ik_'+key, bool(record['purpose_flags'] & bit),
                  ('Preserved engine Inverted purpose flag; keep the imported setting unless rebuilding the IK setup'
                   if key=='inverted' else 'Include this joint in the engine '+label+' IK configuration; targets are supplied in-game'))
    _property(bone, '_sr_ik_axis', atlas.axis, 'Constrained axes: X=1, Y=2, Z=4; axes can be combined', min=0, max=2147483647, soft_max=7)
    _property(bone, '_sr_ik_chain', atlas.chain_order,
              'Order within the engine IK chain; preserve an imported order. Bone parenting alone does not determine it', soft_min=0, soft_max=10)
    for i, c in enumerate(constraints):
        for field in ('left_damp_start', 'right_damp_start', 'damp_ratio'):
            bounds = dict(min=0., max=1.) if field == 'damp_ratio' else dict(subtype='ANGLE')
            _property(bone, f'_sr_ik_{i}_{field}', float(getattr(c, field)),
                      ('Fraction of the angle beyond damping start retained by game IK: 0 stops at that start, 1 keeps the angle; hard limits still apply'
                       if field=='damp_ratio' else 'Angle where game IK starts damping on this side; does not change baked SKA keys'), **bounds)


def ensure_limits(bone):
    limit = next((c for c in bone.constraints if c.type=='LIMIT_ROTATION' and LIMIT_NAME in c.name), None)
    if limit:
        return limit
    record = json.loads(bone[SOURCE]) if SOURCE in bone else {}
    limits = record.get('constraints') or [vars(Constraint()) for _ in range(3)]
    limit = bone.constraints.new('LIMIT_ROTATION')
    limit.name = LIMIT_NAME
    limit.owner_space = 'LOCAL'
    # The engine constrains procedural IK, not every keyframed pose. An always-on
    # Blender rotation limiter would silently deform the imported animation.
    limit.mute = True
    for axis, c in zip('xyz', limits):
        setattr(limit, 'use_limit_'+axis, True)
        setattr(limit, 'min_'+axis, c['left_angle'])
        setattr(limit, 'max_'+axis, c['right_angle'])
    return limit


def import_atlas(armature, animation_set, bone_list, create_limits=False):
    armature.data['_sr_ik_imported']=True
    by_index = {int(pb.bone[SOURCE_INDEX]): pb for pb in armature.pose.bones if SOURCE_INDEX in pb.bone}
    for atlas in animation_set.ik_atlases:
        bone = by_index.get(atlas.identifier)
        if bone is None:
            source = next((b for b in bone_list if b.identifier == atlas.identifier), None)
            bone = armature.pose.bones.get(source.name) if source else None
        if bone is not None:
            capture(bone, atlas)
            if create_limits:
                ensure_limits(bone)


def collect(armature, bone_map, default_purpose_flags=3):
    if armature is None or armature.type != 'ARMATURE':
        return []
    result = []
    for bone in armature.pose.bones:
        if bone.get(REMOVED):
            continue
        limit = next((c for c in bone.constraints if c.type=='LIMIT_ROTATION' and '_LimitRotation' in c.name), None)
        if SOURCE not in bone and limit is None:
            continue
        info = bone_map.get(bone.name)
        if not info or info.get('id') is None:
            continue
        record = json.loads(bone[SOURCE]) if SOURCE in bone else {}
        flags = int(record.get('purpose_flags', default_purpose_flags))
        for key, _, bit in PURPOSES:
            if '_sr_ik_'+key in bone:
                flags = (flags | bit) if bone['_sr_ik_'+key] else (flags & ~bit)
        constraints = []
        for i, axis in enumerate('xyz'):
            source = record.get('constraints') or []
            c = Constraint(**source[i]) if i < len(source) else Constraint()
            if limit is not None:
                enabled = getattr(limit, 'use_limit_'+axis)
                left = float(getattr(limit, 'min_'+axis)) if enabled else Constraint().left_angle
                right = float(getattr(limit, 'max_'+axis)) if enabled else Constraint().right_angle
                if pack('<2f', left, right) != pack('<2f', c.left_angle, c.right_angle):
                    c.revision = 1
                c.left_angle, c.right_angle = left, right
            for field in ('left_damp_start', 'right_damp_start', 'damp_ratio'):
                value = float(bone.get(f'_sr_ik_{i}_{field}', getattr(c, field)))
                if pack('<f', value) != pack('<f', getattr(c, field)):
                    c.revision = 1
                setattr(c, field, value)
            constraints.append(c)
        source_version = int(record.get('version', 2))
        # Upgrade only if flags need a serialized word absent from the source.
        version = max(source_version, 2 if flags != 3 else source_version)
        if not record:
            version = 2
        elif version < 1:
            changed = (int(bone.get('_sr_ik_axis', 2)) != 2 or
                       int(bone.get('_sr_ik_chain', 0)) != 0 or
                       any(pack('<5f', c.left_angle, c.right_angle, c.left_damp_start,
                                c.right_damp_start, c.damp_ratio) !=
                           pack('<5f', -6.283185, 6.283185, -6.283185, 6.283185, 0.)
                           for c in constraints))
            if changed:version = 1
        result.append(IKAtlas(identifier=int(info['id']), version=version,
            axis=int(bone.get('_sr_ik_axis', record.get('axis', 2))),
            chain_order=int(bone.get('_sr_ik_chain', record.get('chain_order', 0))),
            purpose_flags=flags, constraints=constraints))
    return result


class DRS_OT_IKAtlasAdd(bpy.types.Operator):
    bl_idname = 'drs.ik_atlas_add'
    bl_label = 'Add IK Limits'
    bl_description = 'Configure procedural engine IK for the selected pose bone'
    bl_options = {'UNDO', 'INTERNAL'}

    def execute(self, context):
        bone = _active_bone(context)
        if bone is None:
            self.report({'WARNING'}, 'Select a bone on the deform armature in Pose Mode')
            return {'CANCELLED'}
        if SOURCE not in bone:
            capture(bone, IKAtlas(purpose_flags=3, constraints=[Constraint() for _ in range(3)]))
        ensure_limits(bone)
        return {'FINISHED'}


class DRS_OT_IKAtlasRemove(bpy.types.Operator):
    bl_idname = 'drs.ik_atlas_remove'
    bl_label = 'Remove IK Limits'
    bl_description = 'Remove this joint from the exported engine IK atlas'
    bl_options = {'UNDO', 'INTERNAL'}

    def execute(self, context):
        bone = _active_bone(context)
        if bone is None:
            return {'CANCELLED'}
        bone[REMOVED] = True
        if SOURCE in bone:
            del bone[SOURCE]
        for constraint in list(bone.constraints):
            if constraint.type=='LIMIT_ROTATION' and LIMIT_NAME in constraint.name:
                bone.constraints.remove(constraint)
        return {'FINISHED'}


class DRS_OT_IKAtlasAxis(bpy.types.Operator):
    bl_idname = 'drs.ik_atlas_axis'
    bl_label = 'Set IK Axis'
    bl_description = 'Enable or disable this axis in the engine IK limits; multiple axes can be enabled'
    bl_options = {'UNDO', 'INTERNAL'}
    axis: IntProperty(default=2, min=0, max=7)
    toggle: BoolProperty(default=False, options={'HIDDEN'})

    def execute(self, context):
        bone = _active_bone(context)
        if bone is None:
            return {'CANCELLED'}
        mask=int(bone.get('_sr_ik_axis',2))
        bone['_sr_ik_axis'] = mask ^ self.axis if self.toggle else self.axis
        return {'FINISHED'}


def draw(layout, context, settings=None):
    bone = _active_bone(context)
    if bone is None:
        layout.label(text='Select a deform bone in Pose Mode.', icon='BONE_DATA')
        return
    layout.label(text=bone.name, icon='BONE_DATA')
    if SOURCE not in bone or bone.get(REMOVED):
        layout.operator(DRS_OT_IKAtlasAdd.bl_idname, icon='ADD')
        return
    row=layout.row(align=True)
    for key, label, _ in PURPOSES[:2]:
        row.prop(bone, f'["_sr_ik_{key}"]', text=label, toggle=True)
    row = layout.row(align=True)
    row.label(text='Limit Axes')
    for i, axis in enumerate('XYZ'):
        op=row.operator(DRS_OT_IKAtlasAxis.bl_idname, text=axis,
                     depress=bool(int(bone.get('_sr_ik_axis', 2))&(1<<i)))
        op.axis=1<<i;op.toggle=True
    if not int(bone.get('_sr_ik_axis',2))&7:
        layout.label(text='Enable an axis to edit its angle limits.',icon='INFO')
    limit = next((c for c in bone.constraints if c.type=='LIMIT_ROTATION' and LIMIT_NAME in c.name), None)
    if limit is None:
        layout.operator(DRS_OT_IKAtlasAdd.bl_idname, text='Edit Angle Limits')
    else:
        for i, axis in enumerate('xyz'):
            if not int(bone.get('_sr_ik_axis',2))&(1<<i):continue
            box = layout.box()
            box.label(text=axis.upper()+' Limits')
            row = box.row(align=True)
            row.prop(limit, 'min_'+axis, text='Min')
            row.prop(limit, 'max_'+axis, text='Max')
    if settings is not None:
        layout.prop(settings,'show_ik_advanced',text='Advanced IK Settings',
                    icon='TRIA_DOWN' if settings.show_ik_advanced else 'TRIA_RIGHT',emboss=False)
    if settings is None or settings.show_ik_advanced or context.scene.sr_ska_debug_view:
        box=layout.box();box.use_property_split=True;box.use_property_decorate=False
        box.prop(bone, '["_sr_ik_chain"]', text='Chain Order')
        box.prop(bone, '["_sr_ik_inverted"]', text='Inverted')
        for i,axis in enumerate('XYZ'):
            if not int(bone.get('_sr_ik_axis',2))&(1<<i):continue
            box.label(text=axis+' Damping')
            row=box.row(align=True)
            row.prop(bone,f'["_sr_ik_{i}_left_damp_start"]',text='Start Min')
            row.prop(bone,f'["_sr_ik_{i}_right_damp_start"]',text='Start Max')
            box.prop(bone,f'["_sr_ik_{i}_damp_ratio"]',text='Motion Retained')
    layout.operator(DRS_OT_IKAtlasRemove.bl_idname, icon='REMOVE')


CLASSES = (DRS_OT_IKAtlasAdd, DRS_OT_IKAtlasRemove, DRS_OT_IKAtlasAxis)
