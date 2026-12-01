"""Engine-audited FXB material tracks must not shift the next node."""
import importlib
from pathlib import Path
import struct
import sys
import types
import unittest
from io import BytesIO

ROOT = Path(__file__).resolve().parents[1]
for name in ('sr_impex','sr_impex.definitions','sr_impex.core'):
    if name not in sys.modules:
        package=types.ModuleType(name); package.__path__=[str(ROOT/name.replace('.','/'))];sys.modules[name]=package
if 'mathutils' not in sys.modules:sys.modules['mathutils']=types.ModuleType('mathutils')
for name in ('Vector','Matrix','Quaternion'):
    if not hasattr(sys.modules['mathutils'],name):setattr(sys.modules['mathutils'],name,tuple)
fx=importlib.import_module('sr_impex.definitions.fxb_definitions')
from sr_impex.core.file_io import FileReader


class FXBTests(unittest.TestCase):
    def test_ordinary_track_versions_do_not_select_material_layout(self):
        for version in (0, 1, 2, 3, 4, 7):
            raw = struct.pack('<3If2I', 0xf876ac30, version, 5, 1., 0, 2)
            if version > 1: raw += struct.pack('<I', 1)
            if version > 3: raw += struct.pack('<I', 1)
            raw += struct.pack('<I2fI', 0xf87ef70a, .25, 3., 0xf876ac3e)
            stream = FileReader(raw+b'NEXT')
            track = fx.Track().read(stream)
            self.assertEqual(stream.read(4), b'NEXT')
            self.assertEqual(track.entries[0].data, 3.)
            self.assertEqual(track.interpolation_type, 1 if version > 1 else 0)
            self.assertEqual(track.evaluation_type, 1 if version > 3 else 0)

    def test_quaternion_euler_keys_and_payloadless_control_tag(self):
        raw = struct.pack('<3If4I', 0xf876ac30, 4, 2, 1., 0, 2, 0, 0)
        raw += struct.pack('<I4f3I', 0xf87e47a7, .5, 1., 2., 3., 0xf87e4c95, 0xf87e47c9, 0xf876ac3e)
        stream = FileReader(raw+b'NEXT')
        track = fx.Track().read(stream)
        self.assertEqual(stream.read(4), b'NEXT')
        self.assertTrue(track.quaternion_keys)
        self.assertEqual(tuple(track.entries[0].data.xyz), (1.,2.,3.))
        self.assertEqual(track.control_points, [])

    def test_master_controller_paths_and_header_revision_boundaries(self):
        def text(raw): return struct.pack('<I',len(raw))+raw
        for revision in (1, 2, 9):
            raw = struct.pack('<3I', 17, 0xf8aeade7, revision) + text(b'test')
            raw += struct.pack('<f', 2.) + text(b'') + struct.pack('<2i', 0, 0)
            if revision > 1: raw += struct.pack('<f', 3.)
            raw += text(b'controller.drs') + text(b'controller.ska')
            raw += struct.pack('<4I', 0xf8575767, 0xf8575767, 0xf876e2d0, 0xf8e2de2d)
            stream = FileReader(raw+b'NEXT'); master = fx.FxMaster().read(stream)
            self.assertEqual(stream.read(4),b'NEXT')
            self.assertEqual(master.skeleton_file, 'controller.drs')
            self.assertEqual(master.animation_file, 'controller.ska')
            self.assertEqual(master.play_length, 3. if revision > 1 else 0.)
            output = BytesIO(); master.write(output)
            self.assertEqual(output.getvalue(),raw)
            self.assertEqual(master.size(),len(raw))

    def test_ignored_material_version_words_do_not_change_layout(self):
        raw = struct.pack('<4I', 0xf84d4154, 91, 0, 0xf876e2d0)
        stream = FileReader(raw+b'NEXT'); value=fx.MaterialBlock().read(stream)
        self.assertEqual(value.version, 91)
        self.assertEqual(stream.read(4),b'NEXT')
        raw = struct.pack('<4If3I', 0xf876ac30, 9, 0, 0x63737431, 1., 0, 2, 0)
        raw += struct.pack('<I2fI', 0xf87ef70a, .5, 1., 0xf876ac3e)
        stream = FileReader(raw+b'NEXT'); value=fx.MaterialTrack().read(stream)
        self.assertEqual(value.version,9)
        self.assertEqual(stream.read(4),b'NEXT')

    def test_material_scalar_vector4_color3_boundary(self):
        for kind,width in ((0,1),(1,4),(2,3)):
            with self.subTest(kind=kind):
                raw=struct.pack('<4If3I',0xf876ac30,1,kind,0x63737431,1.,0,2,0)
                if kind==1:raw+=struct.pack('<I',19)
                header=0xf87ef70a if kind==0 else 0xf87e7ec7
                raw+=struct.pack('<If',header,.25)+struct.pack('<'+'f'*width,*range(width))
                raw+=struct.pack('<I',0xf876ac3e)
                stream=FileReader(raw+b'NEXT');track=fx.MaterialTrack().read(stream)
                self.assertEqual(stream.read(4),b'NEXT')
                self.assertEqual(track.semantic,0x63737431)
                self.assertEqual(track.entries[0].frame,.25)
                if kind==1:self.assertEqual(track.entries[0].data,(0.,1.,2.,3.));self.assertEqual(track.vector_prefix,19)

    def test_material_block_and_empty_tracks_boundary(self):
        raw=struct.pack('<4I',0xf84d4154,0,0,0xf876e2d0)
        stream=FileReader(raw+b'NEXT');value=fx.MaterialBlock().read(stream)
        self.assertEqual(value.tracks,[]);self.assertEqual(stream.read(4),b'NEXT')

    def test_light_version_then_float_range(self):
        raw=struct.pack('<IIf',0xf8716470,1,11.72)
        reader=BytesIO(raw);light=fx.Light().read(reader)
        self.assertEqual(light.version,1);self.assertAlmostEqual(light.range,11.72,places=5)
        out=BytesIO();light.write(out);self.assertEqual(out.getvalue(),raw)
        raw=struct.pack('<IIf',0xf8716470,5,9.)
        light=fx.Light().read(BytesIO(raw));self.assertEqual(light.version,5)
        self.assertEqual(light.range,9.)

    def test_corrected_dispatch_and_missing_engine_types(self):
        self.assertEqual(len(fx._element_type_map),22)
        self.assertIs(fx._element_type_map[0xf8534d4d],fx.MeshMaterial)
        self.assertIs(fx._element_type_map[0xf8414d4d],fx.AnimatedMeshMaterial)
        self.assertIs(fx._element_type_map[0xf85a7717],fx.Satellite)
        raw=struct.pack('<3I',0xf85a7717,1,5)+b'a.dds'+struct.pack('<I',100)
        value=fx.Satellite().read(BytesIO(raw));self.assertEqual(value.particle_count,100)
        raw=struct.pack('<3I',0xf8414d4d,1,5)+b'a.drs'+struct.pack('<I',5)+b'a.ska'
        value=fx.AnimatedMeshMaterial().read(BytesIO(raw));self.assertEqual(value.animation_file,'a.ska')

    def test_node_link_keeps_version_and_string_lengths(self):
        raw=struct.pack('<3I',0xf82d712e,3,3)+b'abc'+struct.pack('<I',1)+b's'+struct.pack('<I',1)+b't'+struct.pack('<6I',1,2,3,4,5,6)
        value=fx.NodeLink().read(BytesIO(raw));out=BytesIO();value.write(out)
        self.assertEqual(out.getvalue(),raw)


if __name__=='__main__':unittest.main()
