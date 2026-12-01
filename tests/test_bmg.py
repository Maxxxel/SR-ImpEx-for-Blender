"""BMG engine layout, placement and edited-container preservation regressions."""
import ast
import __future__
import importlib
from io import BytesIO
import json
import math
from pathlib import Path
import struct
import tempfile
import unittest
from test_bms import grid, containers, ROOT

collision = importlib.import_module('sr_impex.definitions.collision_definitions')


def dump(value):
    stream = BytesIO(); value.write(stream); return stream.getvalue()


def sample_grid():
    value = grid.MeshSetGrid(grid_width=1, grid_height=1, module_distance=3.5,
        grid_rotation=-90, is_center_pivoted=0, name='building', uuid='ABC',
        ground_decal='ground.drs', effect_gen_debris='debris.xml', uk_string1='collapse.xml')
    value.mesh_modules = [grid.MeshGridModule() for _ in range(9)]
    value.mesh_modules[0] = grid.MeshGridModule(rotation=65535, has_mesh_set=2,
        state_based_mesh_set=grid.StateBasedMeshSet(mesh_states=[
            grid.SMeshState(state_num=0, has_files=1, drs_file='intact.drs')]))
    return value


def package(value, unknown=True):
    raw = dump(value)
    payloads = [(154295579, b'MeshSetGrid', raw)]
    if unknown: payloads.append((1234567, b'FutureNode', b'UNCHANGED PAYLOAD'))
    count = len(payloads) + 1
    table = 20 + sum(len(p) for _, _, p in payloads)
    result = bytearray(struct.pack('<i4I', -981667554, 1, table, table + count*32, count))
    for _, _, data in payloads: result.extend(data)
    result.extend(bytes(range(16)) + struct.pack('<i3I', -1, 1, count-1, 77))
    offset = 20
    for index, (kind, _, data) in enumerate(payloads, 1):
        result.extend(struct.pack('<4I', kind, index, offset, len(data)) + bytes(range(16)))
        offset += len(data)
    # Both strings are length-prefixed, including the root's normally empty key.
    key = b'root metadata key'
    result.extend(struct.pack('<2I', 0, len(key)) + key + struct.pack('<I', 9) + b'root node')
    for index, (_, name, _) in enumerate(payloads, 1):
        description = b'preserved authoring text'
        result.extend(struct.pack('<2I', index, len(name)) + name
                      + struct.pack('<I', len(description)) + description)
    return bytes(result) + b'TRAILING DATA'


class GridTests(unittest.TestCase):
    def test_layout_presence_rotation_and_size(self):
        value = sample_grid(); raw = dump(value)
        stream = BytesIO(raw + b'NEXT'); parsed = grid.MeshSetGrid().read(stream)
        self.assertEqual(stream.read(), b'NEXT')
        self.assertEqual(dump(parsed), raw)
        self.assertEqual(parsed.size(), len(raw))
        self.assertEqual(parsed.mesh_modules[0].rotation, 65535)
        self.assertEqual(parsed.mesh_modules[0].has_mesh_set, 2)
        self.assertEqual(parsed.grid_rotation, -90)
        self.assertEqual(parsed.destruction_effect, 'collapse.xml')
        self.assertEqual(parsed.debris_effect, 'debris.xml')

    def test_engine_placement_and_pivot_paths(self):
        value = sample_grid()
        self.assertEqual(value.cell_placement(0)['translation'], (-3.5, 0., -3.5))
        self.assertEqual(value.cell_placement(4)['translation'], (0., 0., 0.))
        self.assertEqual(value.cell_placement(8)['translation'], (3.5, 0., 3.5))
        self.assertEqual(value.cell_placement(0)['rotation_degrees'], 65535)
        value.is_center_pivoted = 2
        self.assertEqual(value.cell_placement(0), {'translation': (0.,0.,0.),
            'rotation_degrees': 0, 'effect_offset': (-3.5,0.,-3.5)})

    def test_edited_unicode_lengths_and_empty_locators(self):
        value = grid.MeshSetGrid().read(BytesIO(dump(sample_grid())))
        value.name = 'größeres Gebäude'; value.uuid = ''; value.debris_effect = ''
        value.destruction_effect = 'größer.xml'
        raw = dump(value); parsed = grid.MeshSetGrid().read(BytesIO(raw))
        self.assertEqual(parsed.name, value.name)
        self.assertEqual(parsed.destruction_effect, value.destruction_effect)
        self.assertEqual(value.size(), len(raw))
        self.assertEqual(parsed.cdrw_locator_list.slocators, [])

    def test_grid_rejects_unsupported_and_unsafe_layouts_before_write(self):
        for field, val in [('revision',4), ('grid_width',128), ('grid_height',2),
                           ('mesh_modules',[]), ('cdrw_locator_list',None)]:
            value = sample_grid(); setattr(value, field, val)
            output = BytesIO()
            with self.assertRaises(ValueError): value.write(output)
            self.assertEqual(output.getvalue(), b'')
        with self.assertRaises(ValueError): grid.MeshSetGrid().read(BytesIO(b'\4\0'))

    def test_reused_cell_reader_clears_old_payload(self):
        cell = sample_grid().mesh_modules[0]
        cell.read(BytesIO(b'\0\0\0'))
        self.assertIsNone(cell.state_based_mesh_set)
        cell.has_mesh_set = 1
        with self.assertRaises(ValueError): cell.size()

    def test_text_nul_preservation(self):
        value = grid.MeshSetGrid(grid_width=0, grid_height=0, mesh_modules=[grid.MeshGridModule()])
        raw = dump(value)
        # First string starts at byte 4: replace empty name with NUL-terminated bytes.
        raw = raw[:4] + struct.pack('<I', 5) + b'name\0' + raw[8:]
        parsed = grid.MeshSetGrid().read(BytesIO(raw))
        self.assertEqual(parsed.name, 'name')
        self.assertEqual(dump(parsed), raw)


class ContainerTests(unittest.TestCase):
    def test_unknown_nodes_offsets_metadata_and_repeated_edits(self):
        source = package(sample_grid())
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/'test.bmg'; path.write_bytes(source)
            value = containers.BMG().read(path)
            self.assertEqual(value.to_bytes(), source)
            value.mesh_set_grid.name = 'a much longer edited name'
            edited = value.to_bytes()
            self.assertEqual(value.to_bytes(), edited)
            old_table = struct.unpack_from('<I', source, 8)[0]
            new_table, hierarchy = struct.unpack_from('<2I', edited, 8)
            self.assertEqual(edited[new_table:new_table+32], source[old_table:old_table+32])
            old_unknown = struct.unpack_from('<2I', source, old_table+72)
            offset, length = struct.unpack_from('<2I', edited, new_table+72)
            self.assertEqual(edited[offset:offset+length], source[old_unknown[0]:sum(old_unknown)])
            self.assertEqual(edited[hierarchy:], source[old_table+96:])
            path.write_bytes(edited); reread = containers.BMG().read(path)
            self.assertEqual(reread.mesh_set_grid.name, 'a much longer edited name')
            self.assertEqual(reread.to_bytes(), edited)
            # Reusing the instance must not append stale nodes.
            reread.read(path); self.assertEqual(len(reread.node_informations), 3)

    def test_fresh_building_collision_links_and_repeated_save(self):
        value = containers.BMG(model_type='StaticBuildingCollision')
        value.push_node_infos('MeshSetGrid', sample_grid())
        value.push_node_infos('collisionShape', collision.CollisionShape())
        raw = value.to_bytes(); self.assertEqual(value.to_bytes(), raw)
        self.assertTrue(value.is_collision_primitive_child(3))
        self.assertEqual(value.node_informations[0].node_information_count, 2)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/'fresh.bmg'; value.save(path); value.save(path)
            self.assertEqual(path.read_bytes(), raw)
            parsed = containers.BMG().read(path)
            self.assertEqual(parsed.to_bytes(), raw)
            self.assertTrue(parsed.is_collision_primitive_child(3))

    def test_missing_payload_does_not_truncate_destination(self):
        value = containers.BMG(model_type='StaticBuildingCollision')
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/'existing.bmg'; path.write_bytes(b'KEEP')
            with self.assertRaisesRegex(ValueError, 'Missing BMG payload'): value.save(path)
            self.assertEqual(path.read_bytes(), b'KEEP')

    def test_invalid_hierarchy_reference(self):
        source = bytearray(package(sample_grid(), False))
        hierarchy = struct.unpack_from('<I', source, 12)[0]
        struct.pack_into('<I', source, hierarchy+12+len(b'root metadata key')+9, 100)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/'bad.bmg'; path.write_bytes(source)
            with self.assertRaisesRegex(ValueError, 'invalid node-info'): containers.BMG().read(path)


class MetadataTests(unittest.TestCase):
    def test_collection_snapshot_and_editor_keep_imported_metadata(self):
        def functions(relative, names, scope):
            tree = ast.parse((ROOT/relative).read_text(encoding='utf8'))
            selected = ast.Module(body=[n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in names], type_ignores=[])
            exec(compile(selected, relative, 'exec', flags=__future__.annotations.compiler_flag), scope)
        scope = {'BytesIO':BytesIO, 'json':json, 'MESHGRID_BLOB_KEY':'grid'}
        functions('sr_impex/utilities/bmg_utility.py', {'persist_meshgrid_blob_on_collection'}, scope)
        collection = {}; value = containers.BMG(); value.mesh_set_grid = sample_grid()
        scope['persist_meshgrid_blob_on_collection'](collection, value)
        blob = json.loads(collection['grid'])
        self.assertEqual(bytes.fromhex(blob['source_grid_payload_hex']), dump(value.mesh_set_grid))
        scope.update({'math':math, 'MESHGRID_FIXED_CELL_SIZE':2., '_sanitize_grid_axis':lambda x:max(0,min(x,127))})
        functions('sr_impex/blender/editors/bmg_state_editor.py', {'_normalize_meshgrid_blob',
            '_coerce_square_grid_axes', '_safe_float', '_safe_center_pivoted', '_build_default_cells'}, scope)
        normalized = scope['_normalize_meshgrid_blob'](blob)
        self.assertEqual(normalized['module_distance'], 3.5)
        self.assertEqual(normalized['cells'][0]['rotation'], 65535)
        self.assertEqual(normalized['cells'][0]['has_mesh_set'], 2)
        self.assertEqual(normalized['uuid'], 'ABC')
        self.assertEqual(normalized['destruction_effect'], 'collapse.xml')
        self.assertIn('source_grid_payload_hex', normalized)


if __name__ == '__main__': unittest.main()
