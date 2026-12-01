"""Forge light-ray stage geometry and GPU shading; no Python frame handler.

Native terrain emits triangular fans towards SunPosition. The original alpha
profile, SunColor and cloud green-channel mask are retained here. The close-up
stage recenters the sun/terrain layout and scales the camera-distance window;
height above its flat floor substitutes for the game's scene-depth soft fade.
"""
import random
import bpy
from mathutils import Vector
from sr_impex.utilities.forge_environment import read_rays,game_direction


def build(stage,scene,library,center,span,ground_z,camera):
    config=read_rays(library)
    if not config.count or not config.intensity:return None
    images=[]
    for name in (config.texture,config.cloud_texture,config.cloud_distortion):
        image=bpy.data.images.load(str(library.resolve(name).source),check_existing=True)
        image.colorspace_settings.name='Non-Color';image.alpha_mode='CHANNEL_PACKED';images.append(image)
    scene.view_layers[0].update()
    right=camera.matrix_world.to_3x3()@Vector((1,0,0));right.z=0;right.normalize()
    sun=Vector(center)+Vector(game_direction(config.position)).normalized()*span*8.
    rng=random.Random(0xea8965f5);vertices=[];faces=[]
    for i in range(min(config.count,128)):
        x,y=(rng.uniform(-4.,4.)*span for _ in range(2))
        if i<3:x,y=((.35,-.30),(-.4,.25),(.9,.5))[i];x*=span;y*=span
        point=Vector((center.x+x,center.y+y,ground_z))
        width=rng.uniform(config.min_size,config.max_size)
        first=len(vertices);vertices.extend((tuple(sun),tuple(point+right*width),tuple(point-right*width)))
        faces.append((first,first+1,first+2))
    mesh=bpy.data.meshes.new('Forge ray fans');mesh.from_pydata(vertices,[],faces)
    uv=mesh.uv_layers.new(name='Forge ray profile')
    for polygon in mesh.polygons:
        for index,value in zip(polygon.loop_indices,((.5,1.),(0.,0.),(1.,0.))):uv.data[index].uv=value
    obj=bpy.data.objects.new('Forge Sun Rays',mesh);stage.objects.link(obj)
    obj['_sr_render_helper']=True;obj['_sr_forge_rays']=True;obj.hide_select=True
    for attr in ('visible_shadow','visible_diffuse','visible_glossy','visible_transmission'):
        if hasattr(obj,attr):setattr(obj,attr,False)
    material=bpy.data.materials.new('Forge ray preview');material.use_nodes=True
    material.surface_render_method='BLENDED'
    if hasattr(material,'use_transparency_overlap'):material.use_transparency_overlap=True
    mesh.materials.append(material)
    tree=material.node_tree;nodes=tree.nodes;links=tree.links;nodes.clear()
    def connect(value,socket):
        if hasattr(value,'is_output'):links.new(value,socket)
        else:socket.default_value=value
    def math_node(operation,a,b=0.,clamp=False):
        node=nodes.new('ShaderNodeMath');node.operation=operation;node.use_clamp=clamp
        connect(a,node.inputs[0]);connect(b,node.inputs[1]);return node.outputs[0]
    def vector_node(operation,a,b):
        node=nodes.new('ShaderNodeVectorMath');node.operation=operation
        connect(a,node.inputs[0]);connect(b,node.inputs[3] if operation=='SCALE' else node.inputs[1]);return node.outputs['Vector']
    def combine(x,y,z=0.):
        node=nodes.new('ShaderNodeCombineXYZ')
        for value,socket in zip((x,y,z),node.inputs):connect(value,socket)
        return node.outputs[0]
    def texture(image,coords):
        node=nodes.new('ShaderNodeTexImage');node.image=image;node.extension='REPEAT'
        connect(coords,node.inputs['Vector']);return node
    texcoord=nodes.new('ShaderNodeTexCoord')
    profile=texture(images[0],texcoord.outputs['UV']);profile.name='Original Forge Ray Alpha'
    geo=nodes.new('ShaderNodeNewGeometry');xyz=nodes.new('ShaderNodeSeparateXYZ');links.new(geo.outputs['Position'],xyz.inputs[0])
    # Native world Y is height. In the imported Blender basis: X=Yb, Y=Zb, Z=-Xb.
    px,py,pz=config.cloud_projection
    u=math_node('ADD',xyz.outputs['Y'],math_node('MULTIPLY',xyz.outputs['Z'],px/py))
    v=math_node('ADD',math_node('MULTIPLY',xyz.outputs['X'],-1.),math_node('MULTIPLY',xyz.outputs['Z'],pz/py))
    base_uv=vector_node('SCALE',combine(u,v),1./config.cloud_tiling)
    clock=nodes.new('ShaderNodeValue');clock.name='Scene time (seconds)'
    driver=clock.outputs[0].driver_add('default_value').driver
    for name,path in (('fps','render.fps'),('base','render.fps_base')):
        variable=driver.variables.new();variable.name=name;variable.type='SINGLE_PROP'
        variable.targets[0].id_type='SCENE';variable.targets[0].id=scene;variable.targets[0].data_path=path
    driver.expression='frame * base / fps'
    scroll=vector_node('SCALE',(*[x/config.cloud_tiling for x in config.cloud_scroll],0.),clock.outputs[0])
    moving_uv=vector_node('ADD',base_uv,scroll)
    distortion=texture(images[2],base_uv)
    distortion_rg=nodes.new('ShaderNodeSeparateColor');distortion_rg.mode='RGB';links.new(distortion.outputs['Color'],distortion_rg.inputs[0])
    du=math_node('SUBTRACT',math_node('MULTIPLY',distortion_rg.outputs['Red'],2.),1.)
    dv=math_node('SUBTRACT',math_node('MULTIPLY',distortion_rg.outputs['Green'],2.),1.)
    offset=vector_node('SCALE',combine(du,dv),config.cloud_distortion_scale/config.cloud_tiling)
    cloud=texture(images[1],vector_node('ADD',moving_uv,offset));cloud.name='Forge cloud mask'
    green=nodes.new('ShaderNodeSeparateColor');green.mode='RGB';links.new(cloud.outputs['Color'],green.inputs[0])
    height=math_node('SUBTRACT',xyz.outputs['Z'],ground_z)
    ground_fade=math_node('DIVIDE',height,config.ground_distance,clamp=True)
    depth=nodes.new('ShaderNodeCameraData')
    center_depth=max(.001,(camera.location-Vector(center)).length)
    adjusted=math_node('MULTIPLY',depth.outputs['View Z Depth'],config.screen_distance[1]/center_depth)
    near,start,end,far=config.screen_distance
    fade_in=math_node('DIVIDE',math_node('SUBTRACT',adjusted,near),start-near,clamp=True)
    fade_out=math_node('DIVIDE',math_node('SUBTRACT',far,adjusted),far-end,clamp=True)
    alpha=profile.outputs['Alpha']
    for value in (green.outputs['Green'],ground_fade,fade_in,fade_out,config.intensity):alpha=math_node('MULTIPLY',alpha,value)
    path=nodes.new('ShaderNodeLightPath')
    alpha=math_node('MULTIPLY',alpha,path.outputs['Is Camera Ray'])
    emission=nodes.new('ShaderNodeEmission');emission.inputs['Color'].default_value=(*config.color,1.)
    # Native handler 10114380 selects preset 30B: SRC_ALPHA / INV_SRC_ALPHA.
    transparent=nodes.new('ShaderNodeBsdfTransparent');blend=nodes.new('ShaderNodeMixShader')
    blend.name='Native 30B alpha over'
    links.new(alpha,blend.inputs[0]);links.new(transparent.outputs[0],blend.inputs[1]);links.new(emission.outputs[0],blend.inputs[2])
    output=nodes.new('ShaderNodeOutputMaterial');links.new(blend.outputs[0],output.inputs['Surface'])
    stage['rays_count']=len(faces);stage['rays_texture']=config.texture;stage['ray_sun_rgb']=config.color
    stage['ray_ground_distance']=config.ground_distance
    stage['rays_scope']='Original ray alpha/cloud masks and color; close-up layout/distance and flat-floor depth-fade preview'
    return obj
