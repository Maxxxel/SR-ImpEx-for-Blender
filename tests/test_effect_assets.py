"""External assets must resolve deterministically and leave game data untouched."""
import importlib.util
from pathlib import Path
import struct
import sys
import tempfile
import unittest
import zlib
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('effect_assets', Path(__file__).resolve().parents[1]/'sr_impex/utilities/effect_assets.py')
assets = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = assets
spec.loader.exec_module(assets)


def write_pak(path, entries):
    raw = bytearray(16); directory = bytearray(struct.pack('<I',len(entries)))
    for name,data in entries.items():
        start = len(raw); raw.extend(data)
        encoded = name.encode('ascii')
        directory.extend(struct.pack('<I',len(encoded))+encoded+struct.pack('<II',start,len(raw)))
    compressed = zlib.compress(directory)
    struct.pack_into('<4I',raw,0,0x014b4150,len(raw),len(directory),len(compressed))
    path.write_bytes(raw+compressed)


class LibraryTests(unittest.TestCase):
    def test_named_dependency_cache_reuses_and_refreshes_loose_and_pak(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);source=root/'source.dds';target=root/'cache/texture.dds'
            source.write_bytes(b'first')
            asset=assets.Asset('texture.dds',source)
            self.assertEqual(asset.copy_to(target).read_bytes(),b'first')
            with patch.object(assets.Asset,'read',side_effect=AssertionError('Reread unchanged DDS')):
                asset.copy_to(target)
            source.write_bytes(b'edited texture')
            self.assertEqual(asset.copy_to(target).read_bytes(),b'edited texture')
            pak=root/'test.pak';write_pak(pak,{'texture.dds':b'archive'})
            assets.pak_entries(pak)[0].copy_to(target)
            self.assertEqual(target.read_bytes(),b'archive')
            write_pak(pak,{'texture.dds':b'updated archive'})
            assets.pak_entries(pak)[0].copy_to(target)
            self.assertEqual(target.read_bytes(),b'updated archive')
            target.unlink()
            assets.pak_entries(pak)[0].copy_to(target)
            self.assertEqual(target.read_bytes(),b'updated archive')

    def test_persistent_index_reuses_directories_and_all_pak_types(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);game=root/'game';pak=game/'base/pak';pak.mkdir(parents=True)
            path=pak/'bf1_buildings01.pak'
            write_pak(path,{'bf1/gfx/buildings/debris.drs':b'mesh'})
            loose=game/'Mods/Unpack/bf1';loose.mkdir(parents=True);(loose/'fire.fxb').write_bytes(b'fx')
            cache=root/'cache'
            first=assets.EffectLibrary(game,cache_dir=cache)
            self.assertEqual(first.resolve('debris.drs').read(),b'mesh')
            second=assets.EffectLibrary(game,cache_dir=cache)
            with patch.object(assets,'pak_entries',side_effect=AssertionError('Reparsed unchanged PAK')),patch.object(assets.os,'scandir',side_effect=AssertionError('Rescanned unchanged directory')):
                self.assertEqual(second.resolve('debris.drs').read(),b'mesh')
                self.assertEqual(second.resolve('fire.fxb').read(),b'fx')
            self.assertEqual(second.cache_stats['paks_reused'],1)
            self.assertGreater(second.cache_stats['directories_reused'],0)
            previous=second._packed
            with patch.object(assets,'pak_entries',side_effect=AssertionError('Reparsed live index')),patch.object(assets.os,'scandir',side_effect=AssertionError('Rescanned live index')):
                second.refresh();self.assertEqual(second.resolve('debris.drs').read(),b'mesh')
            self.assertIs(previous,second._packed)

    def test_changed_added_deleted_assets_and_force_refresh(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);game=root/'game';pak=game/'base/pak';pak.mkdir(parents=True)
            path=pak/'bf1_effects01.pak';write_pak(path,{'fire.fxb':b'old'})
            loose=game/'Mods/Unpack';loose.mkdir(parents=True)
            lib=assets.EffectLibrary(game,cache_dir=root/'cache')
            self.assertEqual(lib.resolve('fire.fxb').read(),b'old')
            write_pak(path,{'fire.fxb':b'changed payload','new.fxb':b'new'})
            (loose/'custom.fxb').write_bytes(b'custom');lib.refresh()
            self.assertEqual(lib.resolve('fire.fxb').read(),b'changed payload')
            self.assertEqual(lib.resolve('custom.fxb').read(),b'custom')
            path.unlink();(loose/'custom.fxb').unlink();lib.refresh()
            with self.assertRaises(FileNotFoundError):lib.resolve('new.fxb')
            with self.assertRaises(FileNotFoundError):lib.resolve('custom.fxb')
            write_pak(path,{'fire.fxb':b'restored'});lib.refresh(force=True)
            self.assertEqual(lib.resolve('fire.fxb').read(),b'restored')
            self.assertEqual(lib.cache_stats['paks_parsed'],3)

    def test_archive_directory_cache_detects_added_and_deleted_paks(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);game=root/'game';pak=game/'base/pak';pak.mkdir(parents=True)
            first=pak/'bf1_models01.pak';write_pak(first,{'first.drs':b'first'})
            lib=assets.EffectLibrary(game,cache_dir=root/'cache')
            self.assertEqual(lib.resolve('first.drs').read(),b'first')
            second=pak/'bf1_models02.pak';write_pak(second,{'second.drs':b'second'})
            lib.refresh()
            self.assertEqual(lib.resolve('second.drs').read(),b'second')
            first.unlink();lib.refresh()
            with self.assertRaises(FileNotFoundError):lib.resolve('first.drs')
            self.assertEqual(lib.resolve('second.drs').read(),b'second')

    def test_corrupt_disk_cache_recovers(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);loose=root/'assets';loose.mkdir();(loose/'fire.fxb').write_bytes(b'fx')
            lib=assets.EffectLibrary(effects_folder=loose,cache_dir=root/'cache')
            lib.effects();lib.cache_file.write_text('broken JSON')
            rebuilt=assets.EffectLibrary(effects_folder=loose,cache_dir=root/'cache')
            self.assertEqual(rebuilt.resolve('fire.fxb').read(),b'fx')

    def test_loose_override_and_ambiguous_basename(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder); game=root/'game'; loose=game/'Mods/Unpack/bf1/gfx/effects'
            loose.mkdir(parents=True); (loose/'fire.fxb').write_bytes(b'game')
            custom=root/'custom'; custom.mkdir(); (custom/'fire.fxb').write_bytes(b'custom')
            lib=assets.EffectLibrary(game,custom,use_paks=False)
            self.assertEqual(lib.resolve('fire.fxb').read(),b'custom')
            self.assertEqual(lib.resolve('bf1\\gfx\\effects\\fire.fxb').read(),b'game')
            (loose/'a').mkdir(); (loose/'b').mkdir()
            (loose/'a/fire.dds').write_bytes(b'a'); (loose/'b/fire.dds').write_bytes(b'b')
            with self.assertRaisesRegex(ValueError,'Ambiguous'):
                assets.EffectLibrary(game,use_paks=False).resolve('fire.dds')

    def test_pak_read_cache_and_no_game_mutation(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder); pak=root/'game/base/pak'; pak.mkdir(parents=True)
            path=pak/'bf1_effects01.pak'
            write_pak(path,{'bf1\\gfx\\effects\\fire.fxb':b'fx','bf1/gfx/effects/fire.dds':b'tex'})
            before=path.read_bytes()
            lib=assets.EffectLibrary(root/'game')
            found=lib.resolve('fire.fxb')
            self.assertEqual(found.read(),b'fx')
            self.assertEqual(found.materialize(root/'cache').read_bytes(),b'fx')
            self.assertEqual(path.read_bytes(),before)
            self.assertEqual(len(lib.effects()),1)

    def test_invalid_references_and_ranges(self):
        for value in ('../foo','a/../foo','C:/foo','/foo'):
            with self.assertRaises(ValueError): assets.virtual_path(value)
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'bad.pak'
            path.write_bytes(struct.pack('<4I',0x014b4150,400,4,4))
            with self.assertRaises(ValueError): assets.pak_entries(path)


if __name__ == '__main__': unittest.main()
