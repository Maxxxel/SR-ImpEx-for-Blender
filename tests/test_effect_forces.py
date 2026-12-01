import importlib.util
from pathlib import Path
import unittest
import numpy as np
from types import SimpleNamespace
spec=importlib.util.spec_from_file_location('effect_forces',Path(__file__).resolve().parents[1]/'sr_impex/utilities/effect_forces.py')
fx=importlib.util.module_from_spec(spec);spec.loader.exec_module(fx)


class ForceTests(unittest.TestCase):
    def bake_emitter(self,damping,gravity=0.,birth=0.,mass=.5):
        class Tracks:
            def value(self,key,time,default,duration):
                return {97:gravity,98:damping}.get(key,default)
        system=(None,Tracks())
        item=SimpleNamespace(particle_data=(.5,np.array([birth]),np.array([[0.,1.,0.]]),system,1),
            birth_state={'offset':np.zeros((1,3)),'speed':np.array([12.]),'mass':np.array([mass])},
            start=0.,duration=1.)
        transforms=np.array([np.eye(4),np.eye(4)])
        transforms[1,0,3]=60.
        transforms[:,:3,:3]*=2.  # Native normalizes transformed emission direction.
        return fx.bake(item,[],np.array([0.,1.]),{id(item):transforms},(0.,1.,0.),self.fail)

    def test_native_damping_mass_and_fixed_step(self):
        history,_,dt,velocity=self.bake_emitter(10.)
        self.assertAlmostEqual(dt,1/60.)
        # Execute: v = (v - gravity)*(1-dampening/mass), then p += v/60.
        expected_v=12.*.8**30
        expected_y=12./60.*.8*(1-.8**30)/(1-.8)
        np.testing.assert_allclose(velocity[0,-1],[0,expected_v,0],rtol=1e-6)
        np.testing.assert_allclose(history[0,-1],[0,expected_y,0],rtol=1e-6)
        undamped=self.bake_emitter(0.)[0]
        self.assertAlmostEqual(float(undamped[0,-1,1]),6.,places=5)

    def test_particle_keeps_birth_transform_and_native_gravity(self):
        history,_,_,velocity=self.bake_emitter(0.,gravity=1.,birth=.5)
        np.testing.assert_allclose(history[0,0],[30,0,0])
        self.assertAlmostEqual(float(history[0,-1,0]),30.)
        self.assertAlmostEqual(float(velocity[0,1,1]),11.99,places=5)

    def test_point_acceleration_and_kill_radius(self):
        p=np.array([[2.,0,0],[.1,0,0]]);v=np.zeros_like(p)
        alive=fx.step_force(p,v,.5,0,(0.,0,0),strength=2.,radius=3.,kill_radius=.2)
        np.testing.assert_allclose(v,[[-1,0,0],[-1,0,0]])
        self.assertEqual(alive.tolist(),[True,False])

    def test_uniform_moves_position_without_accelerating(self):
        p=np.zeros((2,3));v=np.ones((2,3))
        fx.step_force(p,v,.25,4,(0.,0,0),uniform=(0.,4.,0.))
        np.testing.assert_allclose(p,[[0,1,0],[0,1,0]]);np.testing.assert_allclose(v,1)

    def test_inner_and_outer_sphere_boundaries(self):
        for kind,point in ((1,1.),(2,3.)):
            p=np.array([[point,0.,0.]]);v=np.zeros_like(p)
            fx.step_force(p,v,.1,kind,(0,0,0),radius=2.,resilience=1.)
            np.testing.assert_allclose(p,[[2,0,0]])
            self.assertEqual(v[0,0],1. if kind==1 else -1.)

    def test_history_interpolation_and_clamp(self):
        values=np.array([[0,0,0],[2,4,6]])
        np.testing.assert_allclose(fx.interpolate(np.array([0,1]),values,np.array([-.5,.5,2])),
                                  [[0,0,0],[1,2,3],[2,4,6]])

    def test_distortion_uses_explicit_direction_and_falloff(self):
        p=np.array([[.25,0,0],[3.,0,0]]);v=np.zeros_like(p)
        fx.step_force(p,v,.1,3,(0,0,0),radius=2.,strength=2.,random_direction=(1.,0,0))
        np.testing.assert_allclose(v,[[.1,0,0],[0,0,0]])


if __name__=='__main__':unittest.main()
