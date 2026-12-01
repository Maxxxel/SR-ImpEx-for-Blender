import importlib.util
from pathlib import Path
import sys
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch
import numpy as np

ROOT=Path(__file__).resolve().parents[1]/'sr_impex/utilities'
def load(name):
    spec=importlib.util.spec_from_file_location(name,ROOT/(name+'.py'))
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    return module
tracks=load('effect_tracks')
with patch.dict(sys.modules,{'sr_impex.utilities.effect_tracks':tracks}):
    particles=load('effect_particles')


def curve(identifier,values,mode=2):
    return NS(evaluation_type=1,track_type=identifier,track_mode=mode,length=.01,
              interpolation_type=0,control_points=[],entries=[NS(frame=i,data=v) for i,v in enumerate(values)])


class Controls:
    def __init__(self,values):self.values=values
    def value(self,key,time,default,duration):return self.values.get(key,default)


class ParticleRampsTests(unittest.TestCase):
    def apply(self,ramps,controls,age):
        age=np.asarray(age,dtype='float32');n=len(age)
        return ramps.apply(Controls(controls),0,1,age,np.ones(n),np.ones((n,3)),np.zeros(n),np.zeros(n),{})

    def test_color_alpha_and_size_ignore_ordinary_track_length(self):
        ramps=particles.SfpRamps(NS(tracks=[curve(0,[0.,1.]),curve(1,[2.,4.]),
            curve(2,[(1.,0.,0.),(0.,1.,0.)])]))
        state=self.apply(ramps,{113:1,114:1,115:1,117:1,118:3,119:1},[0,.5,1])
        np.testing.assert_allclose(state['alpha'],[0,.5,1])
        np.testing.assert_allclose(state['size'],[2,3,4])
        np.testing.assert_allclose(state['color'],[[1,0,0],[.5,.5,0],[0,1,0]])

    def test_sources_divide_elapsed_but_multiply_speed(self):
        ramps=particles.SfpRamps(NS(tracks=[curve(0,[0.,1.])]))
        np.testing.assert_allclose(self.apply(ramps,{113:3,117:1,121:2},[.5])['alpha'],[.25])
        np.testing.assert_allclose(self.apply(ramps,{113:3,117:1,121:-2},[.5])['alpha'],[0.])
        np.testing.assert_allclose(self.apply(ramps,{113:2,117:1,121:.1},[.5])['alpha'],[np.sqrt(3)*.1])

    def test_disabled_first_target_stops_second_and_disabled_input_preserves_defaults(self):
        ramps=particles.SfpRamps(NS(tracks=[curve(0,[0.,1.]),curve(1,[1.,2.])]))
        self.assertEqual(self.apply(ramps,{114:1,117:0,118:3},[.5]),{})
        self.assertEqual(self.apply(ramps,{113:0,117:1},[.5]),{})

    def test_rotation_degrees_atlas_floor_and_address_modes(self):
        ramps=particles.SfpRamps(NS(tracks=[curve(0,[0.,180.]),curve(1,[0.,5.])]))
        state=self.apply(ramps,{113:1,114:1,117:4,118:7},[.5])
        np.testing.assert_allclose(state['rotation'],[np.pi/2]);self.assertEqual(state['atlas'][0],2)
        bounce=particles.Ramp(curve(0,[0.,1.],mode=1))
        np.testing.assert_allclose(bounce.evaluate([0,.5,1]),[1,0,1])


if __name__=='__main__':unittest.main()
