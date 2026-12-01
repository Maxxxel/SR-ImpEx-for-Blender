import importlib.util
from pathlib import Path
import unittest
import numpy as np
import struct
spec=importlib.util.spec_from_file_location('legacy_particles',Path(__file__).resolve().parents[1]/'sr_impex/utilities/legacy_particles.py')
fx=importlib.util.module_from_spec(spec);spec.loader.exec_module(fx)


class LegacyParticleTests(unittest.TestCase):
    def test_native_playback_modes(self):
        self.assertAlmostEqual(fx.playback_time(1.25,0),.25)
        self.assertAlmostEqual(fx.playback_time(1.25,1),.75)
        self.assertAlmostEqual(fx.playback_time(1.25,2),.75)
        self.assertAlmostEqual(fx.playback_time(.5,3),1.)
        self.assertAlmostEqual(fx.playback_time(.5,4),1.)
        self.assertAlmostEqual(fx.playback_time(.5,5),.25)
        self.assertAlmostEqual(fx.playback_time(1.,6),15./496)
        self.assertAlmostEqual(fx.playback_time(1.,7),15./16+1./31)
        self.assertAlmostEqual(fx.playback_time(1.,8),6./91)
        self.assertAlmostEqual(fx.playback_time(1.,9),6./7+1./13)
    def test_local_shader_trajectory_without_forced_upward_randomness(self):
        class Tracks:
            def value(self,key,time,default,duration):
                return {25:2.,26:(1.,0.,0.),27:(0.,0.,0.),28:(0.,3.,0.),
                        29:0.,30:0.,32:(0.,0.,0.),33:1.,34:0,36:4}.get(key,default)
        data=fx.samples(4)
        position,state=fx.evaluate(Tracks(),.25,1.,data)
        # phase=.25, force=2 along X, quadratic term=6 along Y.
        np.testing.assert_allclose(position,np.tile((.5,.375,0.),(4,1)))
        self.assertEqual(len(state['alpha']),4)
        self.assertTrue(np.all(np.isfinite(position)))
        np.testing.assert_array_equal(position,fx.evaluate(Tracks(),1.25,1.,data)[0])

    def test_fixed_mesh_rng_vectors_and_empty_field(self):
        data=fx.samples(64)
        np.testing.assert_allclose(np.linalg.norm(data[0],axis=1),1.,rtol=1e-6)
        np.testing.assert_allclose(np.linalg.norm(data[1],axis=1),1.,rtol=1e-6)
        self.assertTrue(np.any(data[1][:,1]<0))
        self.assertTrue(np.any(data[1][:,1]>0))
        self.assertTrue(np.all((data[2]>=-.5)&(data[2]<=.5)))
        self.assertTrue(np.all((data[3]>=0)&(data[3]<=1)))
        self.assertEqual(fx.samples(0)[0].shape,(0,3))

    def test_alpha_only_dds_mask_with_pitch(self):
        raw=bytearray(136);raw[:4]=b'DDS '
        struct.pack_into('<I',raw,8,8);struct.pack_into('<3I',raw,12,2,2,4)
        struct.pack_into('<8I',raw,76,32,2,0,8,0,0,0,255)
        raw[128:]=bytes([0,255,0,0,64,128,0,0])
        self.assertEqual(fx.alpha_only_dds(raw),(2,2,bytes([0,255,64,128])))
        struct.pack_into('<I',raw,80,0x20000)
        self.assertIsNone(fx.alpha_only_dds(raw))
    def test_cpu_color_upload_and_age_interpolation(self):
        rgb,alpha=fx.colors((.5,.2,1.),(1.,.4,0.),.8,0.,np.array([0.,1.,2.]),np.full(3,2.))
        np.testing.assert_allclose(rgb[0],[.25,.04,1.])
        np.testing.assert_allclose(rgb[1],[.625,.1,.5])
        np.testing.assert_allclose(alpha,[.8,.4,0.])

    def test_native_modes_are_not_dsp_presets(self):
        self.assertEqual(fx.BLEND_PRESETS[5],0x32c)
        self.assertEqual(fx.SURFACE_ROUTES[5],0x30b)
        self.assertEqual(fx.SURFACE_ROUTES[1],0x304)
        self.assertNotIn(3,fx.SURFACE_ROUTES)
