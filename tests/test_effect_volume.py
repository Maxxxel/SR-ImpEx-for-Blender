import importlib.util,struct,unittest
from pathlib import Path
spec=importlib.util.spec_from_file_location('effect_volume',Path(__file__).resolve().parents[1]/'sr_impex/utilities/effect_volume.py')
volume=importlib.util.module_from_spec(spec);spec.loader.exec_module(volume)

def dds():
    header=bytearray(128);header[:4]=b'DDS '
    for offset,value in ((4,124),(8,0x80100f),(12,2),(16,2),(20,8),(24,2),
                         (76,32),(80,0x41),(88,32),(92,255),(96,65280),(100,16711680),
                         (104,4278190080),(108,0x1008),(112,0x200000)):
        struct.pack_into('<I',header,offset,value)
    return bytes(header)+bytes((255,0,0,255))*4+bytes((0,0,255,255))*4

class VolumeTests(unittest.TestCase):
    def test_slices_preserve_pixels_and_clear_volume_metadata(self):
        source=dds();slices,indices,depth=volume.split_volume(source)
        self.assertEqual(indices,[0,1]);self.assertEqual(depth,2)
        self.assertEqual(slices[0][128:],bytes((255,0,0,255))*4)
        self.assertEqual(slices[1][128:],bytes((0,0,255,255))*4)
        self.assertEqual(struct.unpack_from('<I',slices[0],24)[0],0)
        self.assertEqual(struct.unpack_from('<I',source,24)[0],2)
        self.assertEqual(struct.unpack_from('<I',slices[0],112)[0],0)

    def test_trilinear_depth_coordinates_and_clamp(self):
        self.assertEqual(volume.volume_coordinate(.25,[0,1],2),(0,1,0.))
        self.assertEqual(volume.volume_coordinate(.5,[0,1],2),(0,1,.5))
        self.assertEqual(volume.volume_coordinate(2.,[0,1],2),(0,1,1.))

    def test_invalid_and_truncated_volumes(self):
        with self.assertRaises(ValueError):volume.split_volume(b'not a dds')
        with self.assertRaisesRegex(ValueError,'Truncated'):volume.split_volume(dds()[:-1])
        with self.assertRaisesRegex(ValueError,'budget'):volume.split_volume(dds(),max_texels=4)

if __name__=='__main__':unittest.main()
