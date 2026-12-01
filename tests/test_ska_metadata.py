"""Verify SKA v6/v7 variable tail blocks survive a reader/writer round trip."""
import importlib.util
from pathlib import Path
import struct
import sys
import tempfile
import types
import unittest


root = Path(__file__).resolve().parents[1]
# Import the format classes without importing Blender's add-on entry point.
for name in ('sr_impex', 'sr_impex.core'):
    if name not in sys.modules:
        module = types.ModuleType(name)
        module.__path__ = [str(root / name.replace('.', '/'))]
        sys.modules[name] = module
spec = importlib.util.spec_from_file_location('ska_definitions_test', root / 'sr_impex/definitions/ska_definitions.py')
ska_module = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = ska_module
spec.loader.exec_module(ska_module)


class SkaMetadataTests(unittest.TestCase):
    def test_nonempty_tail_round_trip(self):
        for version in (6, 7):
            with self.subTest(version=version), tempfile.TemporaryDirectory() as folder:
                header = struct.pack('<III', 0xa7148107, version, 1)
                header += struct.pack('<IIII', 0, 1, 0, 123)
                header += struct.pack('<If8f', 1, 0.25, 1, 2, 3, 4, 0, 0, 0, 0)
                header += struct.pack('<fII', 2.5, 1, 2)
                if version == 7:
                    header += struct.pack('<I', 1)
                header += struct.pack('<I', 42)
                marker = struct.pack('<fHH', 0.25, 0, 3)
                original = header + struct.pack('<III', 2, 0xabcdef01, 42)
                original += struct.pack('<I', 1) + marker + struct.pack('<I', 3) + b'abc'
                path = Path(folder) / 'in.ska'
                result = Path(folder) / 'out.ska'
                path.write_bytes(original)
                ska = ska_module.SKA().read(str(path))
                self.assertEqual(ska.target_ids, [0xabcdef01, 42])
                self.assertEqual(ska.text_markers, [marker])
                self.assertEqual(ska.annotation_bytes, b'abc')
                ska.write(str(result))
                self.assertEqual(result.read_bytes(), original)

    def test_short_annotation_rejected(self):
        blob = struct.pack('<IIII', 0xa7148107, 7, 0, 0)
        blob += struct.pack('<fIIIIIII', 1.0, 0, 2, 0, 1, 0, 0, 4) + b'xy'
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'truncated.ska'
            path.write_bytes(blob)
            with self.assertRaises(EOFError):
                ska_module.SKA().read(str(path))


if __name__ == '__main__':
    unittest.main()
