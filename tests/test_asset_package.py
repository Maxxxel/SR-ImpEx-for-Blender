"""Portable dependency closure, policy, XML edits and path safety."""
import json,tempfile,unittest
from pathlib import Path
from test_bms import containers,grid
from sr_impex.utilities.asset_package import AssetPackage,Reference,digest,read_references,references
from sr_impex.utilities.effect_assets import EffectLibrary
from sr_impex.utilities import destruction_xml as xml


class AssetPackageTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.game=self.root/'Game';self.source=self.game/'Mods/Unpack/bf1/gfx/buildings/test'
        self.source.mkdir(parents=True);self.stage=self.root/'Export';self.stage.mkdir()
        self.library=EffectLibrary(str(self.game),use_paks=False,cache_dir=False)
    def put(self,path,raw):path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(raw);return path
    def model(self,refs):
        value=containers.BMS(state_based_mesh_set=grid.StateBasedMeshSet(destruction_states=[grid.StateTransition(state_num=i,file_name=n) for i,n in enumerate(refs)]))
        path=self.put(self.source/'model.bms',value.to_bytes());self.put(self.stage/path.name,path.read_bytes());return path
    def package(self,path,mode='CUSTOM',overrides=()):
        graph=AssetPackage(self.stage,self.library,mode,overrides);graph.add(path.name,path);return graph,graph.finish(path.stem)
    def test_building_construction_context_resolves_duplicate_effect_mesh_basename(self):
        from sr_impex.utilities.effect_assets import Asset
        from sr_impex.definitions.locator_definitions import SLocator
        name='construction_nature_module1_s0.drs'
        correct=self.put(self.game/'Mods/Unpack/bf1/gfx/buildings/construction'/name,b'building')
        self.put(self.game/'Mods/Unpack/bf1/gfx/effects/meshes'/name,b'effect')
        graph=AssetPackage(self.stage,self.library)
        parent=Asset('bf1/gfx/buildings/nature/test/model.bmg',self.source/'model.bmg')
        reference=next(references(SLocator(class_id=2,file_name=name)))
        self.assertEqual(reference.role,'MODULE')
        result=graph._resolve(reference,parent)
        self.assertEqual(result.source,correct)
        self.assertEqual(result.read(),b'building')

    def test_local_destruction_xml_and_texture_layout(self):
        path=self.model(['damage.xml'])
        raw=b'<Effect length="5"><Static type="Texture" value="model_col.dds" /></Effect>'
        self.put(self.source/'damage.xml',raw);self.put(self.source/'model_col.dds',b'LOCAL DDS')
        graph,manifest=self.package(path)
        self.assertEqual((self.stage/'damage.xml').read_bytes(),raw)
        self.assertEqual((self.stage/'model_col.dds').read_bytes(),b'LOCAL DDS')
        self.assertFalse(manifest['missing'])
    def test_stock_global_keeps_reference_and_all_mode_bundles_it(self):
        key='bf1/gfx/effects/native.xml';path=self.model([key])
        raw=b'<Effect length="2" />';self.put(self.game/'Mods/Unpack'/key,raw)
        _,manifest=self.package(path)
        self.assertFalse((self.stage/'AdditionalFiles'/key).exists())
        self.assertTrue(any(not r['included'] for r in manifest['resources']))
        self.package(path,mode='ALL');self.assertEqual((self.stage/'AdditionalFiles'/key).read_bytes(),raw)
    def test_new_global_effect_and_recursive_custom_texture(self):
        key='bf1/gfx/effects/new.xml';path=self.model([key]);working=self.root/'Work'
        source=self.put(working/'new.xml',b'<Effect length="2"><Static type="Texture" value="textures/new.dds" /></Effect>')
        self.put(working/'textures/new.dds',b'OWNED DDS')
        _,manifest=self.package(path,overrides=[{'key':key,'source':str(source),'include':True}])
        self.assertTrue((self.stage/'AdditionalFiles'/key).is_file())
        self.assertEqual((self.stage/'AdditionalFiles/bf1/gfx/effects/textures/new.dds').read_bytes(),b'OWNED DDS')
        self.assertFalse((self.stage/'AdditionalFiles/INSTALL.txt').exists())
        self.assertNotIn('additional_files_install_root',manifest)
        self.assertTrue(all('source' not in r for r in manifest['resources']))
    def test_owned_xml_is_written_without_touching_source(self):
        path=self.model(['damage.xml']);raw=b'<Effect length="5" />';source=self.put(self.source/'damage.xml',raw)
        edited=b'<Effect length="9" />'
        self.package(path,overrides=[{'key':'damage.xml','source':str(source),'data':edited,'include':True}])
        self.assertEqual(source.read_bytes(),raw);self.assertEqual((self.stage/'damage.xml').read_bytes(),edited)
    def test_new_module_alias_follows_custom_bms_and_its_xml(self):
        path=self.model([]);working=self.root/'Work';working.mkdir()
        value=containers.BMS(state_based_mesh_set=grid.StateBasedMeshSet(destruction_states=[grid.StateTransition(file_name='damage.xml')]))
        module=self.put(working/'custom.bms',value.to_bytes());self.put(working/'damage.xml',b'<Effect length="3"/>')
        graph=AssetPackage(self.stage,self.library,overrides=[{'key':'custom.module','source':str(module),'include':True}])
        graph.add(path.name,path,[Reference('custom.module','MODULE')])
        self.assertEqual((self.stage/'custom.bms').read_bytes(),module.read_bytes())
        self.assertTrue((self.stage/'damage.xml').is_file())
    def test_none_skips_dependency_packaging(self):
        path=self.model(['missing.xml']);_,manifest=self.package(path,'NONE')
        self.assertFalse(manifest['resources']);self.assertFalse(manifest['missing'])
    def test_traversal_and_absolute_refs_reject(self):
        for name in ('../bad.xml','C:/bad.xml','/bad.xml'):
            with self.subTest(name=name):
                path=self.model([name])
                with self.assertRaises(ValueError):self.package(path)
    def test_install_path_cannot_change_reference_filename(self):
        key='bf1/gfx/effects/a.xml';path=self.model([key]);file=self.put(self.game/'Mods/Unpack'/key,b'<Effect length="1"/>')
        with self.assertRaisesRegex(ValueError,'referenced filename'):
            self.package(path,overrides=[{'key':key,'source':str(file),'include':True,'install_path':'bf1/gfx/effects/b.xml'}])
    def test_named_labels_are_not_runtime_dependencies(self):
        from sr_impex.definitions.fxb_definitions import FxMaster
        master=FxMaster(name='label.xml',setup_file_name='authoring.xml')
        self.assertEqual(list(references(master)),[])
    def test_all_fx_payloads_include_dynamic_payload_attributes(self):
        from sr_impex.definitions.fxb_definitions import Element,Billboard
        element=Element();element.billboard=Billboard(texture_one='flame')
        self.assertIn(Reference('flame.dds','TEXTURE','textures'),list(references(element)))


class DestructionXmlTests(unittest.TestCase):
    RAW=b'<?xml version="1.0"?><Effect length="5"><!--keep--><Unknown custom="stay"/><Element type="PhysicObject" name="Rock" resource="rock.drs"><Static type="Priority" value="3"/></Element><Track type="Alpha" length="5" mode="Clamp"><Entry index="0" value="1"/><Entry index="1" value="0"/></Track></Effect>'
    def test_no_edit_is_byte_identical(self):self.assertEqual(xml.update(self.RAW,(),{'length':'5'}),self.RAW)
    def test_edit_preserves_unknown_fields_and_comments(self):
        raw=xml.update(self.RAW,(),{'length':'7'})
        self.assertIn(b'<!--keep-->',raw);self.assertIn(b'custom="stay"',raw)
    def test_add_remove_piece_and_curve_key(self):
        raw=xml.add(self.RAW,(),'PIECE');self.assertEqual(len(list(xml.parse(raw).iter('Element'))),2)
        path=next(p for p,n in xml.nodes(xml.parse(raw)) if n.tag=='Track')
        raw=xml.add(raw,path,'KEY');self.assertEqual(len(list(xml.parse(raw).iter('Entry'))),3)
        raw=xml.remove(raw,path+(2,));self.assertEqual(len(list(xml.parse(raw).iter('Entry'))),2)
    def test_invalid_duration_and_order_reject(self):
        for value in ('0','-1','nan','inf'):
            with self.subTest(value=value),self.assertRaises(ValueError):xml.update(self.RAW,(),{'length':value})
    def test_piece_needs_resource_on_final_save(self):
        root=xml.parse(xml.add(self.RAW,(),'PIECE'))
        with self.assertRaisesRegex(ValueError,'model filename'):xml.validate(root,require_resources=True)


if __name__=='__main__':unittest.main()
