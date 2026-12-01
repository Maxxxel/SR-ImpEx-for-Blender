"""Verify preservation and edit precedence without a Blender runtime."""
import importlib.util
from pathlib import Path
import sys
import unittest

root = Path(__file__).resolve().parents[1]
bootstrap_spec = importlib.util.spec_from_file_location('mesh_metadata_test_bootstrap', root / 'tests/test_cgeomesh_validation.py')
bootstrap = importlib.util.module_from_spec(bootstrap_spec)
bootstrap_spec.loader.exec_module(bootstrap)
sys.modules['sr_impex.definitions.base_types'].Vector = list
sys.modules['sr_impex.definitions.mesh_definitions'] = bootstrap.module
helper_spec = importlib.util.spec_from_file_location('drs_material_metadata_test', root / 'sr_impex/utilities/drs_material_metadata.py')
helper = importlib.util.module_from_spec(helper_spec)
helper_spec.loader.exec_module(helper)
defs = bootstrap.module


class MaterialMetadataTests(unittest.TestCase):
    def make_imported(self):
        source = defs.BattleforgeMesh(material_parameters=-86061050)
        extra = defs.Material()
        extra.identifier = 1936745324
        extra.unknown_bytes = b'\x00\x00\x80\x41'
        source.materials.materials.append(extra)
        source.level_of_detail.length = 3
        source.level_of_detail.levels = [4, 5, 6]
        source.level_of_detail.lod_level = 6
        value = defs.Vector4(1, 2, 3, 4)
        source.flow.length = 1
        source.flow.entries = [(987, value)]
        source.refraction.length = 2
        source.refraction.entries = [(11, [1, 2, 3]), (12, [4, 5, 6])]
        source.refraction.identifier = 12
        source.refraction.rgb = [4, 5, 6]
        source.empty_string.entries = [b'first', b'\xff\x00second']
        return source

    def test_unedited_values_are_preserved(self):
        source = self.make_imported()
        flow = {'use_flow': False}
        wind = {'wind_response': 0, 'wind_height': 0}
        blob = helper.capture_metadata(source, flow, wind)
        output = defs.BattleforgeMesh(material_parameters=-86061050)
        helper.restore_metadata(output, blob, flow, wind)
        self.assertEqual(output.materials.materials[-1].unknown_bytes, b'\x00\x00\x80\x41')
        self.assertEqual(output.level_of_detail.levels, [4, 5, 6])
        self.assertEqual(output.flow.length, 1)
        self.assertEqual(output.flow.entries[0][0], 987)
        self.assertEqual(output.flow.entries[0][1].z, 3)
        self.assertEqual(output.refraction.entries, [(11, [1, 2, 3]), (12, [4, 5, 6])])
        self.assertEqual(output.empty_string.entries, [b'first', b'\xff\x00second'])

    def test_wind_and_flow_edits_take_precedence(self):
        source = self.make_imported()
        blob = helper.capture_metadata(source, {'use_flow': False}, {'wind_response': 0, 'wind_height': 0})
        output = defs.BattleforgeMesh(material_parameters=-86061050)
        for material in output.materials.materials:
            if material.identifier == 1668510776:
                material.wind_response = .05
        helper.restore_metadata(output, blob, {'use_flow': True}, {'wind_response': .05, 'wind_height': 0})
        wind = next(m for m in output.materials.materials if m.identifier == 1668510776)
        self.assertAlmostEqual(wind.wind_response, .05)
        self.assertEqual(output.flow.length, 4)
        self.assertEqual(output.materials.materials[-1].identifier, 1936745324)

    def test_invalid_blob_is_rejected(self):
        with self.assertRaises(ValueError):
            helper.restore_metadata(defs.BattleforgeMesh(), '{"version":9}', None, None)

    def test_missing_texture_slots_are_reported_without_restoring_paths(self):
        source = self.make_imported()
        source.textures.textures = [defs.Texture(identifier=123, name='source.dds'),
                                    defs.Texture(identifier=456, name='other.dds'),
                                    defs.Texture(identifier=789, name='')]
        blob = helper.capture_metadata(source, None, None)
        output = defs.BattleforgeMesh()
        output.textures.textures = [defs.Texture(identifier=123, name='exported.dds')]
        self.assertEqual(helper.missing_texture_ids(output, blob), [456])
        self.assertEqual(output.textures.textures[0].name, 'exported.dds')

    def test_older_metadata_has_no_texture_inventory(self):
        self.assertEqual(helper.missing_texture_ids(defs.BattleforgeMesh(), '{"version":1}'), [])

    def test_different_material_type_does_not_reuse_foreign_constants(self):
        source = self.make_imported()
        source.material_id = 30310
        blob = helper.capture_metadata(source, None, None)
        result = defs.BattleforgeMesh(material_parameters=-86061050, material_id=25702)
        before = list(result.materials.materials)
        self.assertFalse(helper.restore_metadata(result, blob, None, None))
        self.assertEqual(result.materials.materials, before)

    def test_refraction_edits_take_precedence(self):
        source = self.make_imported()
        blob = helper.capture_metadata(source, None, None, {'color': [0, 0, 0, 1]})
        output = defs.BattleforgeMesh(material_parameters=-86061050)
        output.refraction.length = 1
        output.refraction.rgb = [.5, .5, .5]
        helper.restore_metadata(output, blob, None, None, {'color': [.5, .5, .5, 1]})
        self.assertEqual(output.refraction.length, 1)
        self.assertEqual(output.refraction.rgb, [.5, .5, .5])

    def test_editing_one_wind_value_does_not_replace_other_clamped_value(self):
        source = self.make_imported()
        wind = next(m for m in source.materials.materials if m.identifier == 1668510776)
        wind.wind_response = .6
        blob = helper.capture_metadata(source, None, {'wind_response': .1, 'wind_height': 0})
        output = defs.BattleforgeMesh(material_parameters=-86061050)
        for material in output.materials.materials:
            if material.identifier == 1668510776:
                material.wind_response = .1
            if material.identifier == 1668510777:
                material.wind_height = 2
        helper.restore_metadata(output, blob, None, {'wind_response': .1, 'wind_height': 2})
        values = {m.identifier: m for m in output.materials.materials}
        self.assertAlmostEqual(values[1668510776].wind_response, .6)
        self.assertEqual(values[1668510777].wind_height, 2)


if __name__ == '__main__':
    unittest.main()
