"""BMS stream, state/transition and edited-container boundary regressions."""
import importlib
import ast
import __future__
import os
from io import BytesIO
from pathlib import Path
import struct
import sys
import tempfile
import types
import unittest

ROOT = Path(__file__).resolve().parents[1]
for name in ('sr_impex', 'sr_impex.definitions', 'sr_impex.core'):
    if name not in sys.modules:
        package = types.ModuleType(name)
        package.__path__ = [str(ROOT / name.replace('.', '/'))]
        sys.modules[name] = package
if 'mathutils' not in sys.modules:
    sys.modules['mathutils'] = types.ModuleType('mathutils')
for name in ('Vector', 'Matrix', 'Quaternion'):
    if not hasattr(sys.modules['mathutils'], name):
        setattr(sys.modules['mathutils'], name, tuple)
grid = importlib.import_module('sr_impex.definitions.grid_definitions')
containers = importlib.import_module('sr_impex.definitions.bmg_definitions')
container_tools = importlib.import_module('sr_impex.utilities.resource_container')
resource_editing = importlib.import_module('sr_impex.utilities.resource_editing')


def text(raw):
    return struct.pack('<I', len(raw)) + raw


def fixture():
    return (struct.pack('<HII', 1, 11, 2)
        + struct.pack('<IH', 2, 1) + text(b'state_fx.fxb\0') + text(b'damaged.drs\0\0')
        + struct.pack('<IH', 0, 1) + text(b'') + text(b'intact.drs')
        + struct.pack('<II', 1, 3) + text(b'destruction.xml\0'))


class StateMeshTests(unittest.TestCase):
    def test_opaque_locator_is_preserved_and_unsafe_hierarchy_is_rejected(self):
        base=containers.BMS(state_based_mesh_set=grid.StateBasedMeshSet()).to_bytes()
        payload=b'\x01\x00\x00\x00opaque-test'
        source=container_tools.edit_optional_nodes(base,{'CGdLocatorList':payload,'FxMaster':b'opaque-fx'},set())
        root={'_bmg_source_container':container_tools.snapshot(source)}
        result=resource_editing.preserve_opaque_nodes(base,root)
        entries=container_tools.container_nodes(result)[-1]
        _,offset,size=next(entry for entry in entries.values() if entry[0]=='CGdLocatorList')
        self.assertEqual(result[offset:offset+size],payload)
        _,offset,size=next(entry for entry in entries.values() if entry[0]=='FxMaster')
        self.assertEqual(result[offset:offset+size],b'opaque-fx')
        table,_,_,_,entries=container_tools.container_nodes(source)
        index=next(i for i,entry in entries.items() if entry[0]=='CGdLocatorList')
        unsafe=bytearray(source);struct.pack_into('<i',unsafe,table+index*32+28,1)
        with self.assertRaisesRegex(ValueError,'hierarchy'):
            resource_editing.preserve_opaque_nodes(base,{'_bmg_source_container':container_tools.snapshot(unsafe)})

    def test_layout_aliases_and_unordered_state_ids(self):
        raw = fixture()
        stream = BytesIO(raw + b'NEXT')
        value = grid.StateBasedMeshSet().read(stream)
        self.assertEqual(stream.read(), b'NEXT')
        self.assertEqual(value.stream_revision, 1)
        self.assertEqual(value.mesh_set_type, 11)
        self.assertEqual(value.mesh_states[0].state_id, 2)
        self.assertEqual(value.mesh_states[0].fx_file, 'state_fx.fxb')
        self.assertEqual(value.mesh_states[0].resource_file, 'damaged.drs')
        self.assertEqual(value.transitions[0].target_state, 3)
        self.assertEqual(value.transitions[0].fx_file, 'destruction.xml')
        self.assertIs(grid.DestructionState, grid.StateTransition)
        output = BytesIO();value.write(output)
        self.assertEqual(output.getvalue(), raw)
        self.assertEqual(value.size(), len(raw))

    def test_edited_names_and_counts_ignore_stale_lengths(self):
        value = grid.StateBasedMeshSet().read(BytesIO(fixture()))
        value.mesh_states[0].fx_file = 'größer.fxb'
        value.mesh_states[0].resource_file = 'längere_datei.drs'
        value.mesh_states.append(grid.SMeshState(state_num=0x89abcdef, has_files=0))
        value.transitions.append(grid.StateTransition(state_num=4, file_name='größer.xml'))
        expected = value.size()
        output = BytesIO();value.write(output)
        self.assertEqual(len(output.getvalue()), expected)
        parsed = grid.StateBasedMeshSet().read(BytesIO(output.getvalue()))
        self.assertEqual(parsed.num_mesh_states, 3)
        self.assertEqual(parsed.num_destruction_states, 2)
        self.assertEqual(parsed.mesh_states[0].fx_file, 'größer.fxb')
        self.assertEqual(parsed.mesh_states[2].state_id, 0x89abcdef)
        self.assertEqual(parsed.transitions[1].fx_file, 'größer.xml')

    def test_record_revision_is_not_a_presence_boolean(self):
        value = grid.SMeshState()
        for revision in (0, 2, 65535):
            raw = struct.pack('<IH', 7, revision)
            stream = BytesIO(raw + b'NEXT')
            value.read(stream)
            self.assertEqual(stream.read(), b'NEXT')
            self.assertEqual(value.version, revision)
            self.assertEqual((value.fx_file, value.resource_file), ('', ''))
            output = BytesIO();value.write(output)
            self.assertEqual(output.getvalue(), raw)
            self.assertEqual(value.size(), 6)

    def test_unknown_stream_revision_fails_without_partial_export(self):
        value = grid.StateBasedMeshSet(version=2)
        with self.assertRaisesRegex(ValueError, 'Unsupported StateBasedMeshSet'):
            value.read(BytesIO(struct.pack('<H', 2)))
        output = BytesIO()
        with self.assertRaisesRegex(ValueError, 'Unsupported StateBasedMeshSet'):
            value.write(output)
        self.assertEqual(output.getvalue(), b'')
        with self.assertRaisesRegex(ValueError, 'Unsupported StateBasedMeshSet'):
            value.size()

    def test_truncated_string_is_rejected(self):
        with self.assertRaises(EOFError):
            grid.SMeshState().read(BytesIO(struct.pack('<IHI', 0, 1, 40) + b'short'))


class BMSContainerTests(unittest.TestCase):
    def test_new_container_load_edit_grow_save_and_read_again(self):
        original = containers.BMS(state_based_mesh_set=grid.StateBasedMeshSet().read(BytesIO(fixture())))
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'source.bms'
            original.save(path)
            source = path.read_bytes()
            loaded = containers.BMS().read(path)
            self.assertEqual(loaded.to_bytes(), source)
            self.assertEqual(loaded.nodes[1].name, 'StateBasedMeshSet')
            self.assertEqual(loaded.state_based_mesh_set_node.node_name, 'StateBasedMeshSet')
            loaded.state_based_mesh_set.mesh_states[0].resource_file = 'a_much_longer_filename.drs'
            output = Path(directory) / 'edited.bms'
            loaded.save(output)
            parsed = containers.BMS().read(output)
            self.assertEqual(parsed.state_based_mesh_set.mesh_states[0].resource_file,
                             'a_much_longer_filename.drs')
            self.assertEqual(parsed.to_bytes(), output.read_bytes())
            self.assertEqual(path.read_bytes(), source)
            loaded.state_based_mesh_set.mesh_states[0].resource_file = 'x.drs'
            loaded.save(output)
            self.assertEqual(containers.BMS().read(output).state_based_mesh_set.mesh_states[0].resource_file, 'x.drs')

    def test_unknown_node_payload_and_metadata_survive_relocation(self):
        payload = fixture()
        unknown = b'opaque\0\xff\x13'
        table = 20 + len(payload) + len(unknown)
        hierarchy = table + 96
        raw = (struct.pack('<i4I', -981667554, 1, table, hierarchy, 3) + payload + unknown
            + bytes(16) + struct.pack('<i3I', -1, 1, 2, 0)
            + struct.pack('<4I', 120902304, 1, 20, len(payload)) + bytes(16)
            + struct.pack('<4I', 0x70000000, 2, 20+len(payload), len(unknown)) + bytes(16)
            + struct.pack('<3I', 0, 0, 9) + b'root node'
            + struct.pack('<I', 1) + text(b'StateBasedMeshSet') + bytes(4)
            + struct.pack('<I', 2) + text(b'UnknownTest') + bytes(4))
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'source.bms';path.write_bytes(raw)
            loaded = containers.BMS().read(path)
            self.assertEqual(loaded.to_bytes(), raw)
            loaded.state_based_mesh_set.transitions[0].fx_file = 'a_longer_destruction_effect.xml'
            output = Path(directory) / 'edited.bms';loaded.save(output)
            edited = containers.BMS().read(output)
            info = edited.node_informations[2]
            self.assertEqual(info.node_name, 'UnknownTest')
            self.assertEqual(output.read_bytes()[info.offset:info.offset+info.node_size], unknown)
            self.assertEqual(edited.to_bytes(), output.read_bytes())

    def test_reusing_container_does_not_accumulate_nodes(self):
        value = containers.BMS(state_based_mesh_set=grid.StateBasedMeshSet())
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'empty.bms';value.save(path)
            value.read(path);value.read(path)
            self.assertEqual(len(value.nodes), 2)
            self.assertEqual(len(value.node_informations), 2)
            self.assertEqual(value.state_based_mesh_set.mesh_states, [])

    def test_legacy_string_overlap_preserves_original_and_normalizes_on_edit(self):
        payload = struct.pack('<HIIII', 1, 11, 0, 1, 3) + text(b'x\0\0\0\0')
        value = containers.BMS(state_based_mesh_set=grid.StateBasedMeshSet().read(BytesIO(payload)))
        canonical = value.to_bytes()
        table, hierarchy = struct.unpack_from('<2I', canonical, 8)
        raw = bytearray(canonical[:table-4] + canonical[table:])
        raw[8:16] = struct.pack('<2I', table-4, hierarchy-4)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'legacy.bms';path.write_bytes(raw)
            loaded = containers.BMS().read(path)
            self.assertEqual(loaded.to_bytes(), bytes(raw))
            loaded.state_based_mesh_set.transitions[0].fx_file = 'longer.xml'
            output = Path(directory) / 'edited.bms';loaded.save(output)
            parsed = containers.BMS().read(output)
            self.assertEqual(parsed.state_based_mesh_set.transitions[0].fx_file, 'longer.xml')
            info = parsed.state_based_mesh_set_node
            self.assertLessEqual(info.offset + info.node_size, parsed.node_information_offset)


class BMSInitialStateImportTests(unittest.TestCase):
    def test_static_and_animated_helpers_select_state_zero_by_id(self):
        source = ROOT / 'sr_impex/utilities/drs_utility.py'
        tree = ast.parse(source.read_text(encoding='utf8'))
        names = {'load_static_bms_module', 'load_animated_bms_module'}
        functions = ast.Module(body=[node for node in tree.body
            if isinstance(node, ast.FunctionDef) and node.name in names], type_ignores=[])
        value = containers.BMS(state_based_mesh_set=grid.StateBasedMeshSet(mesh_states=[
            grid.SMeshState(state_num=2, has_files=1, drs_file='damaged.drs'),
            grid.SMeshState(state_num=0, has_files=1, drs_file='intact.drs')]))
        reads = []
        class FakeDRS:
            animation_set = None
            def read(self, path):
                reads.append(path)
                return self
        collection = types.SimpleNamespace(objects=types.SimpleNamespace(link=lambda obj: None))
        class FakeMesh(dict):name='module'
        namespace = {'BMS': lambda: types.SimpleNamespace(read=lambda path: value), 'DRS': FakeDRS,
            'os': os, 'import_file':lambda directory,name:os.path.join(directory,name),
            'logger': types.SimpleNamespace(log=lambda *args: None),
            'find_or_create_collection': lambda *args: collection,
            'create_mesh_object': lambda *args: (FakeMesh(), None),
            'setup_armature': lambda *args: (None, []), 'setup_material_parameters': lambda *args: None}
        exec(compile(functions, str(source), 'exec', flags=__future__.annotations.compiler_flag), namespace)
        namespace['load_static_bms_module']('test.bms', 'assets', collection)
        namespace['load_animated_bms_module']('test.bms', 'assets', collection, False)
        self.assertEqual(reads, [os.path.join('assets', 'intact.drs')] * 2)
        value.state_based_mesh_set.mesh_states[1].resource_file = ''
        reads.clear()
        namespace['load_static_bms_module']('test.bms', 'assets', collection)
        namespace['load_animated_bms_module']('test.bms', 'assets', collection, False)
        self.assertEqual(reads, [])


if __name__ == '__main__':
    unittest.main()
