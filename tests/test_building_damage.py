import importlib.util
from pathlib import Path
import unittest
spec=importlib.util.spec_from_file_location('building_damage',Path(__file__).resolve().parents[1]/'sr_impex/utilities/building_damage.py')
damage=importlib.util.module_from_spec(spec);spec.loader.exec_module(damage)


class BuildingDamageTests(unittest.TestCase):
    def test_health_threshold_and_crush(self):
        self.assertEqual(damage.damage_states([4],.4999),{4:0})
        self.assertEqual(damage.damage_states([4],.5),{4:2})
        self.assertEqual(damage.damage_states([4],.9999),{4:2})
        self.assertEqual(damage.damage_states([4],1.),{4:3})

    def test_cell_health_floor_and_rewind(self):
        self.assertEqual(damage.damage_states([8,2],.25),{2:2,8:0})
        self.assertEqual(damage.damage_states([8,2],.625),{2:2,8:2})
        self.assertEqual(damage.damage_states([8,2],0.),{2:0,8:0})

    def test_scratch_cap(self):
        self.assertAlmostEqual(damage.scratch_factor(.2),.28)
        self.assertAlmostEqual(damage.scratch_factor(.5),.7)
        self.assertEqual(damage.scratch_factor(1.),.9)
        self.assertEqual(damage.scratch_factor(-1.),0.)
