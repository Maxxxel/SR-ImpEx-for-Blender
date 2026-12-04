"""Export regressions for shared building textures, names and decal anchors."""
from pathlib import Path
import sys,tempfile,zipfile
import numpy as np
import bpy
from mathutils import Matrix,Vector

ROOT=Path(__file__).resolve().parents[1]
arguments=sys.argv[sys.argv.index('--')+1:] if '--' in sys.argv else []
installed=None
if arguments:
    installed=tempfile.TemporaryDirectory(prefix='sr-issue-package-')
    with zipfile.ZipFile(arguments[0]) as archive:archive.extractall(installed.name)
    sys.path.insert(0,installed.name)
else:sys.path.insert(0,str(ROOT))
import sr_impex
if installed:assert Path(sr_impex.__file__).is_relative_to(installed.name)
sr_impex.register()
from sr_impex.blender.drs_material import DRSMaterial
from sr_impex.utilities import drs_utility as du,bmg_utility as bu
from sr_impex.utilities.building_export import export_building,find_building,state_collections
from sr_impex.utilities.artist_context import find_model
from sr_impex.blender.transform_utils import find_game_orientation
from sr_impex.definitions.drs_definitions import DRS
from sr_impex.definitions.bmg_definitions import BMG
du.logger.display=lambda:None;bu.logger.display=lambda:None


def anchors(value):
    return np.array([[p.x,p.y,p.z] for p in value.cdsp_mesh_file.some_points])


with tempfile.TemporaryDirectory(prefix='sr-issue-110-120-') as temporary:
    folder=Path(temporary);source=folder/'source';source.mkdir()
    image=bpy.data.images.new('Fixture',width=4,height=4,alpha=True)
    image.pixels[:]=[.3,.5,.7,1.]*16
    code,*_=du.convert_image_to_dds(image,'building_case_col',str(source),'DXT5',None,'_col','auto')
    assert code==0
    dds=source/'building_case_col.dds'
    loaded=bpy.data.images.load(str(dds));loaded.colorspace_settings.name='sRGB'
    mat=DRSMaterial('Shared building material').material
    row=next(r for r in mat.drs_settings.textures if r.name=='ColorMap')
    row.image=loaded;row.source_path=str(dds);row.source_name='building_case_col';row.enabled=True
    cube=bpy.context.object;cube.data.materials.clear();cube.data.materials.append(mat)
    assert bpy.ops.bmg.new_building(building_name='Building Case')=={'FINISHED'}
    root=find_building(bpy.context)
    assert bpy.ops.bmg.add_building_state(cell_index=4,state_id=2)=={'FINISHED'}
    ground=bpy.data.collections.new('GroundDecal_Collection');root.children.link(ground)
    mesh=bpy.data.meshes.new('Ground geometry')
    mesh.from_pydata([(-2.,0.,-3.),(4.,0.,-3.),(4.,0.,5.),(-2.,0.,5.)],[],[(0,1,2,3)])
    uv=mesh.uv_layers.new(name='UVMap')
    for loop,value in zip(uv.data,[(0,0),(1,0),(1,1),(0,1)]):loop.uv=value
    obj=bpy.data.objects.new('Ground decal',mesh);ground.objects.link(obj)
    obj.parent=find_game_orientation(root);obj.matrix_parent_inverse=Matrix.Identity(4)
    obj.data.materials.append(mat)
    bpy.context.view_layer.update()
    target=folder/'first';target.mkdir()
    report=export_building(bpy.context,target/'building_case.bmg',root=root,export_all_ska_actions=False)
    assert {r['resource'] for r in report['states']}=={
        'building_case_Module0_s0.drs','building_case_Module0_s2.drs'}
    value=BMG().read(str(target/'building_case.bmg'))
    assert value.mesh_set_grid.ground_decal=='building_case_decal.drs'
    assert {p.name for p in target.glob('*.dds')}=={'building_case_col.dds'}
    for resource in [r['resource'] for r in report['states']]+[value.mesh_set_grid.ground_decal]:
        drs=DRS().read(str(target/resource))
        assert drs.cdsp_mesh_file.meshes[0].textures.textures[0].name=='building_case_col'
    assert (target/'building_case_col.dds').read_bytes()==dds.read_bytes()
    print('BUILDING_SHARED_TEXTURES_MODULE_AND_DECAL_NAMES_OK',flush=True)

    row.image=image;row.source_path='';row.source_name=''
    generated=folder/'generated';generated.mkdir()
    export_building(bpy.context,generated/'building_case.bmg',root=root,export_all_ska_actions=False)
    assert {p.name for p in generated.glob('*.dds')}=={'building_case_col.dds'}
    print('GENERATED_MAPS_SHARE_BUILDING_PREFIX_WITHOUT_ZERO_SUFFIX_OK',flush=True)
    row.image=loaded;row.source_path=str(dds);row.source_name='building_case_col'

    previous=set(bpy.data.collections)
    assert bu.load_bmg(bpy.context,str(target/'building_case.bmg'),import_animation=False,
        import_collision_shape=False,import_construction=False,import_debris=False)=={'FINISHED'}
    imported=next(c for c in bpy.data.collections if c not in previous and 'sr_impex_meshgrid_blob' in c)
    second=folder/'second';second.mkdir()
    again=export_building(bpy.context,second/'building_case.bmg',root=imported,export_all_ska_actions=False)
    assert [r['resource'] for r in again['states']]==[r['resource'] for r in report['states']]
    assert BMG().read(str(second/'building_case.bmg')).mesh_set_grid.ground_decal==value.mesh_set_grid.ground_decal
    assert {p.name for p in second.glob('*.dds')}=={'building_case_col.dds'}
    print('IMPORTED_BUILDING_REFERENCE_NAMES_PRESERVED_OK',flush=True)

    decal_path=target/'building_case_decal.drs';original=decal_path.read_bytes()
    original_drs=DRS().read(str(decal_path));original_points=anchors(original_drs)
    assert np.min(original_points[:,0])==-2. and np.min(original_points[:,2])==-3.
    previous=set(bpy.data.collections)
    assert du.load_drs(bpy.context,filepath=str(decal_path),import_animation=False)=={'FINISHED'}
    model=next(c for c in bpy.data.collections if c not in previous and c.name.startswith('DRSModel_'))
    obj=next(o for c in model.children if c.name.startswith('Meshes_Collection') for o in c.objects if o.type=='MESH')
    go=find_game_orientation(model)
    obj.scale=(2.,1.,3.);obj.rotation_euler.y=.37;obj.location=(3.,0.,-4.)
    bpy.context.view_layer.update()
    transform=go.matrix_world.inverted_safe()@obj.matrix_world
    expected=np.array([transform@Vector(p) for p in original_points])
    for o in bpy.context.selected_objects:o.select_set(False)
    obj.select_set(True);bpy.context.view_layer.objects.active=obj
    out=folder/'decal';out.mkdir()
    assert bpy.ops.export_scene.drs(filepath=str(out/'scaled.drs'),model_type='StaticObjectNoCollision',
        export_all_ska_actions=False)=={'FINISHED'},du.logger.messages
    result=DRS().read(str(out/'scaled.drs'))
    np.testing.assert_allclose(anchors(result),expected,atol=2e-5)
    # Applying the object transform must not detach the projection from geometry.
    obj.data.transform(obj.matrix_basis);obj.matrix_basis=Matrix.Identity(4)
    bpy.context.view_layer.update()
    assert bpy.ops.export_scene.drs(filepath=str(out/'applied.drs'),model_type='StaticObjectNoCollision',
        export_all_ska_actions=False)=={'FINISHED'},du.logger.messages
    np.testing.assert_allclose(anchors(DRS().read(str(out/'applied.drs'))),expected,atol=2e-5)
    assert decal_path.read_bytes()==original
    print('DECAL_SCALE_ROTATION_TRANSLATION_AND_APPLIED_SCALE_PROJECTION_OK',flush=True)

print('ISSUES_110_120_EXPORT_REGRESSIONS_OK',flush=True)
