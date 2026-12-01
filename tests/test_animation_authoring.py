"""Independent examples of BF marker and phase timing rules."""
from pathlib import Path
import importlib.util
import unittest

path=Path(__file__).resolve().parents[1]/'sr_impex/utilities/animation_authoring.py'
spec=importlib.util.spec_from_file_location('bf_authoring_rules',path)
rules=importlib.util.module_from_spec(spec);spec.loader.exec_module(rules)


class AuthoringTests(unittest.TestCase):
    def test_native_range_order_preserves_overlaps_but_inserts_disjoint_ranges(self):
        self.assertEqual(rules.job_order([(0,.25),(.25,1)]),[0,1])
        self.assertEqual(rules.job_order([(0,1),(0,1),(0,1)]),[0,1,2])
        self.assertEqual(rules.job_order([(.8,1),(0,.2),(.2,.8)]),[1,2,0])
    def test_phase_boundaries_keep_segment_crcs_and_final_total(self):
        events=rules.job_timings([(400,17),(800,23),(1200,31)])
        self.assertEqual([(e['cast_ms'],e['resolve_ms'],e['animation_marker_id']) for e in events],
                         [(400,2400,17),(1200,2400,23)])
        self.assertEqual(rules.job_timings([(700,3)])[0]['cast_ms'],700)
        self.assertEqual(rules.job_timings([]),[])

    def test_marker_class_filter_and_direction_are_not_blended(self):
        source=[dict(is_spawn_animation=c,time=t,direction=[2,3,4]) for c,t in [(0,.125),(1,.5),(0,.875),(7,.9)]]
        events=rules.marker_timings(source,2000,29,0)
        self.assertEqual([e['cast_ms'] for e in events],[250,1750])
        self.assertEqual(events[0]['direction'],[2,3,4])
        self.assertEqual(rules.marker_timings(source,2000,29,1)[0]['cast_ms'],1000)
        self.assertTrue(all(e['resolve_ms']==2000 and e['animation_marker_id']==29 for e in events))

    def test_ms_rounds_half_up_and_rejects_nonfinite_duration(self):
        self.assertEqual(rules.milliseconds(.3005),301)
        self.assertEqual(rules.milliseconds(0),0)
        for value in (-1,float('nan'),float('inf')):
            with self.assertRaises(ValueError):rules.milliseconds(value)


if __name__=='__main__':unittest.main()
