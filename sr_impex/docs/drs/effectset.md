# EffectSet<a id="effectset"></a>

Stores animation-synchronized visual/audio event timelines (`SkelEff`) plus impact and layered sound banks (`SoundContainer`, `AdditionalSoundContainer`).

---

## Overview

- **Purpose:** Triggers sound effects, world/linked FXB effects, and persistent-effect fades at normalized timestamps during SKA playback, and defines unit/building impact and additional sound layers.
- **Where it appears:** Animated units and animated buildings with effects (`NodeInformation.magic = 688490554`, `0x2909883A`).
- **Supported versions:** Modern versions `10`, `11`, and `12`. Legacy versions (`< 10`, e.g. version `5` in a few early shipped assets) are kept opaque on read (`DRS.effect_set_raw`) so they survive container re-export untouched unless replaced.

---

## Structure<a id="effectset-struct"></a>

| Field | Type | Description |
| :---- | :--- | :---------- |
| `version` (`type`) | `int16` | Format version (`10`, `11`, or `12`) |
| `checksum_length` | `int32` | Byte length of `checksum` |
| `checksum` (`uuid`) | `bytes` | Authoring UUID / identifier string |
| `legacy_v10_header` (`unknown`) | `float32[5]` | **Only when `version == 10`** (20 bytes) |
| `length` | `int32` | Number of `SkelEff` timelines |
| `skel_effekts` | `SkelEff[length]` | Per-SKA event timelines |
| `number_impact_sounds` | `uint16` | Number of `SoundContainer` entries |
| `impact_sounds` | `SoundContainer[number_impact_sounds]` | Impact/event sound groups |
| `number_additional_sounds` | `uint16` | Number of `AdditionalSoundContainer` entries |
| `additional_sounds` | `AdditionalSoundContainer[number_additional_sounds]` | Layered sound categories |

---

## SkelEff & Keyframe

### SkelEff

| Field | Type | Description |
| :---- | :--- | :---------- |
| `length` | `int32` | Byte length of `name` |
| `name` | `bytes` | Linked `.ska` animation filename |
| `keyframe_count` | `int32` | Number of `Keyframe` events |
| `keyframes` | `Keyframe[keyframe_count]` | Event list |

### Keyframe

| Field | Type | Description |
| :---- | :--- | :---------- |
| `time` | `float32` | Normalized playback position `[0.0 .. 1.0]` |
| `keyframe_type` | `int32` | `0` = audio, `1` = world FX, `2` = linked FX, `3` = persistent FX fade-out, `4` = persistent FX fade-in |
| `min_falloff` | `float32` | Audio min falloff distance |
| `max_falloff` | `float32` | Audio max falloff distance |
| `volume` | `float32` | Audio volume |
| `pitch_shift_min` | `float32` | Minimum pitch shift |
| `pitch_shift_max` | `float32` | Maximum pitch shift |
| `offset` | `float32[3]` | World offset (type `1`) or fade seconds in `offset[0]` (types `3`/`4`) |
| `interruptable` | `uint8` | `0` or `1` |
| `condition` | `int8` | **Only when `version == 12`** (defaults to `-1` in v10/v11) |
| `variant_count` | `int32` | Number of variants (engine loop counter is 8-bit: **max 255**) |
| `variants` | `Variant[variant_count]` | Each variant is `weight: uint8`, `length: int32`, `name: byte[length]` |

---

## Sound Containers & Distinct Header Orders

Notice that `SoundHeader` (on containers) and `SoundHeader2` (on individual `SoundFile` entries) store their 5 float parameters in **different orders**:

### SoundHeader (22 bytes — `SoundContainer` & `AdditionalSoundContainer`)

`is_one: int16` → `min_falloff: float32` → `max_falloff: float32` → `volume: float32` → `pitch_shift_min: float32` → `pitch_shift_max: float32`

### SoundHeader2 (22 bytes — `SoundFile`)

`is_one: int16` → `volume: float32` → `pitch_shift_min: float32` → `pitch_shift_max: float32` → `min_falloff: float32` → `max_falloff: float32`

### SoundFile

`weight: uint8` → `sound_header: SoundHeader2` → `sound_file_name_length: int32` → `sound_file_name: byte[length]`

### SoundContainer

`sound_header: SoundHeader` → `uk_index: uint16` (special-event selector or inner sound-layer threshold) → `nbr_sound_variations: uint16` → `sound_files: SoundFile[nbr_sound_variations]`

### AdditionalSoundContainer

`sound_header: SoundHeader` → `sound_type: uint16` (outer sound-layer category) → `nbr_sound_variations: uint16` → `sound_containers: SoundContainer[nbr_sound_variations]`

---

## Cross-References

- **Header / Nodes:** [Header](../drs/header.md#nodeinformation)
- **Glossary:** `EffectSet = 688490554 (0x2909883A)` — [Glossary → MagicValues](../glossary.md#magicvalues)
- **Artist workflow:** [Effect Set Guide](../plugin/advanced_effects_guide.md)
