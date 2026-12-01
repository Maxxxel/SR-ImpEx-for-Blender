"""Building layout edits and opaque container preservation outside Blender."""
import importlib
from io import BytesIO
import struct
import unittest
from test_bmg import sample_grid, package, dump
from test_bms import containers, grid

layout = importlib.import_module('sr_impex.utilities.building_layout')
resource = importlib.import_module('sr_impex.utilities.resource_container')


class BuildingLayoutTests(unittest.TestCase):
    def test_blob_reconstruction_preserves_states_transitions_and_locators(self):
        original = sample_grid()
        original.mesh_modules[0].state_based_mesh_set.mesh_states.append(grid.SMeshState(state_num=91, has_files=7))
        original.mesh_modules[0].state_based_mesh_set.transitions = [grid.StateTransition(state_num=3, file_name='collapse.xml')]
        value = layout.grid_from_blob({'source_grid_payload_hex': dump(original).hex(), 'name': 'edited',
            'module_distance': 4.5, 'cells': [{'index': 0, 'rotation': 45, 'has_mesh_set': 2}]})
        self.assertEqual(value.name, 'edited')
        self.assertEqual(value.module_distance, 4.5)
        self.assertEqual(value.mesh_modules[0].rotation, 45)
        self.assertEqual(value.mesh_modules[0].has_mesh_set, 2)
        self.assertEqual(value.mesh_modules[0].state_based_mesh_set.mesh_states[1].version, 7)
        self.assertEqual(value.mesh_modules[0].state_based_mesh_set.transitions[0].fx_file, 'collapse.xml')
        self.assertEqual(dump(value.cdrw_locator_list), dump(original.cdrw_locator_list))

    def test_grid_resize_keeps_cell_coordinates_and_rejects_data_loss(self):
        original = sample_grid()
        value = layout.grid_from_blob({'source_grid_payload_hex': dump(original).hex(), 'rows': 2, 'columns': 2})
        self.assertTrue(value.mesh_modules[6].has_mesh_set)  # (-1, -1) in a 5x5 grid
        self.assertEqual(sum(bool(m.has_mesh_set) for m in value.mesh_modules), 1)
        with self.assertRaisesRegex(ValueError, 'discard'):
            layout.grid_from_blob({'source_grid_payload_hex': dump(original).hex(), 'rows': 0, 'columns': 0})

    def test_invalid_layout_values_are_rejected(self):
        for update in ({'rows':2,'columns':1}, {'rows':128,'columns':128},
                       {'module_distance':float('nan')}, {'module_distance':0},
                       {'orientation':99999}, {'cells':[{'index':-1}]},
                       {'cells':[{'index':0,'rotation':-1}]},
                       {'cells':[{'index':0},{'index':0}]}):
            with self.subTest(update=update), self.assertRaises(ValueError):
                layout.grid_from_blob(update)

    def test_container_resize_retains_unknown_bytes_metadata_and_links(self):
        source = package(sample_grid())
        _, _, _, _, entries = resource.container_nodes(source)
        index = next(i for i,v in entries.items() if v[0]=='MeshSetGrid')
        original = sample_grid(); original.name = 'A much longer building resource name'
        result = resource.replace_payloads(source, {index:dump(original)})
        parsed = containers.BMG().read_bytes(result)
        self.assertEqual(parsed.mesh_set_grid.name, original.name)
        self.assertTrue(result.endswith(b'TRAILING DATA'))
        self.assertIn(b'UNCHANGED PAYLOAD', result)
        self.assertEqual(parsed.to_bytes(), result)
        self.assertEqual(resource.replace_payloads(source, {}), source)
        table,_,_,_,_ = resource.container_nodes(result)
        old_table = struct.unpack_from('<I',source,8)[0]
        self.assertEqual(result[table:table+32],source[old_table:old_table+32])
        self.assertEqual(result[table+48:table+64],source[old_table+48:old_table+64])

    def test_overlap_and_missing_node_rejected(self):
        source = bytearray(package(sample_grid()))
        table = struct.unpack_from('<I',source,8)[0]
        with self.assertRaises(ValueError): resource.replace_payloads(source,{99:b'x'})
        struct.pack_into('<I',source,table+32+8,4)
        with self.assertRaisesRegex(ValueError,'overlap'):
            resource.replace_payloads(source,{1:b'changed'})

    def test_compressed_scene_snapshot_is_exact(self):
        source = package(sample_grid())
        self.assertEqual(resource.restore(resource.snapshot(source)),source)


if __name__ == '__main__':
    unittest.main()
