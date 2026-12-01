"""Binary boundary regressions for engine-audited animation blocks."""
import importlib
from io import BytesIO
from pathlib import Path
import struct
import sys
import types
import unittest

ROOT = Path(__file__).resolve().parents[1]
for name in ('sr_impex', 'sr_impex.definitions', 'sr_impex.core'):
    if name not in sys.modules:
        package = types.ModuleType(name)
        package.__path__ = [str(ROOT / name.replace('.', '/'))]
        sys.modules[name] = package
if 'mathutils' not in sys.modules:
    sys.modules['mathutils'] = types.ModuleType('mathutils')
for name in ('Vector', 'Matrix', 'Quaternion'):
    if not hasattr(sys.modules['mathutils'], name):
        setattr(sys.modules['mathutils'], name, tuple)
anim = importlib.import_module('sr_impex.definitions.animation_definitions')


class TimingTests(unittest.TestCase):
    def roundtrip(self, raw):
        stream = BytesIO(raw + b'NEXT')
        value = anim.AnimationTimings().read(stream)
        self.assertEqual(stream.read(), b'NEXT')
        self.assertEqual(value.size(), len(raw))
        out = BytesIO()
        value.write(out)
        self.assertEqual(out.getvalue(), raw)
        return value

    def test_empty_blocks_and_version_dependent_attribute_tail(self):
        for version in (1, 2, 3, 4):
            with self.subTest(version=version):
                raw = struct.pack('<IHH', 1650881127, version, 0)
                if version >= 3:
                    raw += struct.pack('<I', 0)
                self.roundtrip(raw)

    def test_attribute_count_unknown_ids_and_float_bits_are_preserved(self):
        # Includes an unknown ID, NaN payload and negative raw float word.
        attributes = struct.pack('<IIfIIII', 3, 0, 1., 42, 0x7fc01234, 0xffffffff, 0xbf800000)
        value = self.roundtrip(struct.pack('<IHH', 1650881127, 4, 0) + attributes)
        self.assertEqual(value.struct_v3.attributes[0], (0, 1.))
        self.assertEqual(len(value.struct_v3.unknown), 6)

    def test_eight_groups_modes_and_multiple_timing_records(self):
        raw = struct.pack('<IHH', 1650881127, 4, 8)
        for index in range(8):
            raw += struct.pack('<IIHHBBH', index % 6, 99 + index, 2, 1, 100, index, 2)
            raw += struct.pack('<II3fI', 300, 1200, 0., 0., 1., 0x12345678)
            raw += struct.pack('<II3fI', 800, 1200, 1., 0., 0., 0x12345678)
        raw += struct.pack('<I', 0)
        value = self.roundtrip(raw)
        self.assertEqual(value.animation_timings[-1].mode_change_type, 2)
        self.assertEqual(value.animation_timings[-1].timing_variants[0].timings[1].animation_crc,
                         0x12345678)

    def test_v1_v2_record_layout_and_no_attribute_tail(self):
        for version in (1, 2):
            raw = struct.pack('<IHHI', 1650881127, version, 1, 2)
            if version == 2:
                raw += struct.pack('<IH', 39, 2)
            raw += struct.pack('<HBH', 1, 100, 1)
            raw += struct.pack('<II3fI', 200, 900, 0., 0., 1., 0x1234)
            self.roundtrip(raw)

    def test_writer_counts_follow_edited_lists(self):
        value = anim.AnimationTimings()
        value.animation_timings = [anim.AnimationTiming(timing_variants=[
            anim.TimingVariant(timings=[anim.Timing(), anim.Timing()])])]
        value.struct_v3.unknown = []
        out = BytesIO()
        value.write(out)
        parsed = anim.AnimationTimings().read(BytesIO(out.getvalue()))
        self.assertEqual(len(parsed.animation_timings[0].timing_variants[0].timings), 2)
        self.assertEqual(parsed.struct_v3.length, 0)


class AnimationSetTests(unittest.TestCase):
    def roundtrip(self, raw):
        stream = BytesIO(raw + b'NEXT')
        value = anim.AnimationSet().read(stream)
        self.assertEqual(stream.read(), b'NEXT')
        self.assertEqual(value.size(), len(raw))
        output = BytesIO()
        value.write(output)
        self.assertEqual(output.getvalue(), raw)
        return value

    def test_v2_multiple_keys_have_individual_type_prefixes(self):
        key = struct.pack('<II', 2, 11) + b'Battleforge' + struct.pack('<IIHI', 2, 3, 0, 0)
        raw = struct.pack('<I', 11) + b'Battleforge' + struct.pack('<IffI', 2, 4.8, 2.3, 2)
        value = self.roundtrip(raw + key + key)
        self.assertEqual(len(value.mode_animation_keys), 2)

    def test_ik_tail_is_triples_and_marker_v2_boundary(self):
        raw = struct.pack('<I', 11) + b'Battleforge' + struct.pack('<IffI', 6, 4.8, 2.3, 6)
        raw += struct.pack('<BBfffBI', 1, 1, 1., 0., 1., 1, 0)
        raw += struct.pack('<HI', 2, 0)  # atlas version, zero constraints
        raw += struct.pack('<I Iff Iff', 2, 3, 2., .5, 7, 1., 1.)
        raw += struct.pack('<HI', 2, 0)  # marker version, zero groups
        value = self.roundtrip(raw)
        self.assertEqual(value.joint_transform_scales, [(3, 2., .5), (7, 1., 1.)])
        self.assertEqual(value.partial_mode_change, 1)

    def test_edited_utf8_names_and_counts_are_not_truncated(self):
        value = anim.AnimationSet()
        value.mode_animation_keys = [anim.ModeAnimationKey(animation_set_variants=[
            anim.AnimationSetVariant(file='längere_animation.ska')])]
        value.animation_marker_sets = [anim.AnimationMarkerSet(name='längere_animation.ska',
            animation_markers=[anim.AnimationMarker()])]
        expected = value.size()
        output = BytesIO()
        value.write(output)
        self.assertEqual(len(output.getvalue()), expected)
        parsed = anim.AnimationSet().read(BytesIO(output.getvalue()))
        self.assertEqual(parsed.mode_animation_keys[0].animation_set_variants[0].file,
                         'längere_animation.ska')
        self.assertEqual(parsed.animation_marker_sets[0].name, 'längere_animation.ska')

    def test_legacy_marker_groups_have_named_fields_and_exact_v1_layout(self):
        raw = struct.pack('<I', 11) + b'Battleforge' + struct.pack('<IffII', 4, 4.8, 2.3, 0, 0)
        raw += struct.pack('<HHI', 0, 1, 1)  # no IK entries; marker stream v1, one group
        raw += struct.pack('<II', 3, 8) + b'clip.ska' + struct.pack('<II', 0x89abcdef, 1)
        raw += struct.pack('<If3f', 0, .5, 1., 0., 0.)
        value = self.roundtrip(raw)
        group = value.legacy_marker_sets[0]
        self.assertIsInstance(group, anim.LegacyAnimationMarkerGroup)
        self.assertIs(anim.UnknownStruct, anim.LegacyAnimationMarkerGroup)
        self.assertEqual(group.anim_id, 3)
        self.assertEqual(group.animation_crc, 0x89abcdef)
        marker = group.animation_markers[0]
        self.assertIsInstance(marker, anim.LegacyAnimationMarker)
        self.assertEqual((marker.marker_class, marker.time, marker.direction),
                         (0, .5, (1., 0., 0.)))


if __name__ == '__main__':
    unittest.main()
