from pathlib import Path
import importlib.util
import unittest
ROOT=Path(__file__).resolve().parents[1]
def module(name,path):
    spec=importlib.util.spec_from_file_location(name,ROOT/path)
    value=importlib.util.module_from_spec(spec);spec.loader.exec_module(value);return value
clock=module('flow_playback','sr_impex/utilities/flow_playback.py')
schema=module('flow_schema','sr_impex/utilities/material_schema.py')

class FlowClockTests(unittest.TestCase):
    def test_wrap_pause_scrub_render_and_resume(self):
        value=clock.PreviewClock(0.,0,100.)
        value.start(100.)
        self.assertAlmostEqual(value.sample(0.,0,103.25),3.25)
        self.assertAlmostEqual(value.sample(0.,0,106.5),6.5)
        value.stop(106.5,0)
        self.assertEqual(value.sample(0.,0,999.),6.5)
        self.assertEqual(value.sample(1.,24,1000.),1.)
        value.start(1000.)
        value.suspend(1001.)
        self.assertEqual(value.sample(.5,12,2000.,rendering=True),.5)
        value.resume(2000.)
        self.assertEqual(value.sample(0.,0,2001.),3.)

    def test_incremental_sequence_matches_reference_and_rewinds(self):
        args=((.2,.1,-.4,0),(1.,.7,.9,0),(.01,.02,.03,0),(1.,1.,1.,0))
        sequence=schema.FlowSequence(*args,seed=7)
        reference=schema.flow_timeline(120,60,*args,seed=7)
        self.assertEqual(sequence.sample(2.),reference[120])
        self.assertEqual(sequence.sample(1.),reference[60])
        self.assertEqual(sequence.sample(2.),reference[120])
        half=sequence.sample(.5/60)
        for got,a,b in zip(half,reference[0],reference[1]):self.assertAlmostEqual(got,(a+b)*.5)
        sequence.sample(3000.)
        self.assertLessEqual(len(sequence.checkpoints),257)
        self.assertEqual(sequence.sample(0.),(0.,)*4)

if __name__=='__main__':unittest.main()
