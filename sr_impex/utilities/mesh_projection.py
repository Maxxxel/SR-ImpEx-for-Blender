"""Carry mesh-file projection anchors through verified geometry transformations."""
from collections import defaultdict
from copy import deepcopy
import numpy as np


def _samples(meshfile):
    samples=defaultdict(set)
    for mesh in meshfile.meshes:
        if not mesh.mesh_data:continue
        for vertex in mesh.mesh_data[0].vertices:
            if len(vertex.texture)<2:continue
            uv=tuple(round(float(v),6) for v in vertex.texture[:2])
            samples[uv].add(tuple(float(v) for v in vertex.position[:3]))
    return samples


def transformed_points(source, generated):
    """Infer only mappings verified by corresponding UV/position samples.

    Static terrain decals consume the three anchors' X/Z minima. An X/Z fit
    handles planar files whose legacy anchor Y lies outside the mesh plane.
    Ambiguous or non-affine geometry is left for the caller to handle explicitly.
    """
    before=_samples(source);after=_samples(generated)
    if before and before==after:return deepcopy(source.some_points)
    keys=[key for key,points in before.items() if len(points)==1 and len(after.get(key,()))==1]
    if len(keys)<3:return None
    original=np.asarray([next(iter(before[key])) for key in keys],dtype=np.float64)
    current=np.asarray([next(iter(after[key])) for key in keys],dtype=np.float64)
    if not np.all(np.isfinite(original)) or not np.all(np.isfinite(current)):return None
    extent=max(float(np.ptp(current,axis=0).max()),1.)
    tolerance=2e-5*extent
    anchors=np.asarray([[p.x,p.y,p.z,1.] for p in source.some_points],dtype=np.float64)
    design=np.column_stack((original,np.ones(len(original))))
    matrix,_,rank,_=np.linalg.lstsq(design,current,rcond=None)
    if rank>=3 and np.max(np.abs(design@matrix-current))<=tolerance:
        # A rank-three plane determines only anchors in that plane.
        projected=anchors@np.linalg.pinv(design)@design
        if rank==4 or np.max(np.abs(projected-anchors))<=tolerance:
            values=anchors@matrix
        else:values=None
    else:values=None
    if values is None:
        design=np.column_stack((original[:,0],original[:,2],np.ones(len(original))))
        matrix,_,rank,_=np.linalg.lstsq(design,current[:,[0,2]],rcond=None)
        if rank!=3 or np.max(np.abs(design@matrix-current[:,[0,2]]))>tolerance:return None
        values=anchors[:,:3].copy()
        values[:,[0,2]]=np.column_stack((anchors[:,0],anchors[:,2],np.ones(len(anchors))))@matrix
    # Validate all shared UV buckets too, including repeated UV coordinates.
    for key in before.keys() & after.keys():
        old=np.asarray(sorted(before[key]),dtype=np.float64)
        new=np.asarray(sorted(after[key]),dtype=np.float64)
        if len(old)!=len(new):return None
        if design.shape[1]==4:
            mapped=np.column_stack((old,np.ones(len(old))))@matrix
        else:
            mapped=np.column_stack((old[:,0],old[:,2],np.ones(len(old))))@matrix
            new=new[:,[0,2]]
        for point in mapped:
            if np.min(np.max(np.abs(new-point),axis=1))>tolerance:return None
    result=deepcopy(source.some_points)
    for point,position in zip(result,values):
        point.x,point.y,point.z=map(float,position)
        if hasattr(point,'xyz'):point.xyz=type(point.xyz)((point.x,point.y,point.z))
    return result
