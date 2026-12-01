"""One reversible size control; authoring geometry and action keys stay intact."""
import bpy
from bpy.props import FloatProperty
from sr_impex.utilities.model_size import SCALE_KEY,HELPER,checked
from sr_impex.blender.transform_utils import find_game_orientation


def helper(root):
    return next((o for o in root.all_objects if o.get(HELPER)),None)


def factor(root):
    return checked(root.get(SCALE_KEY,1.)) if root else 1.


def ensure(root):
    go=find_game_orientation(root)
    if go is None:raise ValueError('Set Up Model before changing its size')
    control=helper(root)
    children=[obj for obj in go.children if obj!=control]
    if control is None:
        control=bpy.data.objects.new('ModelSize',None);root.objects.link(control)
        control[HELPER]=True;control.parent=go;control.empty_display_size=.001
        control.hide_select=True;control.hide_render=True
        control.hide_set(True)
    # Include unparented roots, also when added after the first resize. Convert
    # their neutral world coordinates to the model's game basis before scaling.
    for obj in list(root.all_objects):
        if obj not in (go,control) and obj.parent is None:
            local=go.matrix_world.inverted_safe()@obj.matrix_world
            obj.parent=control;obj.matrix_parent_inverse.identity();obj.matrix_basis=local
    # Also include shapes/meshes added after the first resize.
    for obj in children:obj.parent=control
    control[SCALE_KEY]=factor(root)
    control.scale=(factor(root),)*3
    return control


def update(root,context):
    if not root.name.startswith('DRSModel_'):return
    if 'sr_impex_meshgrid_blob' in root:
        from sr_impex.blender.editors.bmg_state_editor import stop_damage_preview
        stop_damage_preview(context or bpy.context,root)
    root[SCALE_KEY]=checked(root.sr_model_size)
    ensure(root)
    if context:context.view_layer.update()


def register():
    bpy.types.Collection.sr_model_size=FloatProperty(name='Model Size',default=1.,min=.001,max=1000.,
        soft_min=.1,soft_max=5.,update=update,
        description='Resize the whole model or building and all its animations together: 1 is original, 0.5 is half, 2 is double. Building cells, collisions and attachment positions follow; external effect files keep their own size')


def unregister():
    del bpy.types.Collection.sr_model_size
