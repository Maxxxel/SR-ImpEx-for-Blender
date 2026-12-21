"""Real Blender building export checks. Original game assets remain read only."""
import json
from io import BytesIO
from pathlib import Path
import sys
import tempfile

import bpy
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import sr_impex
sr_impex.register()
from sr_impex.utilities.building_export import (
    export_building, find_building, create_grid, state_collections, original_bytes,
    CELL_ID, STATE_ID, SOURCE_KEY, SOURCE_PATH, child,
)
from sr_impex.definitions.bmg_definitions import BMG
from sr_impex.definitions.drs_definitions import DRS
from sr_impex.utilities.resource_container import payload_bytes, container_nodes
from sr_impex.blender.editors.bmg_state_editor import MESHGRID_BLOB_KEY
from sr_impex.blender.editors.building_editor import add_state
from sr_impex.blender.drs_material import DRSMaterial
from sr_impex.utilities import bmg_utility as bu
from sr_impex.utilities import drs_utility as du

bu.logger.display = lambda: None
du.logger.display = lambda: None
print('BUILDING_TEST_VERSION', bpy.app.version_string, flush=True)
from sr_impex.definitions.collision_definitions import CollisionShape,BoxShape
from sr_impex.definitions.base_types import Vector3
from types import SimpleNamespace
box=BoxShape()
box.coord_system.matrix.matrix=(1,0,0,0,1,0,0,0,1)
box.coord_system.position=Vector3(1,2,3)
box.geo_aabox.lower_left_corner=Vector3(-1,-1,-1)
box.geo_aabox.upper_right_corner=Vector3(1,1,1)
fixture=bpy.data.collections.new('Collision import regression')
du.import_collision_shapes(fixture,SimpleNamespace(collision_shape=CollisionShape(box_count=1,boxes=[box])))
box_obj=next(iter(fixture.all_objects))
assert abs(box_obj.location.z-3)<1e-6 and box_obj.hide_render
for obj in list(fixture.all_objects):
    mesh=obj.data;bpy.data.objects.remove(obj,do_unlink=True);bpy.data.meshes.remove(mesh)
for col in reversed(list(fixture.children_recursive)):bpy.data.collections.remove(col)
bpy.data.collections.remove(fixture)
print('COLLISION_IMPORT_Z_AND_RENDER_FLAGS_OK',flush=True)
cube = bpy.context.object
cube.data.materials.clear()
cube.data.materials.append(DRSMaterial('building_base').material)
cube.location = (2, 3, 4)
bpy.context.view_layer.update()
source_coordinates = [tuple(v.co) for v in cube.data.vertices]
source_world = cube.matrix_world.copy()
assert bpy.ops.bmg.new_building(building_name='AuthoringTest') == {'FINISHED'}
root = find_building(bpy.context)
assert len(state_collections(root)) == 1
assert (cube.matrix_world.translation-source_world.translation).length < 1e-5
assert bpy.ops.bmg.add_building_state(cell_index=4, state_id=2) == {'FINISHED'}
states = state_collections(root)
damaged = next(o for o in child(states[(4,2)], 'Meshes_Collection').objects if o.type == 'MESH')
damaged.data.vertices[0].co.x += .5
states[(4,2)].hide_render = states[(4,2)].hide_viewport = True
# Multiple material slots must become distinct CDsp mesh records.
cube.data.materials.append(DRSMaterial('building_other').material)
cube.data.polygons[0].material_index = 1
states[(4,0)].hide_render = states[(4,0)].hide_viewport = True
bpy.context.view_layer.update()
before_objects = set(bpy.data.objects)
before_meshes = set(bpy.data.meshes)
before_collections = set(bpy.data.collections)
with tempfile.TemporaryDirectory() as temporary:
    folder = Path(temporary)
    result = export_building(bpy.context, folder/'authoring.bmg', root=root,
        export_all_ska_actions=False)
    assert len(result['states']) == 2
    value = BMG().read(str(folder/'authoring.bmg'))
    assert len(value.mesh_set_grid.mesh_modules) == 9
    assert [s.state_id for s in value.mesh_set_grid.mesh_modules[4].state_based_mesh_set.mesh_states] == [0,2]
    drs = DRS().read(str(folder/'authoring_Module0_s0.drs'))
    assert drs.cdsp_mesh_file.mesh_count == 2
    assert drs.drw_resource_meta.resource_class == 0
    assert (folder/'authoring.bmg-export.json').is_file()
    assert set(bpy.data.objects) == before_objects
    assert set(bpy.data.meshes) == before_meshes
    assert set(bpy.data.collections) == before_collections
    assert [tuple(v.co) for v in cube.data.vertices] == source_coordinates
    assert (cube.matrix_world.translation-source_world.translation).length < 1e-5
    print('NEW_BUILDING_HIDDEN_STATES_MATERIAL_SPLIT_CLEANUP_OK', flush=True)
    # A failed conversion must not publish any files or overwrite an earlier BMG.
    original_output = (folder/'authoring.bmg').read_bytes()
    uv = damaged.data.uv_layers.active
    uv_values = [tuple(loop.uv) for loop in uv.data]
    damaged.data.uv_layers.remove(uv)
    try:
        export_building(bpy.context, folder/'authoring.bmg', root=root, export_all_ska_actions=False)
        raise AssertionError('Missing UV map was accepted')
    except ValueError as exc:
        assert 'UV map' in str(exc)
    assert (folder/'authoring.bmg').read_bytes() == original_output
    assert set(bpy.data.objects) == before_objects
    assert set(bpy.data.meshes) == before_meshes
    print('FAILED_EXPORT_PRESERVES_OUTPUT_AND_SCENE_OK', flush=True)
    restored_uv = damaged.data.uv_layers.new(name='UVMap')
    for loop, value in zip(restored_uv.data, uv_values): loop.uv=value

    assert bpy.ops.bmg.building_settings(name_value='Resized', half_extent=2,
        spacing=3.5, yaw=30, shared_origin=True) == {'FINISHED'}
    assert set(state_collections(root)) == {(12,0),(12,2)}
    assert create_grid(root).module_distance == 3.5
    assert create_grid(root).grid_rotation == 30
    bpy.context.view_layer.update()
    export_building(bpy.context,folder/'resized.bmg',root=root,export_all_ska_actions=False)
    rotated = DRS().read(str(folder/'resized_Module0_s0.drs'))
    before_bounds = drs.cdsp_mesh_file.bounding_box_lower_left_corner
    rotated_bounds = rotated.cdsp_mesh_file.bounding_box_lower_left_corner
    assert max(abs(getattr(before_bounds,k)-getattr(rotated_bounds,k)) for k in ('x','y','z')) < 1e-4
    print('GRID_RESIZE_REMAPS_EDITABLE_STATES_OK', flush=True)
    assert bpy.ops.export_scene.bmg(filepath=str(folder/'operator.drs'), export_all_ska_actions=False) == {'FINISHED'}
    assert (folder/'operator.bmg').is_file()
    assert not (folder/'operator.drs').exists()
    print('BMG_OPERATOR_WRITES_CORRECT_EXTENSION_OK',flush=True)
    assert bpy.ops.bmg.remove_building_state(cell_index=12,state_id=2)=={'FINISHED'}
    assert set(state_collections(root))=={(12,0)}
    assert [s.state_id for s in create_grid(root).mesh_modules[12].state_based_mesh_set.mesh_states]==[0]
    print('REMOVE_BUILDING_STATE_UPDATES_SOURCE_SNAPSHOT_OK',flush=True)

    # Import a real building with multiple states and source collision chunks.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    asset_root = Path('D:/Games/Skylords Reborn/Mods/Unpack')
    candidates = sorted(asset_root.rglob('*heal_well.bmg'))
    assert candidates, 'Expected installed Heal Well asset'
    source = candidates[0]
    input_bytes = source.read_bytes()
    source_bmg = BMG().read(str(source))
    assert bu.load_bmg(bpy.context, str(source), import_animation=False,
        import_collision_shape=False, import_construction=False, import_debris=False) == {'FINISHED'}
    root = next(c for c in bpy.data.collections if MESHGRID_BLOB_KEY in c)
    source_states = state_collections(root)
    assert source_states
    states_before = {}
    for key, col in source_states.items():
        raw = original_bytes(col)
        _, _, _, _, entries = container_nodes(raw)
        states_before[key] = {name:raw[offset:offset+length] for name,offset,length in entries.values()
            if name not in {'CGeoMesh','CGeoOBBTree','CDspMeshFile','CDspJointMap','CSkSkeleton','CSkSkinInfo'}}
    result = export_building(bpy.context, folder/'heal_roundtrip.bmg', root=root, export_all_ska_actions=False)
    parsed = BMG().read(str(folder/'heal_roundtrip.bmg'))
    assert len(parsed.mesh_set_grid.cdrw_locator_list.slocators) == len(source_bmg.mesh_set_grid.cdrw_locator_list.slocators)
    assert payload_bytes(parsed.mesh_set_grid.cdrw_locator_list) == payload_bytes(source_bmg.mesh_set_grid.cdrw_locator_list)
    for old_module, new_module in zip(source_bmg.mesh_set_grid.mesh_modules,parsed.mesh_set_grid.mesh_modules):
        if old_module.has_mesh_set:
            assert [payload_bytes(t) for t in old_module.state_based_mesh_set.transitions] == [payload_bytes(t) for t in new_module.state_based_mesh_set.transitions]
    assert payload_bytes(parsed.animation_set) == payload_bytes(source_bmg.animation_set) if source_bmg.animation_set else parsed.animation_set is None
    assert payload_bytes(parsed.animation_timings) == payload_bytes(source_bmg.animation_timings) if source_bmg.animation_timings else parsed.animation_timings is None
    assert payload_bytes(parsed.collision_shape) == payload_bytes(source_bmg.collision_shape) if source_bmg.collision_shape else parsed.collision_shape is None
    for row in result['states']:
        raw = (folder/row['resource']).read_bytes()
        _, _, _, _, entries = container_nodes(raw)
        after = {name:raw[offset:offset+length] for name,offset,length in entries.values()}
        for name, data in states_before[(row['cell'],row['state'])].items():
            assert after[name] == data, name
        new_drs = DRS().read(str(folder/row['resource']))
        old_path = source_states[(row['cell'],row['state'])][SOURCE_PATH]
        old_drs = DRS().read(old_path)
        # Mesh bounds must not acquire the GameOrientation conversion on re-export.
        old_bounds = old_drs.cdsp_mesh_file.bounding_box_lower_left_corner
        new_bounds = new_drs.cdsp_mesh_file.bounding_box_lower_left_corner
        assert max(abs(getattr(old_bounds,k)-getattr(new_bounds,k)) for k in ('x','y','z')) < 1e-4, (old_bounds,new_bounds)
    assert source.read_bytes() == input_bytes
    print('REAL_BUILDING_EXPORT_PRESERVES_NODES_ANIMATION_COLLISION_LOCATORS_AND_BOUNDS_OK', len(result['states']), flush=True)
    # Imported source files are explicitly protected.
    try:
        export_building(bpy.context, source, root=root)
        raise AssertionError('Source overwrite was accepted')
    except ValueError as exc:
        assert 'outside the unpacked game files' in str(exc) and 'keep the filename' in str(exc)
    assert source.read_bytes() == input_bytes
    print('GAME_SOURCE_READ_ONLY_OK', flush=True)

    bpy.ops.wm.read_factory_settings(use_empty=True)
    animated_source = asset_root/'bf1/gfx/buildings/bandits/artillery/building_bandits_artillery.bmg'
    animated_original = BMG().read(str(animated_source))
    assert animated_original.animation_set is not None
    assert bu.load_bmg(bpy.context, str(animated_source), import_animation=True,
        import_collision_shape=True, import_s0_collision_shapes=True,
        import_construction=False, import_debris=False) == {'FINISHED'}
    animated_root = next(c for c in bpy.data.collections if MESHGRID_BLOB_KEY in c)
    editable = state_collections(animated_root)
    first_mesh = next(o for o in child(editable[(4,0)], 'Meshes_Collection').objects if o.type=='MESH')
    mask=first_mesh.vertex_groups.new(name='Artist modifier mask')
    mask.add(list(range(len(first_mesh.data.vertices))),1.0,'REPLACE')
    first_mesh.data.materials.append(first_mesh.active_material.copy())
    first_mesh.data.polygons[0].material_index = len(first_mesh.data.materials)-1
    before = (set(bpy.data.objects),set(bpy.data.meshes),set(bpy.data.collections))
    result = export_building(bpy.context, folder/'artillery.bmg', root=animated_root,
        export_all_ska_actions=True, set_model_name_prefix='model_name')
    animated = BMG().read(str(folder/'artillery.bmg'))
    assert len(animated.animation_set.mode_animation_keys) == len(animated_original.animation_set.mode_animation_keys)
    assert payload_bytes(animated.animation_timings) == payload_bytes(animated_original.animation_timings)
    assert animated.effect_set is not None
    assert payload_bytes(animated.collision_shape) == payload_bytes(animated_original.collision_shape)
    ska_files = list(folder.glob('artillery*.ska'))
    assert ska_files, 'No edited SKA actions exported'
    from sr_impex.definitions.ska_definitions import SKA
    for path in ska_files:
        assert SKA().read(str(path)).duration > 0
    for row in result['states']:
        value = DRS().read(str(folder/row['resource']))
        assert value.csk_skeleton.bone_count == 9
        assert value.csk_skin_info.vertex_count == value.cgeo_mesh.vertex_count
        assert value.collision_shape is not None
        assert any(m.revision==12 for mesh in value.cdsp_mesh_file.meshes for m in mesh.mesh_data)
        for mesh in value.cdsp_mesh_file.meshes:
            for data in mesh.mesh_data:
                if data.revision==12:
                    assert all(sum(v.raw_weights)==255 for v in data.vertices)
        assert all(len(face.indices)==3 for mesh in value.cdsp_mesh_file.meshes for face in mesh.faces)
    assert (set(bpy.data.objects),set(bpy.data.meshes),set(bpy.data.collections)) == before
    assert first_mesh.vertex_groups.get('Artist modifier mask') is not None
    print('SKINNED_BUILDING_EFFECTS_COLLISION_AND_SKA_EXPORT_OK',len(ska_files),flush=True)
    from sr_impex.blender.battleforge_preview import make_preview_scene
    render_objects = list(child(editable[(4,0)], 'Meshes_Collection').objects)
    render_objects += [o for o in animated_root.all_objects if o.type=='ARMATURE']
    preview = make_preview_scene(render_objects, name='Building export context test')
    bpy.context.window.scene = preview
    export_building(bpy.context,folder/'preview_context.bmg',root=animated_root,
        export_all_ska_actions=True,set_model_name_prefix='model_name')
    assert list(folder.glob('preview_context*.ska'))
    print('EXPORT_FROM_PREVIEW_SCENE_OK',flush=True)
    # Real edited collision exports use game-space coordinates even with the
    # legacy parent-inverse display conversion used by BMG import.
    from sr_impex.utilities.building_export import export_collision
    from mathutils import Vector
    collision_col = child(animated_root, 'CollisionShapes_Collection')
    shape_obj = next(o for o in collision_col.all_objects if o.name.startswith('CollisionCylinder'))
    source_collision = animated_original.collision_shape
    old = source_collision.cylinders[0].coord_system.position
    before_pos = Vector((old.x,old.y,old.z))
    shape_obj.location.x += .25
    bpy.context.view_layer.update()
    edited_collision = export_collision(animated_root)
    edited = edited_collision.cylinders[0].coord_system.position
    new = Vector((edited.x,edited.y,edited.z))
    assert (new-(before_pos+Vector((.25,0,0)))).length < 1e-4, (before_pos,new)
    print('EDITED_COLLISION_GAME_SPACE_OK',flush=True)
print('ALL_BUILDING_EXPORT_CHECKS_PASSED', flush=True)
