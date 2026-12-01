"""Portable packages override stock only within their own model context."""
import importlib.util
from pathlib import Path
import sys,tempfile,unittest,shutil
spec=importlib.util.spec_from_file_location('portable_assets',Path(__file__).resolve().parents[1]/'sr_impex/utilities/effect_assets.py')
assets=importlib.util.module_from_spec(spec);sys.modules[spec.name]=assets;spec.loader.exec_module(assets)


class PortableAssets(unittest.TestCase):
    def test_relocation_precedence_transitive_and_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp);game=base/'game';work=base/'work'
            def put(path,raw):path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(raw);return path
            stock=put(game/'Mods/Unpack/bf1/effects/fire.fxb',b'stock')
            put(game/'Mods/Unpack/bf1/effects/stock.fxb',b'fallback')
            model=put(work/'model.drs',b'model')
            put(work/'AdditionalFiles/bf1/effects/fire.fxb',b'custom')
            put(work/'AdditionalFiles/bf1/effects/textures/fire.dds',b'custom texture')
            relocated=base/'export';shutil.move(str(work),str(relocated));model=relocated/model.name
            library=assets.EffectLibrary(game,use_paks=False,cache_dir=False,package_source=model)
            effect=library.resolve('bf1/effects/fire.fxb')
            self.assertEqual(effect.read(),b'custom')
            self.assertEqual(library.resolve('textures/fire.dds',effect).read(),b'custom texture')
            self.assertEqual(library.resolve('stock.fxb',model).read(),b'fallback')
            self.assertEqual(library.resolve('fire.fxb',model).read(),b'custom')
            self.assertEqual(assets.EffectLibrary(game,use_paks=False,cache_dir=False).resolve('fire.fxb').source,stock)
            self.assertEqual(next(a for a in library.effects() if a.name.endswith('/fire.fxb')).read(),b'custom')
            with self.assertRaisesRegex(FileNotFoundError,'missing.fxb.*AdditionalFiles'):
                library.resolve('missing.fxb',model)
            self.assertEqual(stock.read_bytes(),b'stock')

    def test_ambiguous_short_name_is_never_guessed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);model=root/'m.drs';model.write_bytes(b'm')
            for name in ('a','b'):
                p=root/'AdditionalFiles/bf1'/name/'same.dds';p.parent.mkdir(parents=True);p.write_bytes(name.encode())
            library=assets.EffectLibrary(use_paks=False,cache_dir=False,package_source=model)
            with self.assertRaisesRegex(ValueError,'Ambiguous'):library.resolve('same.dds',model)
            self.assertEqual(library.resolve('bf1/a/same.dds').read(),b'a')
