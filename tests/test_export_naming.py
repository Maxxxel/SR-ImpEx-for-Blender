"""Building round trips retain references; different textures never overwrite."""
import importlib.util
from pathlib import Path
import unittest

spec=importlib.util.spec_from_file_location('export_naming_tests',
    Path(__file__).resolve().parents[1]/'sr_impex/utilities/export_naming.py')
naming=importlib.util.module_from_spec(spec);spec.loader.exec_module(naming)


class ExportNamingTests(unittest.TestCase):
    def test_imported_models_can_keep_their_filename_in_another_folder(self):
        for name in ('unit.drs', 'state.bms', 'tower.bmg'):
            source = Path('Original') / name
            message = naming.export_path_error(source, source)
            self.assertIn('folder', message)
            self.assertIn('keep the filename', message)
            self.assertIsNone(naming.export_path_error(Path('Export') / name, source))

    def test_building_protects_the_whole_source_folder(self):
        source = Path('Original/tower.bmg')
        for path in ('Original/other.bmg', 'Original/sub/tower.bmg'):
            self.assertIn('outside the original building folder', naming.export_path_error(path, source))
        self.assertIsNone(naming.export_path_error('Original/sub/tower.pak', source))
        self.assertIsNone(naming.export_path_error('Original/sub/tower.bmg'))
        self.assertIn('outside the unpacked game files', naming.export_path_error('Unpack/sub/unit.drs'))

    def test_existing_module_and_decal_names_survive(self):
        for name in ('castle_Module0_s0.drs','castle_Module0_s2.drs','castle_decal.drs'):
            self.assertEqual(naming.resource_name(name,'castle','castle','unused.drs'),name)
        self.assertEqual(naming.resource_name('meshes/castle_Module2_s0.drs','castle','new',
                                              'unused.drs'),'meshes/new_Module2_s0.drs')

    def test_new_building_references_and_invalid_paths(self):
        self.assertEqual(naming.resource_name('','','castle','castle_Module0_s0.drs'),
                         'castle_Module0_s0.drs')
        for name in ('../game.drs','C:/game.drs','/game.drs','a/../../game.drs'):
            with self.assertRaises(ValueError):naming.resource_name(name,'','castle','unused.drs')

    def test_generated_states_share_building_texture_without_zero_suffix(self):
        names=naming.ExportNames()
        self.assertEqual(names.texture('.', 'castle','_col',('pixels','shared')),'castle_col')
        self.assertEqual(names.texture('.', 'castle','_col',('pixels','shared')),'castle_col')
        self.assertEqual(names.texture('.', 'castle','_col',('pixels','different')),'castle_col_1')

    def test_source_names_and_extensions_are_preserved(self):
        names=naming.ExportNames()
        self.assertEqual(names.texture('.', 'new','_col','same','castle_col.dds'),'castle_col.dds')
        self.assertEqual(names.texture('.', 'new','_col','same','castle_col.dds'),'castle_col.dds')
        self.assertEqual(names.texture('.', 'new','_col','other','castle_col.dds'),'castle_col_1.dds')
        self.assertEqual(names.texture('.', 'new','_col','same','other_col'),'other_col')

    def test_each_export_gets_an_independent_registry(self):
        @naming.isolated_names
        def run(signature):return naming.names().texture('.', 'castle','_par',signature)
        self.assertEqual(run('first'),'castle_par')
        self.assertEqual(run('second'),'castle_par')


if __name__=='__main__':unittest.main()
