"""Actual Blender 5 integration checks; originals are read only."""
import json
from pathlib import Path
import sys
from io import BytesIO
from struct import pack,unpack
import tempfile
import zipfile

import bpy
ROOT=Path(__file__).resolve().parents[1]
arguments=sys.argv[sys.argv.index('--')+1:] if '--' in sys.argv else []
package_folder=None
if arguments:
    package_folder=tempfile.TemporaryDirectory(prefix='sr-material-package-')
    with zipfile.ZipFile(arguments[0]) as archive:
        archive.extractall(package_folder.name)
    sys.path.insert(0,package_folder.name)
else:
    sys.path.insert(0,str(ROOT))
import sr_impex
if package_folder:
    assert Path(sr_impex.__file__).is_relative_to(package_folder.name)
sr_impex.register()
from sr_impex.blender.editors import material_editor as editor
from sr_impex.blender.drs_material import DRSMaterial
from sr_impex.utilities.material_schema import schema, catalog, PARAM_ID, COLOR_ID, REF_ID, FLUID_ID, DEFAULT_ID
from sr_impex.definitions.mesh_definitions import BattleforgeMesh

print('TEST_VERSION',bpy.app.version_string,flush=True)
obj=bpy.context.object
mat=DRSMaterial('Material workflow check').material
obj.data.materials.clear();obj.data.materials.append(mat)
editor.sync_material(mat,obj)
assert mat.node_tree.nodes['DRS_Engine_Group'].node_tree is not None
assert len(catalog())==57
for item in catalog():
    mat.drs_settings.material_type=item['name']
    editor.sync_material(mat,obj)
    assert editor.handler_id(mat.drs_settings)==int(item['id'],16)
    out=BattleforgeMesh();editor.apply_parameter_blocks(obj,out)
    assert out.material_id&0xffff==int(item['id'],16)
print('ALL_57_HANDLERS_OK',flush=True)
from sr_impex.utilities.material_schema import SCRATCH_ID
particle_image=bpy.data.images.new('Particle source',width=2,height=2,alpha=True)
mat.drs_settings.material_type='ParticleSystem'
particle=next(r for r in mat.drs_settings.textures if int(r.identifier,0)==SCRATCH_ID)
particle.image=particle_image;particle.enabled=True;editor.sync_material(mat,obj)
node=mat.node_tree.nodes['DRS_Engine_Group']
assert node.inputs['Color Map'].links[0].from_node.get('drs_texture_id')==SCRATCH_ID
assert not node.inputs['Scratch Alpha'].is_linked
mat.drs_settings.material_type='DiffuseSpecular'
spec=next(r for r in mat.drs_settings.textures if int(r.identifier,0)==PARAM_ID)
spec.image=particle_image;spec.enabled=True;editor.sync_material(mat,obj)
assert node.inputs['Parameter Map'].links[0].from_node.get('drs_texture_id')==PARAM_ID
assert node.inputs['Family'].default_value==1
assert not node.inputs['Fluid Color'].is_linked
mat.drs_settings.material_type='DiffuseSpecularMaskedColor'
masked=next(r for r in mat.drs_settings.colors if r.name=='MaskedColor')
masked.enabled=True;masked.color=(.2,.4,.6);editor.sync_material(mat,obj)
assert node.inputs['Use Masked Color'].default_value==1
assert all(abs(a-b)<1e-5 for a,b in zip(node.inputs['Masked Color'].default_value[:3],(.2,.4,.6)))
print('HANDLER_SPECIFIC_TEXTURE_ROUTING_OK',flush=True)
mat.drs_settings.material_type='Billboard'
mask_row=next(r for r in mat.drs_settings.textures if int(r.identifier,0)==SCRATCH_ID)
mask_row.image=particle_image;mask_row.enabled=True
obj.drs_material.bit_22=True;editor.sync_material(mat,obj)
assert node.inputs['Use Alpha Mask'].default_value==1
assert node.inputs['Use Texture Alpha'].default_value==1
assert node.inputs['Mask Alpha'].links[0].from_node.get('drs_texture_id')==SCRATCH_ID
assert not node.inputs['Scratch Alpha'].is_linked
obj.drs_material.bit_22=False;editor.sync_material(mat,obj)
assert node.inputs['Use Alpha Mask'].default_value==0
mat.drs_settings.material_type='Default';editor.sync_material(mat,obj)
assert node.inputs['Use Alpha Mask'].default_value==0 and not node.inputs['Mask Alpha'].is_linked
print('BILLBOARD_MASK_FLAG_AND_HANDLER_ISOLATION_OK',flush=True)
assert not mat.drs_settings.technical_controls
textures=[n for n in mat.node_tree.nodes if n.type=='TEX_IMAGE' and n.get('drs_texture_id') is not None]
assert textures and all(n.hide and not n.show_options for n in textures)
mat.drs_settings.technical_controls=True
assert all(not n.hide and n.show_options for n in textures)
mat.drs_settings.technical_controls=False
print('ARTIST_VIEW_HIDES_INTERNAL_TEXTURE_OPTIONS_OK',flush=True)
mat.drs_settings.material_type='Default'
s=mat.drs_settings
obj.drs_material.bit_31=True
assert int(obj.drs_material.bool_parameter)&0xffffffff==1<<31
obj.drs_material.bit_16=True
assert int(obj.drs_material.bool_parameter)&0xffffffff==(1<<31)|(1<<16)
print('UINT32_FLAGS_OK',flush=True)
image=bpy.data.images.new('parameter test',width=2,height=2,alpha=True,float_buffer=True)
image.colorspace_settings.name='Non-Color';image.pixels[:]=[.2,.4,.6,.8]*4
row=next(r for r in s.textures if int(r.identifier,0)==PARAM_ID);row.image=image;row.enabled=True
s.auto_features=True
editor.sync_material(mat,obj)
assert mat['_drs_flags']&1<<16
s.parameter_source='SCALARS';assert not mat['_drs_flags']&1<<16
s.parameter_source='SEPARATE';s.roughness_image=image;s.metalness_image=image;s.mask_image=image;s.emission_image=image
packed=editor.pack_artist_map(s,mat)
actual=list(packed.pixels[:4]);assert all(abs(a-b)<1e-5 for a,b in zip(actual,(.8,.2,.2,.2))),actual
bpy.data.images.remove(packed)
print('CORRECT_CHANNEL_PACKING_OK',flush=True)
# Changing an unsaved file-backed data image's interpretation must preserve its
# edits just like changing a generated image does.
with tempfile.TemporaryDirectory() as folder:
    path=Path(folder)/'dirty-source.png'
    image.filepath_raw=str(path);image.file_format='PNG';image.save()
    loaded=bpy.data.images.load(str(path),check_existing=False)
    loaded.pixels[:]=[.13,.23,.33,.43]*4
    before=list(loaded.pixels[:]);assert loaded.is_dirty
    editor.configure_image(loaded,'Non-Color',packed_alpha=True)
    assert all(abs(a-b)<1e-6 for a,b in zip(loaded.pixels[:],before))
    bpy.data.images.remove(loaded)
print('DIRTY_FILE_IMAGE_PIXELS_PRESERVED_OK',flush=True)
# Each absent separate image falls back to its own packed-map channel, both in
# the shader and in the exporter; supplied grayscale images are data maps.
s.metalness_image=None;s.emission_image=None
packed=editor.pack_artist_map(s,mat)
actual=list(packed.pixels[:4]);assert all(abs(a-b)<1e-5 for a,b in zip(actual,(.8,.4,.2,.8))),actual
bpy.data.images.remove(packed)
group=mat.node_tree.nodes['DRS_Engine_Group']
assert [group.inputs['Separate '+name+' Present'].default_value for name in ('Roughness','Metallic','Mask','Emission')]==[1,0,1,0]
assert image.colorspace_settings.name=='Non-Color'
print('MIXED_MAP_FALLBACK_PREVIEW_AND_EXPORT_OK',flush=True)
# A saved v2 material migrates its group without losing graph connections.
old=group.node_tree.copy();old.name='Legacy material switch test'
item=next(item for item in old.interface.items_tree if item.name=='Mask Alpha')
old.interface.remove(item);group.node_tree=old
editor.sync_material(mat,obj)
assert 'Use Vertex Color' in group.inputs
assert group.inputs['Parameter Map'].is_linked and group.outputs['Surface'].is_linked
assert group.inputs['Separate Metallic Present'].default_value==0
print('MATERIAL_GROUP_MIGRATION_PRESERVES_LINKS_OK',flush=True)
s.parameter_source='PACKED'
obj.drs_flow.use_flow=True
obj.drs_flow.min_flow_speed=(.1,.2,.3,0);obj.drs_flow.max_flow_speed=(.1,.2,.3,0)
obj.drs_flow.flow_scale=(1,1,1,0)
bpy.context.scene.frame_set(1);a=tuple(mat['_sr_flow_offset'])
bpy.context.scene.frame_set(25);b=tuple(mat['_sr_flow_offset'])
assert a!=b,(a,b)
evaluated=mat.node_tree.evaluated_get(bpy.context.evaluated_depsgraph_get())
offset=tuple(obj.evaluated_get(bpy.context.evaluated_depsgraph_get())['_sr_flow_offset'])
assert evaluated.nodes['SR Flow Object Offset'].attribute_type=='OBJECT'
assert all(abs(x-y)<1e-5 for x,y in zip(offset,b)),(offset,b)
assert obj.animation_data is None  # This regression uses a completely static mesh.
bpy.context.scene.frame_set(1);assert tuple(mat['_sr_flow_offset'])==a
assert mat.node_tree.animation_data is None or (not mat.node_tree.animation_data.drivers and mat.node_tree.animation_data.action is None)
# Per-object controls must survive shared material use without cross-talk.
clone=obj.copy();bpy.context.collection.objects.link(clone)
clone.drs_flow.min_flow_speed=(.4,.5,.6,0);clone.drs_flow.max_flow_speed=(.4,.5,.6,0)
bpy.context.scene.frame_set(25)
assert tuple(obj['_sr_flow_offset'])!=tuple(clone['_sr_flow_offset'])
assert obj.animation_data is None and clone.animation_data is None
bpy.data.objects.remove(clone,do_unlink=True)
print('FLOW_SCRUBBING_OK',flush=True)
from sr_impex.blender import material_preview
atlas=material_preview.ensure_flow_image()
old_path=material_preview.Path
def unexpected_path(*args,**kwargs):raise AssertionError('Packed flow atlas accessed filesystem during playback')
material_preview.Path=unexpected_path
try:
    for _ in range(10):assert material_preview.ensure_flow_image()==atlas
finally:material_preview.Path=old_path
unused=DRSMaterial('Unused scene material').material
old_update=editor.update_flow;visited=[]
editor.update_flow=lambda scene,material,obj=None:visited.append(material)
try:
    editor.frame_update(bpy.context.scene)
    assert mat in visited and unused not in visited
    visited.clear();obj.hide_set(True)
    editor.frame_update(bpy.context.scene)
    assert mat not in visited
finally:editor.update_flow=old_update
obj.hide_set(False)
print('FLOW_ATLAS_FAST_PATH_AND_SCENE_MATERIAL_SCOPE_OK',flush=True)
before=int(obj.drs_material.bool_parameter)&0xffffffff
s.preview_refraction=not s.preview_refraction
assert int(obj.drs_material.bool_parameter)&0xffffffff==before
print('REFRACTION_NOT_ENVIRONMENT_FLAG_OK',flush=True)
obj.drs_material.bit_18=True
assert obj.drs_material.bit_18
print('ENVIRONMENT_FALLBACK_ALLOWED_OK',flush=True)
result=BattleforgeMesh()
calls=[]
def convert(image,*args,**kwargs):
    calls.append((image.name,kwargs));return 'test'+kwargs['file_ending']+'.dds'
with tempfile.TemporaryDirectory() as temporary:
    editor.export_material(obj,result,0,'test',temporary,'auto',convert)
assert result.material_id==DEFAULT_ID
assert any(t.identifier==PARAM_ID for t in result.textures.textures)
print('MATERIAL_EXPORT_OK',flush=True)
# Editing a profile and switching away/back must retain the artist's values.
row=next(r for r in s.scalars if int(r.identifier,0)==0x63737435)
row.value=7.25
s.material_type='DiffuseSpecular';s.material_type='Default'
assert next(r for r in s.scalars if int(r.identifier,0)==0x63737435).value==7.25
print('MATERIAL_PROFILE_RESTORE_OK',flush=True)
# Missing imported vector entries keep engine defaults in the UI, without
# silently adding those entries on an unchanged export.
source=BattleforgeMesh(material_id=DEFAULT_ID,material_parameters=-86061050)
source.flow=editor.Flow().read(BytesIO(pack('<I',1)+pack('<I4f',editor.FLOW_IDS[0],0,1,0,0)))
editor.import_settings(mat,source,'')
editor.hydrate_object_flow(obj,source)
assert tuple(obj.drs_flow.flow_scale)==(1,1,1,0)
result=BattleforgeMesh();editor.apply_parameter_blocks(obj,result)
assert len(result.flow.entries)==1,result.flow.entries
obj.drs_flow.flow_scale=(2,1,1,0)
editor.apply_parameter_blocks(obj,result)
assert any(identifier==editor.FLOW_IDS[3] for identifier,_ in result.flow.entries)
print('PARTIAL_VECTOR_LIST_EDIT_OK',flush=True)
# Older saved materials automatically migrate their flow group and reconnect
# the fluid texture when the timeline advances.
flow_node=mat.node_tree.nodes['DRS_Flow_Coordinates']
old=bpy.data.node_groups.new('Legacy flow test','ShaderNodeTree')
old.interface.new_socket(name='Scale',in_out='INPUT',socket_type='NodeSocketVector')
old.interface.new_socket(name='Offset',in_out='INPUT',socket_type='NodeSocketVector')
old.interface.new_socket(name='Lookup UV',in_out='OUTPUT',socket_type='NodeSocketVector')
flow_node.node_tree=old
editor.update_flow(bpy.context.scene,mat,obj)
assert flow_node.node_tree.get('_sr_flow_rest_position')
assert obj.add_rest_position_attribute
fluid=next(n for n in mat.node_tree.nodes if n.get('drs_texture_id')==FLUID_ID)
assert fluid.inputs['Vector'].is_linked
print('LEGACY_FLOW_MIGRATION_OK',flush=True)
from sr_impex.blender.battleforge_preview import make_preview_scene
ref=next(r for r in mat.drs_settings.textures if int(r.identifier,0)==REF_ID)
ref.image=image;ref.enabled=True;mat.drs_settings.preview_refraction=True
preview=make_preview_scene([obj],'Integration preview')
assert preview.get('_drs_screen_refraction')
assert len(preview.view_layers)==2
assert preview.compositing_node_group if bpy.app.version>=(5,0,0) else preview.node_tree
print('SCREEN_REFRACTION_SCENE_SETUP_OK',flush=True)
ambiguous=BattleforgeMesh(material_id=0x7272,material_parameters=-86061050,flow=editor.Flow(length=0))
editor.import_settings(mat,ambiguous,'')
assert mat.drs_settings.material_type=='Unknown'
assert editor.handler_id(mat.drs_settings)==0x7272
print('AMBIGUOUS_HANDLER_ID_PRESERVED_OK',flush=True)
mat.drs_settings.material_type='ParticleSystem'
particle=next(r for r in mat.drs_settings.textures if int(r.identifier,0)==SCRATCH_ID)
particle.image=particle_image;particle.enabled=True;editor.sync_material(mat,obj)
mat['_drs_preview_routing_version']=3
old=group.node_tree.copy();old.name='Legacy saved material'
item=next(item for item in old.interface.items_tree if item.name=='Use Vertex Color')
old.interface.remove(item);group.node_tree=old
custom=mat.node_tree.nodes.new('ShaderNodeValue');custom.name='Artist custom scalar'
mat.node_tree.links.new(custom.outputs[0],group.inputs['Smoothness'])
with tempfile.TemporaryDirectory() as folder:
    blend=str(Path(folder)/'legacy-material.blend')
    bpy.ops.wm.save_as_mainfile(filepath=blend)
    bpy.ops.wm.open_mainfile(filepath=blend)
    reopened=bpy.data.materials['Material workflow check'].node_tree.nodes['DRS_Engine_Group']
    assert 'Use Vertex Color' in reopened.inputs
    assert 'Mask Alpha' in reopened.inputs
    assert reopened.inputs['Smoothness'].links[0].from_node.name=='Artist custom scalar'
    assert reopened.outputs['Surface'].is_linked
    assert reopened.inputs['Color Map'].links[0].from_node.get('drs_texture_id')==SCRATCH_ID
print('SAVED_MATERIAL_LOAD_MIGRATION_OK',flush=True)
print('BLENDER_MATERIAL_WORKFLOW_OK',flush=True)
