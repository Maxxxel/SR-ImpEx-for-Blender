"""Engine turbulence math and periodic atlas sampling regressions."""
import importlib
import math
import unittest
import numpy as np
from test_bms import ROOT  # Installs non-Blender package stubs for ordinary Python.
flow=importlib.import_module('sr_impex.utilities.flow_noise')


def scalar_noise(x,y,z):
    p=flow.PERMUTATION
    X,Y,Z=(math.floor(v)&255 for v in (x,y,z))
    x-=math.floor(x);y-=math.floor(y);z-=math.floor(z)
    fade=lambda t:t*t*t*(t*(t*6-15)+10)
    def grad(h,a,b,c):
        h=int(h)&15;u=a if h<8 else b;v=b if h<4 else a if h in (12,14) else c
        return (-u if h&1 else u)+(-v if h&2 else v)
    def val(dx,dy,dz):
        h=p[(p[(p[(X+dx)&255]+Y+dy)&255]+Z+dz)&255]
        return grad(h,x-dx,y-dy,z-dz)
    def lerp(a,b,t):return a+t*(b-a)
    a=lerp(lerp(val(0,0,0),val(1,0,0),fade(x)),lerp(val(0,1,0),val(1,1,0),fade(x)),fade(y))
    b=lerp(lerp(val(0,0,1),val(1,0,1),fade(x)),lerp(val(0,1,1),val(1,1,1),fade(x)),fade(y))
    return lerp(a,b,fade(z))


class EngineFlowTests(unittest.TestCase):
    def test_permutation_and_scalar_reference(self):
        self.assertEqual(sorted(flow.PERMUTATION.tolist()),list(range(256)))
        for xyz in ((0.,0.,0.),(.13,.77,1.55),(-.33,2.3,-4.7),(10.2,-9.1,3.15)):
            self.assertAlmostEqual(float(flow.perlin(*xyz)),scalar_noise(*xyz),places=5)

    def test_volume_samples_and_wrap_gutters(self):
        cube=flow.alpha_cube();atlas=flow.alpha_atlas()
        self.assertEqual(cube.shape,(32,32,32));self.assertEqual(atlas.shape,(34,1088,4))
        self.assertTrue(np.all(np.isfinite(cube)))
        self.assertGreater(float(cube.max()-cube.min()),.2)
        for z in (0,7,31):
            tile=atlas[:,z*34:(z+1)*34,0]
            np.testing.assert_array_equal(tile[1:-1,1:-1],cube[z])
            np.testing.assert_array_equal(tile[0,1:-1],cube[z,-1,:])
            np.testing.assert_array_equal(tile[-1,1:-1],cube[z,0,:])
            np.testing.assert_array_equal(tile[1:-1,0],cube[z,:,-1])
            np.testing.assert_array_equal(tile[1:-1,-1],cube[z,:,0])

    def test_packed_atlas_matches_recovered_math(self):
        from PIL import Image
        path=ROOT/'sr_impex/resources/flow_turbulence.png'
        data=np.asarray(Image.open(path),dtype=np.float32)/65535.0
        np.testing.assert_allclose(data,flow.alpha_atlas()[:,:,0],atol=1.0/65535)

if __name__=='__main__':unittest.main()
