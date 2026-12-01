"""Uniform asset size: distances scale; times, directions, rotations and alpha do not."""
from io import BytesIO
import math
from .resource_container import container_nodes,replace_payloads,payload_bytes

SCALE_KEY='_sr_model_size'
HELPER='_sr_model_size_helper'


def checked(value):
    value=float(value)
    if not math.isfinite(value) or value<=0:raise ValueError('Model size must be positive and finite')
    return value


def object_factor(obj):
    while obj:
        if obj.get(HELPER):return checked(obj.get(SCALE_KEY,1.))
        obj=obj.parent
    return 1.


def vector(value,factor):
    value.x*=factor;value.y*=factor;value.z*=factor
    if hasattr(value,'xyz'):value.xyz=type(value.xyz)((value.x,value.y,value.z))


def scale_ska(ska,factor):
    factor=checked(factor)
    from .ska_artist import ALPHA_ID
    indices={i for h in ska.headers if h.type==0 and h.bone_id!=ALPHA_ID
             for i in range(h.tick,h.tick+h.interval)}
    for index in indices:
        key=ska.keyframes[index]
        for name in ('x','y','z','tan_x','tan_y','tan_z'):setattr(key,name,getattr(key,name)*factor)


def scale_payload(name,value,factor):
    if name=='CSkSkeleton':
        for joint in value.bone_matrices:vector(joint.bone_vertices[3].position,factor)
        matrix=list(value.super_parent.matrix)
        if len(matrix)==4:matrix=[v for row in matrix for v in row]
        for i in (12,13,14):matrix[i]*=factor
        value.super_parent.matrix=tuple(matrix)
    elif name in ('CDrwLocatorList','CGdLocatorList'):
        for locator in value.slocators:vector(locator.cmat_coordinate_system.position,factor)
    elif name=='AnimationSet':
        value.default_run_speed*=factor;value.default_walk_speed*=factor
        for group in value.animation_marker_sets:
            for marker in group.animation_markers:vector(marker.position,factor)
    elif name=='EffectSet':
        for group in value.skel_effekts:
            for key in group.keyframes:
                if key.keyframe_type in (1,2):key.offset=[v*factor for v in key.offset]
    elif name=='collisionShape':
        for box in value.boxes:
            vector(box.coord_system.position,factor)
            vector(box.geo_aabox.lower_left_corner,factor);vector(box.geo_aabox.upper_right_corner,factor)
        for shape in value.spheres:
            vector(shape.coord_system.position,factor);vector(shape.geo_sphere.center,factor)
            shape.geo_sphere.radius*=factor
        for shape in value.cylinders:
            vector(shape.coord_system.position,factor);vector(shape.geo_cylinder.center,factor)
            shape.geo_cylinder.radius*=factor;shape.geo_cylinder.height*=factor


def scale_export_metadata(raw,factor,collision_from_scene=False):
    """Mesh/bounds/OBB are already generated from the scaled viewport copy."""
    factor=checked(factor)
    if factor==1:return raw
    from sr_impex.definitions.skeleton_definitions import CSkSkeleton
    from sr_impex.definitions.animation_definitions import AnimationSet
    from sr_impex.definitions.locator_definitions import CDrwLocatorList
    from sr_impex.definitions.effect_definitions import EffectSet
    from sr_impex.definitions.collision_definitions import CollisionShape
    from struct import unpack_from
    factories={'CSkSkeleton':CSkSkeleton,'AnimationSet':AnimationSet,'CDrwLocatorList':CDrwLocatorList,
               'CGdLocatorList':CDrwLocatorList,'EffectSet':EffectSet,'collisionShape':CollisionShape}
    table,_,_,_,entries=container_nodes(raw);changes={}
    modern=any(entry[0]=='CDrwLocatorList' for entry in entries.values())
    for index,(name,start,size) in entries.items():
        if name not in factories or not size or (name=='CGdLocatorList' and modern):continue
        if name=='EffectSet' and unpack_from('<H',raw,start)[0] not in (10,11,12):continue
        if name=='collisionShape':
            parent=unpack_from('<i',raw,table+index*32+16)[0]
            if collision_from_scene or entries.get(parent,('',0,0))[0]!='CGeoPrimitiveContainer':continue
        stream=BytesIO(raw[start:start+size]);value=factories[name]().read(stream)
        if stream.tell()!=size:raise ValueError(f'Cannot resize partially parsed {name}')
        scale_payload(name,value,factor);changes[index]=payload_bytes(value)
    return replace_payloads(raw,changes)
