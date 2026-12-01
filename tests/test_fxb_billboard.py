"""Native Billboard v1/v2 payload boundaries, independent of Blender."""
import ast
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from struct import pack, unpack
import unittest

source = Path(__file__).resolve().parents[1] / 'sr_impex/definitions/fxb_definitions.py'
node = next(node for node in ast.parse(source.read_text(encoding='utf8')).body
            if isinstance(node, ast.ClassDef) and node.name == 'Billboard')
scope = dict(dataclass=dataclass, Element=object, BinaryIO=BytesIO, pack=pack, unpack=unpack)
exec(compile(ast.Module(body=[node], type_ignores=[]), str(source), 'exec'), scope)
Billboard = scope['Billboard']


class BillboardPayloadTests(unittest.TestCase):
    def test_native_layout_and_next_payload_boundary(self):
        for version, first, second in ((1, '', ''), (1, 'fire.dds', 'ignored'),
                                       (2, 'fire.dds', 'mask.dds'), (2, 'flämé.dds', ''),
                                       (2, '', 'mask.dds')):
            with self.subTest(version=version, first=first, second=second):
                value = Billboard(version=version, texture_one=first, texture_two=second,
                                  texture_one_length=999, texture_two_length=999)
                expected = pack('<III', 0xF88177BD, version, len(first.encode())) + first.encode()
                if version == 2:
                    expected += pack('<I', len(second.encode())) + second.encode()
                self.assertEqual(value.size(), len(expected))
                stream = BytesIO(); value.write(stream)
                self.assertEqual(stream.getvalue(), expected)
                self.assertEqual(value.size(), stream.tell())
                stream.write(b'NEXT'); stream.seek(0)
                read = Billboard().read(stream)
                self.assertEqual((read.version, read.texture_one, read.texture_two),
                                 (version, first, second if version == 2 else ''))
                self.assertEqual(stream.read(), b'NEXT')

    def test_reusing_reader_clears_previous_mask(self):
        value = Billboard(texture_two='old.dds', texture_two_length=7)
        value.read(BytesIO(pack('<III', value.header, 1, 0)))
        self.assertEqual((value.texture_two, value.texture_two_length), ('', 0))

    def test_unknown_version_does_not_write_partial_payload(self):
        value = Billboard(version=3); stream = BytesIO()
        with self.assertRaises(ValueError):value.write(stream)
        self.assertEqual(stream.getvalue(), b'')
        with self.assertRaises(ValueError):value.size()
