"""Resolve the edited resource from a mesh, nested collection or preview scene."""


def suggest_drs_export_type(root):
    """Keep unit jobs and unloaded collisions when suggesting an export preset."""
    import json
    from .skeleton_metadata import RESOURCE_META
    animated=any(obj.type=='ARMATURE' and 'Control_Rig' not in obj.name and not obj.get('_sr_external_preview_rig') for obj in root.all_objects)
    profile=root.get('_sr_animation_profile') or {
        'unit':'UNIT','animated_object':'ANIMATED_OBJECT','object':'STATIC',
    }.get(root.get('_sr_model_type',''),'')
    # An unfinished rigged asset must fail its rig check, not silently become static.
    animated=animated or profile in ('UNIT','ANIMATED_OBJECT')
    unit=profile=='UNIT'
    if animated and not profile:
        try:
            meta=json.loads(root.get(RESOURCE_META,'{}'))
            animation=json.loads(root.get('AnimationSetJSON','{}'))
            unit=int(meta.get('resource_class',-1))==1 or any(
                int(row.get('vis_job',0))!=0 for row in animation.get('mode_keys',[]))
        except (TypeError,ValueError,AttributeError):pass
    if animated and unit:return 'AnimatedUnit'
    collision=bool(root.get('_sr_preserved_collision')) or any(
        col.name.startswith('CollisionShapes_Collection') and any(obj.type=='MESH' for obj in col.all_objects)
        for col in root.children)
    return ('AnimatedObject' if animated else 'StaticObject')+('Collision' if collision else 'NoCollision')


def find_model(context,kind=None):
    import bpy
    roots=[c for c in context.scene.collection.children_recursive if c.name.startswith('DRSModel_')]
    if kind:roots=[c for c in roots if ('BMG' if 'sr_impex_meshgrid_blob' in c else c.get('_sr_format','DRS'))==kind]
    # Viewport selection wins over the Outliner's stale active collection.
    obj=context.object
    if obj:
        selected=[c for c in roots if obj.name in c.all_objects]
        if len(selected)==1:return selected[0]
    active=context.view_layer.active_layer_collection.collection
    direct=[c for c in roots if active==c or active in c.children_recursive]
    if len(direct)==1:return direct[0]
    chosen=getattr(context.scene,'sr_resource_root',None)
    if chosen in roots:return chosen
    return roots[0] if len(roots)==1 else None
