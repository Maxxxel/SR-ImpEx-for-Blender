import importlib.util
from pathlib import Path
from types import SimpleNamespace as NS
import unittest

spec=importlib.util.spec_from_file_location('effect_tracks',Path(__file__).resolve().parents[1]/'sr_impex/utilities/effect_tracks.py')
fx=importlib.util.module_from_spec(spec);spec.loader.exec_module(fx)


def track(mode=2,interpolation=0):
    return NS(entries=[NS(frame=0.,data=0.),NS(frame=1.,data=10.)],length=2.,track_dim=0,
              track_mode=mode,interpolation_type=interpolation,control_points=[],evaluation_type=0,track_type=5)


class TrackTests(unittest.TestCase):
    def test_billboard_zoom_offset_precede_atlas_and_invert_directx_v(self):
        self.assertEqual(fx.billboard_uvs(2,2,0),((0.,.5),(.5,.5),(.5,1.),(0.,1.)))
        self.assertEqual(fx.billboard_uvs(2,2,2,(.25,.125),(2.,4.)),
                         ((.25,.125),(.5,.125),(.5,.25),(.25,.25)))
        self.assertEqual(fx.billboard_uvs(1,1,0,zoom=(0.,-1.)),
                         ((-49.5,-49.5),(50.5,-49.5),(50.5,50.5),(-49.5,50.5)))

    def test_native_activation_window_and_repeat(self):
        self.assertFalse(fx.node_active((.7,3.4,-1),.5))
        self.assertFalse(fx.node_active((.7,3.4,-1),.7))
        self.assertTrue(fx.node_active((.7,3.4,-1),1.))
        self.assertFalse(fx.node_active((.7,3.4,-1),3.4))
        self.assertTrue(fx.node_active((.7,3.4,4),5.))
        self.assertFalse(fx.node_active((.7,3.4,4),4.5))
        self.assertTrue(fx.node_active((-1,3.4,4),100.))

    def test_linear_loop_bounce_clamp_and_scaled_time(self):
        self.assertEqual(fx.sample(track(),1),5)
        self.assertEqual(fx.sample(track(),10),10)
        self.assertEqual(fx.sample(track(0),2.5),2.5)
        self.assertEqual(fx.sample(track(1),0),10)
        self.assertEqual(fx.sample(track(1),1),0)
        t=track();t.track_dim=1;t.length=1
        self.assertEqual(fx.sample(t,2,4),5)

    def test_bezier_explicit_time_handles_and_missing_handles(self):
        t=track(interpolation=1)
        with self.assertRaisesRegex(ValueError,'handle'):fx.sample(t,1)
        t.control_points=[NS(frame=1/3,data=0.),NS(frame=2/3,data=10.)]
        self.assertAlmostEqual(fx.sample(t,1),5.)

    def test_same_id_curves_multiply_and_ramps_stay_separate(self):
        a=track();b=track();r=track();r.evaluation_type=1
        values=fx.TrackSet(NS(tracks=[a,b,r]))
        self.assertEqual(values.value(5,1),25)

    def test_variation_buckets_allow_no_effect(self):
        variants=[{'name':'a','weight':10}]
        results=[fx.choose_variant(variants,seed) for seed in range(100)]
        self.assertIn(None,results);self.assertTrue(any(v for v in results))
        self.assertEqual(fx.choose_variant([{'name':'a','weight':100}],1)['name'],'a')

    def test_engine_chances_and_explicit_normalization(self):
        variants=[{'name':name,'weight':weight} for name,weight in zip('abc',(4,3,3))]
        self.assertIsNone(fx.choose_variant(variants,0))
        self.assertEqual(fx.normalized_chances([4,3,3]),[40,30,30])
        self.assertEqual(fx.normalized_chances([1,1,1]),[34,33,33])
        self.assertEqual(fx.normalized_chances([0,255,255]),[0,50,50])
        with self.assertRaises(ValueError):fx.normalized_chances([0,0])
        self.assertEqual([v['weight'] for v in variants],[4,3,3])

    def test_interrupted_fades_and_backward_seek(self):
        fades=[(1.,0.,2.),(2.,1.,1.)]
        self.assertEqual(fx.fade_value(fades,.5),1.)
        self.assertEqual(fx.fade_value(fades,2.),.5)
        self.assertEqual(fx.fade_value(fades,2.5),.75)
        self.assertEqual(fx.fade_value(fades,5),1.)
        self.assertEqual(fx.fade_value(fades,1.5),.75)


if __name__=='__main__':unittest.main()
