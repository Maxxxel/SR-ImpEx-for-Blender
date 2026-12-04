"""Exercise native PAK export through Blender's real File > Export operator."""
from pathlib import Path
import sys,tempfile,zipfile
from unittest.mock import patch
import bpy

ROOT=Path(__file__).resolve().parents[1]
arguments=sys.argv[sys.argv.index('--')+1:] if '--' in sys.argv else []
installed=None
if arguments:
    installed=tempfile.TemporaryDirectory(prefix='sr-pak-package-')
    with zipfile.ZipFile(arguments[0]) as archive:archive.extractall(installed.name)
    sys.path.insert(0,installed.name)
else:sys.path.insert(0,str(ROOT))
import sr_impex
if installed:assert Path(sr_impex.__file__).is_relative_to(installed.name)
sr_impex.register()
from sr_impex.utilities.effect_assets import pak_entries,virtual_path
from sr_impex.utilities.artist_context import find_model
from sr_impex.blender.pak_export import default_folder,export_package
from sr_impex.utilities.drs_utility import logger
from sr_impex.utilities.building_export import find_building
from sr_impex.definitions.drs_definitions import DRS
from sr_impex.definitions.bmg_definitions import BMG
logger.display=lambda:None


def extract(package,folder):
    result={}
    for member in pak_entries(package):
        key=virtual_path(member.name);target=folder/key
        assert target.resolve().is_relative_to(folder.resolve())
        target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(member.read())
        result[key]=target
    return result


with tempfile.TemporaryDirectory(prefix='sr-pak-integration-') as temporary:
    folder=Path(temporary)
    assert bpy.ops.export_scene.sr_pak.get_rna_type().identifier
    assert bpy.ops.scene.new_bf_scene(model_name='pak_static',use_selected=True)=={'FINISHED'}
    assert bpy.ops.drs.setup_material()=={'FINISHED'}
    model=find_model(bpy.context)
    image=bpy.data.images.new('Exported paint',width=4,height=4,alpha=True)
    image.pixels[:]=[.2,.6,.8,1.]*16
    obj=bpy.context.object
    row=next(row for row in obj.active_material.drs_settings.textures if row.name=='ColorMap')
    row.image=image;row.enabled=True
    prefix='bf1/gfx/objects/custom/pak_static'
    assert default_folder(model)==prefix
    destination=folder/'pak_static.pak'
    assert bpy.ops.export_scene.sr_pak(filepath=str(destination),pak_folder=prefix)=={'FINISHED'}
    files=extract(destination,folder/'readback')
    assert set(files)=={prefix+'/pak_static.drs',prefix+'/pak_static_col.dds'}
    assert DRS().read(str(files[prefix+'/pak_static.drs'])).cdsp_mesh_file.mesh_count==1
    assert files[prefix+'/pak_static_col.dds'].read_bytes().startswith(b'DDS ')
    print('PAK_MENU_STATIC_MODEL_TEXTURE_AND_NATIVE_READBACK_OK',flush=True)

    renamed=folder/'sr-custom-patch.pak'
    assert bpy.ops.export_scene.sr_pak(filepath=str(renamed),pak_folder=prefix)=={'FINISHED'}
    assert prefix+'/pak_static.drs' in {virtual_path(entry.name) for entry in pak_entries(renamed)}
    print('PAK_ARCHIVE_NAME_DOES_NOT_RENAME_MODEL_RESOURCE_OK',flush=True)

    fake_game=folder/'game';(fake_game/'base/pak').mkdir(parents=True)
    (fake_game/'foundationr.dll').touch()
    original_pak=fake_game/'base/pak/original.pak';original_pak.write_bytes(b'original')
    with patch('sr_impex.blender.asset_preferences.paths',return_value=('','')):
        try:
            export_package(bpy.context,str(original_pak),model,prefix)
            raise AssertionError('Writing into a game installation was accepted')
        except ValueError as exc:assert 'outside your game installation' in str(exc)
    assert original_pak.read_bytes()==b'original'
    print('PAK_GAME_INSTALLATION_PROTECTED_WITHOUT_SAVED_PREFERENCES_OK',flush=True)

    # Keep an existing archive intact if staging/export fails.
    before=destination.read_bytes();uv=obj.data.uv_layers.active
    uvs=[tuple(p.uv) for p in uv.data];obj.data.uv_layers.remove(uv)
    try:
        export_package(bpy.context,str(destination),model,prefix)
        raise AssertionError('Missing UV map was accepted')
    except ValueError:pass
    assert destination.read_bytes()==before
    restored=obj.data.uv_layers.new(name='UVMap')
    for loop,value in zip(restored.data,uvs):loop.uv=value
    print('PAK_FAILED_EXPORT_PRESERVES_EXISTING_ARCHIVE_OK',flush=True)

    # An imported BF path should fill the archive folder automatically.
    model['_bmg_source_path']=str(folder/'bf1/gfx/units/fire/example/unit_example.drs')
    assert default_folder(model)=='bf1/gfx/units/fire/example'
    del model['_bmg_source_path']

    # Build two building states and verify their complete links inside the PAK.
    assert bpy.ops.bmg.new_building(building_name='pak_building')=={'FINISHED'}
    building=find_building(bpy.context)
    assert bpy.ops.bmg.add_building_state(cell_index=4,state_id=2)=={'FINISHED'}
    prefix='bf1/gfx/buildings/custom/pak_building'
    assert default_folder(building)==prefix
    destination=folder/'pak_building.pak'
    assert bpy.ops.export_scene.sr_pak(filepath=str(destination),pak_folder=prefix)=={'FINISHED'}
    files=extract(destination,folder/'building-readback')
    assert prefix+'/pak_building.bmg' in files
    value=BMG().read(str(files[prefix+'/pak_building.bmg']))
    states=value.mesh_set_grid.mesh_modules[4].state_based_mesh_set.mesh_states
    assert {state.state_id for state in states}=={0,2}
    assert len([name for name in files if name.endswith('.dds')])==1
    for state in states:
        resource=files[prefix+'/'+state.resource_file.lower()]
        drs=DRS().read(str(resource))
        for mesh in drs.cdsp_mesh_file.meshes:
            for texture in mesh.textures.textures:
                assert prefix+'/'+texture.name.lower()+'.dds' in files
    assert not any('additionalfiles/' in name or name.endswith('.json') for name in files)
    print('PAK_BUILDING_ALL_STATES_SHARED_TEXTURES_AND_LINKS_OK',flush=True)

    # Real animated buildings also need clips and their local destruction files.
    from sr_impex.utilities import bmg_utility as bu
    bu.logger.display=lambda:None
    source=Path('D:/Games/Skylords Reborn/Mods/Unpack/bf1/gfx/buildings/bandits/artillery/building_bandits_artillery.bmg')
    if source.is_file():
        source_bytes=source.read_bytes();previous=set(bpy.data.collections)
        # Supply this test fixture's installation path without changing user preferences.
        with patch('sr_impex.blender.asset_preferences.paths',return_value=('D:/Games/Skylords Reborn','')):
            assert bu.load_bmg(bpy.context,str(source),import_animation=False,import_collision_shape=False,
                import_construction=False,import_debris=False)=={'FINISHED'}
            building=next(c for c in bpy.data.collections if c not in previous and 'sr_impex_meshgrid_blob' in c)
            assert default_folder(building)=='bf1/gfx/buildings/bandits/artillery'
            destination=folder/'building_bandits_artillery.pak'
            report=export_package(bpy.context,str(destination),building,default_folder(building))
        files=extract(destination,folder/'real-building-readback')
        assert any(name.endswith('.ska') for name in files),'Unloaded animation files were not included'
        assert report['model'] in files
        assert BMG().read(str(files[report['model']])).animation_set is not None
        assert source.read_bytes()==source_bytes
        print('PAK_REAL_ANIMATED_BUILDING_AND_UNLOADED_SKA_FILES_OK',len(files),flush=True)

sr_impex.unregister()
assert not hasattr(bpy.types,'EXPORT_SCENE_OT_sr_pak')
print('BLENDER_PAK_EXPORT_OK',flush=True)
