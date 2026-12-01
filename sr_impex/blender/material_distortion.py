"""Live preview of Default's separate normal-offset distortion surface."""
import bpy

from .material_preview import Graph, socket


TAG = '_sr_distortion_preview'
PAINT_STATE = '_sr_paint_distortion_viewport'


def is_distortion_modifier(modifier):
    return modifier.type == 'NODES' and modifier.node_group and bool(modifier.node_group.get(TAG))


def distortion_geometry():
    name = 'SR Default Distortion Surface'
    tree = bpy.data.node_groups.get(name)
    if tree is not None:
        return tree
    tree = bpy.data.node_groups.new(name, 'GeometryNodeTree')
    tree[TAG] = True
    socket(tree, 'Geometry', 'NodeSocketGeometry')
    socket(tree, 'Source Material', 'NodeSocketMaterial')
    socket(tree, 'Distortion Material', 'NodeSocketMaterial')
    socket(tree, 'Normal Offset', value=0.)
    socket(tree, 'Geometry', 'NodeSocketGeometry', output=True)
    graph = Graph(tree)
    inputs = graph.node('NodeGroupInput', 'Inputs').outputs
    output = graph.node('NodeGroupOutput', 'Output')
    faces = graph.node('GeometryNodeMaterialSelection', 'Source material faces')
    graph.plug(inputs['Source Material'], faces.inputs['Material'])
    separate = graph.node('GeometryNodeSeparateGeometry', 'Distortion pass faces')
    separate.domain = 'FACE'
    graph.plug(inputs['Geometry'], separate.inputs['Geometry'])
    graph.plug(faces.outputs['Selection'], separate.inputs['Selection'])
    normal = graph.node('GeometryNodeInputNormal', 'Distortion pass normals')
    offset = graph.node('ShaderNodeVectorMath', 'Normal times mesh scale')
    offset.operation = 'SCALE'
    graph.plug(normal.outputs[0], offset.inputs[0])
    graph.plug(graph.math('MAXIMUM', inputs['Normal Offset'], 0.0001), offset.inputs['Scale'])
    position = graph.node('GeometryNodeSetPosition', 'Offset the distortion surface')
    graph.plug(separate.outputs['Selection'], position.inputs['Geometry'])
    graph.plug(offset.outputs[0], position.inputs['Offset'])
    assign = graph.node('GeometryNodeSetMaterial', 'Distortion preview material')
    graph.plug(position.outputs[0], assign.inputs['Geometry'])
    graph.plug(inputs['Distortion Material'], assign.inputs['Material'])
    join = graph.node('GeometryNodeJoinGeometry', 'Visible mesh and distortion pass')
    graph.plug(inputs['Geometry'], join.inputs['Geometry'])
    graph.plug(assign.outputs[0], join.inputs['Geometry'])
    graph.plug(join.outputs[0], output.inputs['Geometry'])
    return tree


def distortion_material(source):
    material = bpy.data.materials.new(source.name + ' Distortion Preview')
    material[TAG] = source.name
    material.use_nodes = True
    material.use_raytrace_refraction = True
    material.surface_render_method = 'DITHERED'
    material.use_backface_culling = True
    tree = material.node_tree
    tree.nodes.clear()
    graph = Graph(tree)
    height = graph.node('ShaderNodeTexImage', 'Distortion alpha height')
    bump = graph.node('ShaderNodeBump', 'Alpha height gradient')
    bump.inputs['Distance'].default_value = 0.04
    graph.plug(height.outputs['Alpha'], bump.inputs['Height'])
    refraction = graph.node('ShaderNodeBsdfRefraction', 'Distorted scene approximation')
    refraction.inputs['IOR'].default_value = 1.03
    graph.plug(bump.outputs['Normal'], refraction.inputs['Normal'])
    # Constant height has no distortion. Also keep the helper transparent to shadow rays.
    geometry = graph.node('ShaderNodeNewGeometry', 'Undistorted surface normal')
    dot = graph.node('ShaderNodeVectorMath', 'Gradient strength')
    dot.operation = 'DOT_PRODUCT'
    graph.plug(geometry.outputs['Normal'], dot.inputs[0])
    graph.plug(bump.outputs['Normal'], dot.inputs[1])
    gradient = graph.math('LESS_THAN', dot.outputs['Value'], 0.999999)
    light_path = graph.node('ShaderNodeLightPath', 'Camera distortion only')
    coverage = graph.math('MULTIPLY', gradient, height.outputs['Alpha'])
    coverage = graph.math('MULTIPLY', coverage, light_path.outputs['Is Camera Ray'])
    transparent = graph.node('ShaderNodeBsdfTransparent', 'Clear distortion surface')
    mix = graph.node('ShaderNodeMixShader', 'Distortion alpha coverage')
    graph.plug(coverage, mix.inputs[0])
    graph.plug(transparent.outputs[0], mix.inputs[1])
    graph.plug(refraction.outputs[0], mix.inputs[2])
    output = graph.node('ShaderNodeOutputMaterial', 'Distortion output')
    graph.plug(mix.outputs[0], output.inputs['Surface'])
    output.inputs['Thickness'].default_value = 0.
    source[TAG] = material
    return material


def sync_distortion(source, image, scale):
    """Update the live effect through the existing material edit callbacks."""
    helper = source.get(TAG)
    if helper is None and image is None:
        return
    if image is not None and (helper is None or helper.get(TAG) != source.name):
        helper = distortion_material(source)
    if image is not None:
        helper.node_tree.nodes['Distortion alpha height'].image = image
    tree = distortion_geometry()
    keys = {item.name: item.identifier for item in tree.interface.items_tree
            if item.item_type == 'SOCKET' and item.in_out == 'INPUT'}
    for obj in bpy.data.objects:
        if obj.type != 'MESH':
            continue
        modifier = next((m for m in obj.modifiers if is_distortion_modifier(m)
                         and m.get(keys['Source Material']) == source), None)
        uses_source = any(slot.material == source for slot in obj.material_slots)
        if image is None or not uses_source:
            if modifier is not None:
                obj.modifiers.remove(modifier)
            continue
        if obj.get('_drs_material_importing') or obj.get('_sr_fx_preview'):
            continue
        if modifier is None:
            modifier = obj.modifiers.new('SR Distortion Preview', 'NODES')
            modifier.node_group = tree
            modifier.show_in_editmode = False
            modifier[keys['Source Material']] = source
        if modifier.get(keys['Distortion Material']) != helper:
            modifier[keys['Distortion Material']] = helper
        if modifier.get(keys['Normal Offset']) != scale:
            modifier[keys['Normal Offset']] = scale
            obj.update_tag(refresh={'OBJECT'})
        if obj.mode == 'TEXTURE_PAINT':
            guard_distortion_paint(obj, painting=True)
    if image is None:
        del source[TAG]
        if helper.users == 0:
            bpy.data.materials.remove(helper)


def guard_distortion_paint(obj, painting):
    if not painting and PAINT_STATE not in obj:
        return
    saved = dict(obj.get(PAINT_STATE, {}))
    changed = False
    for modifier in obj.modifiers:
        if not is_distortion_modifier(modifier):
            continue
        if painting and modifier.name not in saved:
            saved[modifier.name] = modifier.show_viewport
            modifier.show_viewport = False
            changed = True
        elif not painting and modifier.name in saved:
            modifier.show_viewport = saved[modifier.name]
    if changed:
        obj[PAINT_STATE] = saved
    elif not painting:
        del obj[PAINT_STATE]
