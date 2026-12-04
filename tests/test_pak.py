"""Native PAK bytes, path layout, resource completeness and atomic replacement."""
import importlib
from pathlib import Path
import struct,tempfile,unittest,zlib
from unittest.mock import patch
from test_bms import ROOT

pak=importlib.import_module('sr_impex.utilities.pak')


class PakTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)

    def put(self,name,data):
        path=self.root/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(data);return path

    def test_native_header_directory_and_raw_members(self):
        first=self.put('model.drs',b'DRS DATA');second=self.put('map.dds',b'DDS DATA')
        target=self.root/'model.pak'
        result=pak.write_pak(target,[('bf1/gfx/objects/model.drs',first),('bf1/gfx/objects/map.dds',second)])
        raw=target.read_bytes();magic,offset,length,compressed=struct.unpack_from('<4I',raw)
        self.assertEqual(magic,0x014b4150)
        self.assertEqual(offset,16+len(b'DRS DATA')+len(b'DDS DATA'))
        directory=zlib.decompress(raw[offset:offset+compressed])
        self.assertEqual(len(directory),length);self.assertEqual(struct.unpack_from('<I',directory)[0],2)
        position=4;found={}
        for _ in range(2):
            size=struct.unpack_from('<I',directory,position)[0];position+=4
            name=directory[position:position+size];position+=size
            start,end=struct.unpack_from('<II',directory,position);position+=8
            self.assertNotIn(b'/',name);self.assertNotIn(b'\x00',name)
            found[name]=raw[start:end]
        self.assertEqual(position,len(directory))
        self.assertEqual(found[b'bf1\\gfx\\objects\\model.drs'],b'DRS DATA')
        self.assertEqual(found[b'bf1\\gfx\\objects\\map.dds'],b'DDS DATA')
        self.assertEqual(result['files'],2)

    def test_model_resources_and_global_additional_files_are_mapped(self):
        stage=self.root/'stage'
        self.put('stage/model.bmg',b'BMG');self.put('stage/meshes/debris.drs',b'DEBRIS')
        self.put('stage/AdditionalFiles/bf1/gfx/effects/custom.fxb',b'FX')
        self.put('stage/model.assets.json',b'{}')
        members=dict(pak.package_members(stage,'bf1/gfx/buildings/custom/model'))
        self.assertEqual(set(members),{'bf1/gfx/buildings/custom/model/model.bmg',
            'bf1/gfx/buildings/custom/model/meshes/debris.drs','bf1/gfx/effects/custom.fxb'})

    def test_duplicate_identical_paths_are_shared_and_conflicts_are_rejected(self):
        first=self.put('a',b'SAME');second=self.put('b',b'SAME')
        target=self.root/'model.pak'
        self.assertEqual(pak.write_pak(target,[('BF1/Model.drs',first),('bf1\\model.drs',second)])['files'],1)
        before=target.read_bytes();second.write_bytes(b'DIFFERENT')
        with self.assertRaisesRegex(ValueError,'different resources'):
            pak.write_pak(target,[('bf1/model.drs',first),('bf1/model.drs',second)])
        self.assertEqual(target.read_bytes(),before)

    def test_invalid_paths_and_overwriting_sources_are_rejected(self):
        source=self.put('source.pak',b'original')
        for name in ('../outside.drs','C:/outside.drs','/outside.drs','bf1/a/../b.drs','bf1/\x00file'):
            with self.assertRaises(ValueError):pak.write_pak(self.root/'new.pak',[(name,source)])
        with self.assertRaises(ValueError):pak.write_pak(source,[('bf1/source',source)])
        self.assertEqual(source.read_bytes(),b'original')

    def test_failed_write_preserves_previous_archive_and_removes_temporary_file(self):
        source=self.put('source',b'DATA');target=self.put('existing.pak',b'previous')
        with patch.object(pak.zlib,'compress',side_effect=ValueError('conversion failed')):
            with self.assertRaises(ValueError):pak.write_pak(target,[('bf1/data',source)])
        self.assertEqual(target.read_bytes(),b'previous')
        self.assertFalse(list(self.root.glob('existing.pak.*.tmp')))

    def test_latin1_paths_remain_latin1_without_unicode_case_expansion(self):
        source=self.put('source',b'DATA');target=self.root/'model.pak'
        pak.write_pak(target,[('bf1/große.drs',source)])
        self.assertEqual(pak.pak_entries(target)[0].name,'bf1\\große.drs')

    def test_32_bit_file_size_limit_is_checked_before_writing(self):
        source=self.put('source',b'DATA');target=self.put('existing.pak',b'previous')
        with patch.object(pak,'UINT32_MAX',18):
            with self.assertRaisesRegex(ValueError,'32-bit'):pak.write_pak(target,[('bf1/data',source)])
        self.assertEqual(target.read_bytes(),b'previous')


if __name__=='__main__':unittest.main()
