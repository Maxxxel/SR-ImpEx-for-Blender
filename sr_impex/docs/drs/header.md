# DRS Header & Core Nodes

This section describes the **DRS chunk container header** (`CFsChunkFileInput`), the **node table and hierarchy**, and the **legacy FourCC DRS container** (`0x64727273`).

---

## Overview

```mermaid
flowchart TD
  A[DRS Header] --> B[NodeInformation[]]
  A --> C[Node[]]
  B -->|parent / child tree links| B
  C -->|info_index| B
  B -->|offset / size| D[Class Data Blocks]
```

!!! note "Root Elements & Path Lookup"
    - The **first `NodeInformation` entry** (`index 0`) and the **first `Node`** always represent the **Root Node** (`"root node"`).
    - The engine resolves nodes by **tree path** (e.g. `CGeoPrimitiveContainer/collisionShape`, `CGeoMesh/collisionShape`, `CGeoMesh/occlusionShape`), not by flat node name alone.
    - Non-root children never overwrite root-level payloads (`parent_index == 0`).

---

## Header Structure (Modern Chunk Container)

| Field | Type | Description |
|-------|------|-------------|
| `magic` | `int32` | Constant signature `-981667554` (`0xC57CF11E`) |
| `chunk_file_version` (`number_of_models`) | `uint32` | Container format version — always `1` in *BattleForge* |
| `node_information_offset` | `uint32` | File offset where the **NodeInformation** table starts |
| `node_hierarchy_offset` | `uint32` | File offset where the **Node** text metadata section starts |
| `node_count` | `uint32` | Total number of nodes (including the Root Node) |

> `number_of_models` is retained as a compatibility alias for `chunk_file_version`.

---

## RootNodeInformation (32 bytes, index 0)

Represents the root tree entry and tracks how many direct root-level children exist.

| Field | Type | Default | Description |
|--------|------|----------|-------------|
| `zeroes[16]` | `int8[16]` | `0` | Reserved / zero header bytes |
| `neg_one` | `int32` | `-1` | Root parent index (`-1` = no parent) |
| `one` | `int32` | `1` | First child index (`1` when non-empty, `0` when empty) |
| `node_information_count` | `int32` | – | Number of **direct children of Root** (not total descendants when nested children like `CGeoPrimitiveContainer/collisionShape` exist) |
| `zero` | `int32` | `0` | Root flags |

---

## NodeInformation (32 bytes per node, indices 1..node_count-1)

Links each node to its payload slice and stores its position in the chunk tree.

| Field | Type | Description |
|-------|------|-------------|
| `magic` | `int32` | Uninverted LSB CRC-32 of the node name (see [Glossary → MagicValues](../glossary.md#magicvalues)) |
| `identifier` | `int32` | Node identifier (`1..N`) |
| `offset` | `uint32` | File offset where the payload starts |
| `node_size` | `uint32` | Payload byte length (`0` for empty parent nodes such as `CGeoPrimitiveContainer` or optional empty `CGeoOBBTree`) |
| `spacer[0..3]` (`parent_index`) | `int32` | Parent index in `NodeInformation[]` (`0` = direct child of root) |
| `spacer[4..7]` (`first_child_index`) | `int32` | First child index in `NodeInformation[]`, or `0` if leaf |
| `spacer[8..11]` (`child_count`) | `int32` | Number of contiguous sibling children under this node |
| `spacer[12..15]` (`flags`) | `int32` | Node flags (e.g. `0` or `2` in shipped assets) |

Children of a given parent occupy a contiguous index range sorted by unsigned `magic` CRC-32.

---

## RootNode (first entry in Node hierarchy)

Each node metadata entry carries **two** length-prefixed byte strings (`uint32` byte length + raw bytes).

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `identifier` | `uint32` | `0` | Info index of the Root Node (`0`) |
| `key_length` (`unknown`) | `uint32` | `0` | Byte length of `key` |
| `key` | `bytes` | `""` | Optional root metadata key string |
| `length` | `uint32` | `9` | Byte length of `name` |
| `name` | `bytes` | `"root node"` | Root description text (note the space, not `"root_node"`) |

---

## Node (generic hierarchy entry)

| Field | Type | Description |
|-------|------|-------------|
| `info_index` | `uint32` | 1-based index into `NodeInformation[]` |
| `length` | `uint32` | Byte length of `name` |
| `name` | `bytes` | Node name (e.g. `"CDspMeshFile"`, `"collisionShape"`) |
| `zero` (`description_length`) | `uint32` | Byte length of `description` (`0` when empty) |
| `description` | `bytes` | Optional second length-prefixed authoring text |

---

## Supported `CDrwResource` Node Paths

| Path | Payload Class | Notes |
|---|---|---|
| `CDspMeshFile` | [CDspMeshFile](cdspmeshfile.md) | Render meshes, materials, vertex streams, decal projection anchors |
| `CDspJointMap` | [CDspJointMap](cdspjointmap.md) | Per-mesh local-to-skeleton joint lookup |
| `CGeoMesh` | [CGeoMesh](cgeomesh.md) | Render/picking triangle mesh |
| `CGeoMesh/collisionShape` | [CGeoMesh](cgeomesh.md) | Optional collision triangle mesh (`CDrwResource::GetCollisionMesh`) |
| `CGeoMesh/occlusionShape` | [CGeoMesh](cgeomesh.md) | Optional occlusion triangle mesh (`CDrwResource::GetOcclusionMesh`) |
| `CGeoOBBTree` | [CGeoOBBTree](cgeoobbtree.md) | Oriented bounding box hierarchy |
| `CGeoOBBTree/collisionShape` | [CGeoOBBTree](cgeoobbtree.md) | Optional collision OBB tree |
| `CGeoPrimitiveContainer` | [CGeoPrimitiveContainer](cgeoprimitivecontainer.md) | Zero-byte parent node |
| `CGeoPrimitiveContainer/collisionShape` | [CollisionShape](collisionshape.md) | Box, sphere and cylinder primitives |
| `CSkSkeleton` | [CSkSkeleton](cskskeleton.md) | Skeleton hierarchy and bind pose |
| `CSkSkinInfo` | [CSkSkinInfo](cskskininfo.md) | Vertex skinning weights |
| `CDrwLocatorList` / `CGdLocatorList` | [CDrwLocatorList](cdrwlocatorlist.md) | Attachment locators (`CGdLocatorList` is legacy fallback) |
| `DrwResourceMeta` | [DrwResourceMeta](drwresourcemeta.md) | Resource class and authoring UUID |
| `AnimationSet` | [AnimationSet](animationset.md) | Mode animation keys, markers, IK atlas |
| `AnimationTimings` | [AnimationTimings](animationtimings.md) | Gameplay timing metadata |
| `EffectSet` | [EffectSet](effectset.md) | Timed FX/audio events and sound banks |
| `FxMaster` | `FxMaster` | FXB effect graph root |
| `PhysicMaterial` | `CPhyMaterial` | Optional physics material (3×`float32` = 12 bytes) |
| `PhysicInertia` | `CPhyInertia` | Optional physics inertia (8×`float32` = 32 bytes) |
| `PhysicVolume` | raw bytes | Optional physics volume (looked up and discarded in retail) |

Unknown nodes are preserved without failing container reads.

---

## Legacy DRS Container (`0x64727273` / `'drrs'`)

Older pre-chunk DRS assets use `CDrwResource::StreamedConstructOld`:

| Field | Type | Description |
|-------|------|-------------|
| `magic` | `uint32` | `0x64727273` (`'drrs'`) |
| `header_word` | `uint32` | Version / flags word |
| `chunks[]` | repeating | 12-byte header (`fourcc: uint32`, `size: uint32`, `extra: uint32`) + `payload[size]`, terminated by FourCC `0x454F462E` (`'.EOF'`) |

Recognized legacy FourCC chunks: `'mesh'` (`CDspMeshFile`), `'join'` (`CDspJointMap`), `'geom'` (`CGeoMesh`), `'skin'` (`CSkSkinInfo`), `'skel'` (`CSkSkeleton`), `'loca'` (`CDrwLocatorList`), `'meta'` (4-byte `ResourceClass`), `'aset'` (skipped).

---

## Validation Rules

| Rule | Description |
|------|-------------|
| `magic == -981667554` (or `0x64727273` legacy) | Validates file signature |
| `chunk_file_version == 1` | Only chunk file version 1 is supported |
| `node_count >= 1` | At least the Root Node must exist |
| `0 < Node.info_index < node_count` | Every child node must reference a valid `NodeInformation` entry |
| `parent_index == 0` for root blocks | Child nodes (such as `CGeoMesh/collisionShape` or `CGeoMesh/occlusionShape`) must not overwrite root blocks |
| No overlapping payload spans | Data blocks and metadata tables must not overlap |
