# Glossary (Enums & Constants)

Central reference for magic values, enums and indices used across the DRS/BMG/BMS/FXB formats and Blender tools.  
Values are shown in **decimal** (signed `int32`) and **hex** (exact unsigned 32-bit two's complement).

---

## MagicValues

These are the `NodeInformation.magic` identifiers used to tag blocks in the container.  
Every value is the **uninverted LSB CRC-32** (`poly = 0xEDB88320`, `init = 0`, `xorout = 0`) of the exact ASCII node name (`sr_impex.definitions.enums.chunk_crc`).

| Name | Decimal (`int32`) | Hex (`uint32`) | Role |
|---|---:|---:|---|
| `MeshSetGrid` | `154295579` | `0x09325D1B` | BMG modular building grid |
| `StateBasedMeshSet` | `120902304` | `0x0734D2A0` | BMS / cell damage-state mesh map |
| `CDspJointMap` | `-1340635850` | `0xB0178536` | Mesh-local to skeleton-global joint lookup |
| `CGeoMesh` | `100449016` | `0x05FCBAF8` | Deduplicated triangle mesh (parent of collision/occlusion sub-meshes) |
| `CGeoOBBTree` | `-933519637` | `0xC85B9EEB` | Oriented bounding box tree |
| `CSkSkinInfo` | `-761174227` | `0xD2A1672D` | Per-vertex skinning weights and bone IDs |
| `CDspMeshFile` | `-1900395636` | `0x8EBA438C` | Renderable meshes, materials, vertex streams, projection anchors |
| `DrwResourceMeta` | `-183033339` | `0xF5172205` | Resource class ID and authoring UUID |
| `collisionShape` | `268607026` | `0x10029E32` | Child payload (primitives under `CGeoPrimitiveContainer`, or collision mesh/OBB under `CGeoMesh`/`CGeoOBBTree`) |
| `occlusionShape` | `-280278797` | `0xEF4B48F3` | Child `CGeoMesh` under `CGeoMesh` (`CDrwResource::GetOcclusionMesh`) |
| `CGeoPrimitiveContainer` | `1396683476` | `0x533FB2D4` | Zero-byte parent node of primitive `collisionShape` |
| `CSkSkeleton` | `-2110567991` | `0x823349C9` | Bone hierarchy, bind matrices, super-parent transform |
| `CDrwLocatorList` | `735146985` | `0x2BD173E9` | Modern locator list |
| `CGdLocatorList` | `-196433635` | `0xF44AA91D` | Legacy fallback locator list (used when `CDrwLocatorList` is absent) |
| `FxMaster` | `-1424862619` | `0xAB125265` | FXB effect graph root |
| `AnimationSet` | `-475734043` | `0xE3A4DFE5` | Animation mappings, markers and IK atlas |
| `AnimationTimings` | `-1403092629` | `0xAC5E816B` | Gameplay animation timing metadata |
| `EffectSet` | `688490554` | `0x2909883A` | Animation-triggered FX/sound timelines and impact/additional sound banks |
| `PhysicMaterial` | `86906696` | `0x052E1748` | Optional physics material block (`CPhyMaterial`, 3×`float32` = 12 bytes) |
| `PhysicInertia` | `-1080401717` | `0xBF9A60CB` | Optional physics inertia block (`CPhyInertia`, 8×`float32` = 32 bytes) |
| `PhysicVolume` | `1863383184` | `0x6F10F890` | Optional physics volume block (looked up and freed in retail `CDrwResource`) |

> Note: exact hex is the unsigned 32-bit two's-complement bit pattern of the signed decimal value.

---

## AnimationType

Used in `AnimationTimings` / ability timing metadata.

| Name | Value |
|---|---:|
| `CastResolve` | 0 |
| `Spawn` | 1 |
| `Melee` | 2 |
| `Channel` | 3 |
| `ModeSwitch` | 4 |
| `WormMovement` | 5 |

---

## LocatorClass

Semantic meaning for locators in `CDrwLocatorList` (matching `sr_impex/definitions/enums.py`).

| ID | Name | Notes |
|---:|---|---|
| 0 | `HealthBar` | Health bar offset |
| 1 | `ModelAttachment` | Static module / model attachment |
| 2 | `Construction` | Construction anchor / pivot offset |
| 3 | `Turret` | Animated turret attachment (plays SKA) |
| 4 | `FigureStateFX` | Figure state / idle effects |
| 5 | `Wheel` | Animated child (idle/walk/run) |
| 6 | `PersistentBuildingFX` | Persistent building/object FX |
| 7 | `BuildingHitOffset` | Building hit reference offset |
| 8 | `PersistentFigureFX` | Persistent unit FX (`.fxb`) |
| 9 | `DamageFlameSmall` | Building damage fire (small) |
| 10 | `DamageFlameSmallSmoke` | Damage smoke |
| 11 | `DamageFlameLarge` | Building damage fire (large) |
| 12 | `DamageSmokeOnly` | Damage smoke only |
| 13 | `DamageFlameHuge` | Building damage fire (huge) |
| 14 | `Unverified14` | Reserved / legacy |
| 15 | `Unverified15` | Reserved / legacy |
| 16 | `Hit` | Hit point for attacks/spells |
| 17 | `SpellHit` | Spell hit target point |
| 18 | `SpellCastRetained` | Retained spell-cast anchor |
| 29 | `ProjectileSpawn` | Projectile/effect spawn point |
