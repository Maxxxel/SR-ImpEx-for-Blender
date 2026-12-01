"""Regression coverage for engine-audited EffectSet serialization."""
import ast
import __future__
import importlib.util
import json
from io import BytesIO
from pathlib import Path
from struct import pack
import sys
import unittest
import zlib

spec = importlib.util.spec_from_file_location(
    "effectset_test_definitions",
    Path(__file__).resolve().parents[1] / "sr_impex/definitions/effect_definitions.py",
)
effects = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = effects
spec.loader.exec_module(effects)

# Exercise the actual JSON conversion functions without requiring Blender's UI.
editor_source = Path(__file__).resolve().parents[1] / "sr_impex/blender/editors/effect_set_editor.py"
tree = ast.parse(editor_source.read_text(encoding="utf8"))
conversion_names = {"_norm_ska_name", "effectset_to_blob", "blob_to_effectset", "_read_blob", "_write_blob"}
conversion_tree = ast.Module(body=[node for node in tree.body
    if isinstance(node, ast.FunctionDef) and node.name in conversion_names], type_ignores=[])
conversion_globals = {**vars(effects), "Dict": dict, "json": json, "zlib": zlib,
                      "EFFECT_BLOB_KEY": "EffectSetJSON"}
exec(compile(conversion_tree, str(editor_source), "exec", flags=__future__.annotations.compiler_flag),
     conversion_globals)


def text(raw):
    return pack("<i", len(raw)) + raw


def fixture(version):
    variant = b"\x7f" + text(b"effects/test.fxb\0\0")
    event = pack("<fifffff3fB", .5, 1, 1., 2., 1., 1., 1., 0., 0., 0., 1)
    if version == 12:
        event += pack("<b", -1)
    event += pack("<i", 1) + variant
    timeline = text(b"idle.ska\0") + pack("<i", 1) + event
    raw = pack("<h", version) + text(b"identifier\0")
    if version == 10:
        raw += pack("<5f", 1., 2., 3., 4., 5.)
    return raw + pack("<i", 1) + timeline + pack("<hh", 0, 0)


class EffectSetRoundtripTests(unittest.TestCase):
    def test_all_supported_versions_preserve_null_bytes(self):
        for version in (10, 11, 12):
            with self.subTest(version=version):
                raw = fixture(version)
                stream = BytesIO(raw)
                value = effects.EffectSet().read(stream)
                self.assertEqual(stream.tell(), len(raw))
                self.assertEqual(value.checksum, "identifier")
                self.assertEqual(value.size(), len(raw))
                output = BytesIO()
                value.write(output)
                self.assertEqual(output.getvalue(), raw)

    def test_edited_utf8_strings_recalculate_byte_lengths_and_size(self):
        value = effects.EffectSet().read(BytesIO(fixture(12)))
        value.checksum = "new identifier"
        value.skel_effekts[0].name = "längere_animation.ska"
        value.skel_effekts[0].keyframes[0].variants[0].name = "größer.fxb"
        expected_size = value.size()
        output = BytesIO()
        value.write(output)
        self.assertEqual(len(output.getvalue()), expected_size)
        parsed = effects.EffectSet().read(BytesIO(output.getvalue()))
        self.assertEqual(parsed.checksum, value.checksum)
        self.assertEqual(parsed.skel_effekts[0].name, value.skel_effekts[0].name)
        self.assertEqual(parsed.skel_effekts[0].keyframes[0].variants[0].name, "größer.fxb")

    def test_sound_reference_preserves_padding_and_can_be_renamed(self):
        raw = pack("<Bh5f", 100, 1, 1., 1., 1., 1., 2.) + text(b"sound.snr\0\0")
        value = effects.SoundFile().read(BytesIO(raw))
        output = BytesIO()
        value.write(output)
        self.assertEqual(output.getvalue(), raw)
        value.sound_file_name = "längerer_sound.snr"
        expected_size = value.size()
        output = BytesIO()
        value.write(output)
        self.assertEqual(len(output.getvalue()), expected_size)
        self.assertEqual(effects.SoundFile().read(BytesIO(output.getvalue())).sound_file_name,
                         value.sound_file_name)

    def test_editing_nested_collections_recalculates_all_counts(self):
        value = effects.EffectSet().read(BytesIO(fixture(12)))
        event = value.skel_effekts[0].keyframes[0]
        event.condition = 2
        event.variants.append(effects.Variant(weight=1, name="second.fxb"))
        value.skel_effekts[0].keyframes.append(effects.Keyframe(keyframe_type=4,
            offset=[.75, 9., 8.], variants=[effects.Variant(weight=100, name="existing.fxb")]))
        value.skel_effekts.append(effects.SkelEff(name="other.ska"))
        sound = effects.SoundFile(weight=100, sound_file_name="sound.snr")
        value.impact_sounds = [effects.SoundContainer(uk_index=0, sound_files=[sound])]
        value.additional_sounds = [effects.AdditionalSoundContainer(sound_type=3,
            sound_containers=[effects.SoundContainer(uk_index=15, sound_files=[sound, sound])])]
        output = BytesIO()
        expected_size = value.size()
        value.write(output)
        self.assertEqual(len(output.getvalue()), expected_size)
        parsed = effects.EffectSet().read(BytesIO(output.getvalue()))
        self.assertEqual(parsed.length, 2)
        self.assertEqual(parsed.skel_effekts[0].keyframe_count, 2)
        self.assertEqual(parsed.skel_effekts[0].keyframes[0].variant_count, 2)
        self.assertEqual(parsed.skel_effekts[0].keyframes[0].condition, 2)
        self.assertEqual(parsed.skel_effekts[0].keyframes[1].offset, [.75, 9., 8.])
        self.assertEqual(parsed.number_impact_sounds, 1)
        self.assertEqual(parsed.impact_sounds[0].nbr_sound_variations, 1)
        self.assertEqual(parsed.number_additional_sounds, 1)
        self.assertEqual(parsed.additional_sounds[0].nbr_sound_variations, 1)
        self.assertEqual(parsed.additional_sounds[0].sound_containers[0].nbr_sound_variations, 2)

    def test_unsupported_version_fails_before_partial_export(self):
        value = effects.EffectSet(type=5)
        with self.assertRaisesRegex(ValueError, "Unsupported EffectSet version: 5"):
            value.read(BytesIO(pack("<h", 5)))
        output = BytesIO()
        with self.assertRaisesRegex(ValueError, "Unsupported EffectSet version: 5"):
            value.write(output)
        self.assertEqual(output.getvalue(), b"")
        with self.assertRaisesRegex(ValueError, "Unsupported EffectSet version: 5"):
            value.size()

    def test_legacy_event_read_resets_missing_condition(self):
        event = effects.Keyframe(condition=2)
        output = BytesIO()
        event.write(output, 11)
        event.read(BytesIO(output.getvalue()), 11)
        self.assertEqual(event.condition, -1)

    def test_export_rejects_engine_variant_counter_overflow(self):
        event = effects.Keyframe(variants=[effects.Variant()] * 256)
        output = BytesIO()
        with self.assertRaisesRegex(ValueError, "at most 255"):
            event.write(output, 12)
        self.assertEqual(output.getvalue(), b"")

    def test_editor_json_preserves_header_condition_and_sound_parameter_order(self):
        value = effects.EffectSet().read(BytesIO(fixture(10)))
        value.version = 12
        value.skel_effekts[0].keyframes[0].condition = 2
        sound = effects.SoundFile(weight=100, sound_file_name="test.snr",
            sound_header=effects.SoundHeader2(is_one=1, volume=.25,
                pitch_shift_min=.75, pitch_shift_max=1.25, min_falloff=3., max_falloff=40.))
        container = effects.SoundContainer(uk_index=40000, sound_files=[sound])
        value.impact_sounds = [container]
        value.additional_sounds = [effects.AdditionalSoundContainer(sound_type=50000,
            sound_containers=[container])]
        blob = conversion_globals["effectset_to_blob"](value)
        self.assertEqual(blob["effects"][0]["keyframes"][0]["condition"], 2)
        rebuilt = conversion_globals["blob_to_effectset"](blob)
        self.assertEqual(rebuilt.legacy_v10_header, [1., 2., 3., 4., 5.])
        self.assertEqual(rebuilt.number_additional_sounds, 1)
        for version in (10, 12):
            rebuilt.version = version
            output = BytesIO()
            rebuilt.write(output)
            parsed = effects.EffectSet().read(BytesIO(output.getvalue()))
            for actual in (parsed.impact_sounds[0].sound_files[0].sound_header,
                           parsed.additional_sounds[0].sound_containers[0].sound_files[0].sound_header):
                self.assertEqual(actual.volume, .25)
                self.assertEqual(actual.pitch_shift_min, .75)
                self.assertEqual(actual.pitch_shift_max, 1.25)
                self.assertEqual(actual.min_falloff, 3.)
                self.assertEqual(actual.max_falloff, 40.)
            self.assertEqual(parsed.impact_sounds[0].uk_index, 40000)
            self.assertEqual(parsed.additional_sounds[0].sound_type, 50000)
            if version == 12:
                self.assertEqual(parsed.skel_effekts[0].keyframes[0].condition, 2)
            else:
                self.assertEqual(parsed.legacy_v10_header, [1., 2., 3., 4., 5.])

    def test_editor_apply_keeps_hidden_sound_groups_version_and_uuid(self):
        original = {"type": 10, "checksum": "original-uuid", "legacy_v10_header": [1.,2.,3.,4.,5.],
            "impact_sounds": [{"uk_index": 0, "sound_files": [{"sound_file_name": "impact.snr"}]}],
            "additional_sounds": [{"sound_type": 3}], "effects": [{"action": "old.ska"}]}
        collection = {"EffectSetJSON": json.dumps(original)}
        conversion_globals["_write_blob"](collection, {"effects": [{"action": "new.ska"}]})
        actual = json.loads(collection["EffectSetJSON"])
        for key in ("type", "checksum", "legacy_v10_header", "impact_sounds", "additional_sounds"):
            self.assertEqual(actual[key], original[key])
        self.assertEqual(actual["effects"], [{"action": "new.ska"}])


if __name__ == "__main__":
    unittest.main()
