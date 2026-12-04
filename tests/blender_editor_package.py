"""Install the current editor ZIP into a temporary path and exercise its operators."""
from pathlib import Path
import sys
import re
import tempfile
import zipfile
import bpy

project = Path(__file__).resolve().parents[1]
arguments = sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else []
version='.'.join(re.search(r'"version":\s*\((\d+),\s*(\d+),\s*(\d+)\)',
    (project/'sr_impex/__init__.py').read_text(encoding='utf-8')).groups())
package = Path(arguments[0]) if arguments else project / f'artifacts/SR-ImpEx-for-Blender-{version}.zip'
offline_forge_files = {
    'sr_impex/blender/forge_capture.js',
    'sr_impex/blender/forge_protocol.py',
    'sr_impex/blender/forge_runtime.js',
    'sr_impex/blender/forge_scenarios.js',
    'sr_impex/blender/forge_view.py',
    'sr_impex/blender/forge_worker.py',
    'sr_impex/utilities/forge_material_test.py',
    'sr_impex/docs/plugin/forge_preview.md',
}
with tempfile.TemporaryDirectory(prefix='sr-editor-install-') as folder:
    with zipfile.ZipFile(package) as archive:
        assert all((name == 'license' or name.startswith('sr_impex/')) and '..' not in Path(name).parts
                   for name in archive.namelist())
        assert not offline_forge_files.intersection(archive.namelist())
        assert not any(name.startswith('sr_impex/docs/') for name in archive.namelist())
        archive.extractall(folder)
    sys.path.insert(0, folder)
    import sr_impex
    assert Path(sr_impex.__file__).is_relative_to(folder)
    sr_impex.register()
    assert 'sr_impex.blender.forge_view' not in sys.modules
    assert 'forge_launcher' not in sr_impex.MyAddonPreferences.bl_rna.properties
    assert 'forge_python' not in sr_impex.MyAddonPreferences.bl_rna.properties
    assert not hasattr(bpy.types.WindowManager, 'sr_forge_auto_update')
    assert bpy.ops.drs.add_render.get_rna_type().identifier
    assert bpy.ops.export_scene.sr_pak.get_rna_type().identifier
    assert bpy.ops.drs.check_model.get_rna_type().identifier
    assert bpy.ops.drs.select_model_issue.get_rna_type().identifier
    assert hasattr(bpy.context.window_manager,'bmg_authoring')
    assert not hasattr(bpy.types,'BMG_PT_mesh_state_editor')
    assert bpy.ops.scene.new_bf_scene(model_name='packaged_editor', use_selected=True) == {'FINISHED'}
    assert bpy.ops.drs.setup_material() == {'FINISHED'}
    assert bpy.ops.drs.check_model() == {'FINISHED'}
    assert bpy.ops.drs.material_add_environment_cubemap() == {'FINISHED'}
    assert bpy.data.images.get('SR Neutral Studio Cubemap') is not None
    from sr_impex.utilities.artist_context import find_model
    model=find_model(bpy.context);model.sr_model_size=2.
    from sr_impex.blender.model_size import helper
    assert helper(model).scale.x==2.
    from sr_impex.blender import effect_controller
    from sr_impex.blender import building_placement
    from sr_impex.utilities import effect_rotation
    assert effect_controller.Controller and effect_rotation.sample
    assert building_placement.ensure and building_placement.PROXY=='_sr_bmg_pose_instance'
    from sr_impex.blender.editors import animation_events_editor
    assert animation_events_editor.DRS_OT_AnimationEvents
    assert hasattr(bpy.context.window_manager,'sr_animation_events')
    report = bpy.context.window_manager.sr_model_report
    assert report.meshes == 1 and report.triangles == 12
    assert not [i.message for i in report.issues if i.severity == 'ERROR']
    from sr_impex.utilities.drs_utility import logger
    logger.display = lambda: None
    result = bpy.ops.export_scene.drs(filepath=str(Path(folder)/'packaged.drs'), model_type='StaticObjectNoCollision')
    assert result == {'FINISHED'}, logger.messages
    from sr_impex.definitions.drs_definitions import DRS
    assert DRS().read(str(Path(folder)/'packaged.drs')).cdsp_mesh_file.mesh_count == 1
    sr_impex.unregister()
    assert not hasattr(bpy.types.WindowManager, 'sr_model_report')
    assert not hasattr(bpy.types.WindowManager,'sr_animation_events')
print('PACKAGED_EDITOR_ISOLATED_INSTALL_REGISTER_CHECK_EXPORT_REIMPORT_UNREGISTER_OK', flush=True)
