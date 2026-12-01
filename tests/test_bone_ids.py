"""Joint-key regression tests independent of Blender."""
import importlib.util
from pathlib import Path
import unittest


spec = importlib.util.spec_from_file_location(
    "bone_ids", Path(__file__).resolve().parents[1] / "sr_impex/utilities/bone_ids.py"
)
bone_ids = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bone_ids)


class BoneIdTests(unittest.TestCase):
    def test_engine_checksum_vectors_and_case(self):
        self.assertEqual(bone_ids.generate_bone_id("alpha"), 0x16C2CE77)
        self.assertEqual(bone_ids.generate_bone_id("cannon_pipe_E_Jnt"), 0x0012C77C)
        self.assertNotEqual(bone_ids.generate_bone_id("ab"), bone_ids.generate_bone_id("ba"))
        self.assertNotEqual(bone_ids.generate_bone_id("Bone"), bone_ids.generate_bone_id("bone"))

    def test_known_values_are_preserved_and_new_names_use_crc(self):
        keys = bone_ids.resolve_bone_ids(["legacy", "new"], {"legacy": 42})
        self.assertEqual(keys["legacy"], 42)
        self.assertEqual(keys["new"], bone_ids.generate_bone_id("new"))

    def test_collisions_and_reserved_alpha_are_rejected(self):
        with self.assertRaisesRegex(ValueError, "share animation ID"):
            bone_ids.resolve_bone_ids(["first", "second"], {"first": 123, "second": 123})
        with self.assertRaisesRegex(ValueError, "reserved animation alpha"):
            bone_ids.resolve_bone_ids(["alpha"], {})


if __name__ == "__main__":
    unittest.main()
