import importlib.util
from pathlib import Path
import unittest
spec=importlib.util.spec_from_file_location('effect_groups',Path(__file__).resolve().parents[1]/'sr_impex/utilities/effect_groups.py')
groups=importlib.util.module_from_spec(spec);spec.loader.exec_module(groups)

class GroupTests(unittest.TestCase):
    def test_multiple_search_hints_without_enum_claims(self):
        self.assertEqual(groups.groups('effect_FireDancer_perm.fxb'),{'FIRE','PERSISTENT'})
        self.assertTrue({'BUILDING','FIRE','PERSISTENT'}<=groups.groups('effects/building_fire_perm.fxb'))
        self.assertIn('WATER',groups.groups('effects/ice_impact.fxb'))
        self.assertEqual(groups.groups('effect_123456.fxb'),{'OTHER'})

if __name__=='__main__':unittest.main()
