# CDspMeshFile
<a id="cdspmeshfile"></a>

Top-level **mesh container** used in DRS files.  
It wraps one or more `BattleforgeMesh` entries, a file-level bounding box, and (for version `>= 0`) three trailing projection anchor vectors (`Point0`, `PointU`, `PointV`).  
The `NodeInformation.magic` for this class is `CDspMeshFile = -1900395636 (0x8EBA438C)`.  
Inside the payload, the modern header begins with `magic = 1314189598 (0x4E544D4E)`.

---

## Overview

- **Purpose:** Holds one or more renderable mesh blocks (`BattleforgeMesh`) in a single DRS entry.
- **Where it shows up:** Used in any mesh-based model (static objects, decals, animated geometry, units, building modules).
- **Engine impact:** Provides vertex streams, triangle indices, material parameters, bounding boxes, and decal projection anchors.

---

## Structure
<a id="cdspmeshfile-struct"></a>

### Modern Header (`first_word == 1314189598`)

| Field | Type | Description |
|------:|------|-------------|
| `magic` | `int32` | `1314189598` (`0x4E544D4E`) |
| `zero` (`version`) | `int32` | Format version (`0` in stock assets; values `< 0` omit `some_points`) |
| `mesh_count` | `int32` | Number of contained meshes |
| `bounding_box_lower_left_corner` | [Vector3](../drs/common.md#vector3) | Global AABB min |
| `bounding_box_upper_right_corner` | [Vector3](../drs/common.md#vector3) | Global AABB max |
| `meshes` | `BattleforgeMesh[mesh_count]` | Mesh entries |
| `some_points` (`point0`, `point_u`, `point_v`) | `Vector4[3]` | Present when `version >= 0`. Projection anchors (`CDspMeshFile::GetPoint0/U/V`). |

### Legacy Header (`first_word != 1314189598`)

When the first `int32` is not `1314189598`, it is `mesh_count` directly (implicit `version = -1`), followed by the two AABB vectors and `meshes[mesh_count]`, with **no** trailing `Vector4[3]` bytes. In that case the engine defaults `Point0 = (0, 0, 0, 1)`, `PointU = (1, 0, 0, 1)`, `PointV = (0, 0, 1, 1)`.

---

## Trailing Projection Anchors (`Point0`, `PointU`, `PointV`)

The three trailing `Vector4`s correspond to `CDspMeshFile::GetPoint0()`, `GetPointU()`, and `GetPointV()`.

- **Active engine consumer (`CTrnDecalNodeStatic`):** Static terrain decals compute their world-space `m_ObjectBox` XZ center from the anchors and the mesh AABB half-extents:
  - `halfX = (BBox.max.x - BBox.min.x) * 0.5`
  - `halfZ = (BBox.max.z - BBox.min.z) * 0.5`
  - `m_ObjectBox.Center.x = min(Point0.x, PointU.x, PointV.x) + halfX`
  - `m_ObjectBox.Center.z = min(Point0.z, PointU.z, PointV.z) + halfZ`
- Using dummy unit-square points `(0,0,0,1)`, `(1,0,0,1)`, `(0,0,1,1)` on a centered decal shifts it by `(+halfX, +halfZ)`.
- Fresh exports derive the anchors from the exported AABB (`(min.x, min.y, min.z, 1)`, `(max.x, min.y, min.z, 1)`, `(min.x, min.y, max.z, 1)`), and edited imported assets transform preserved anchors via `sr_impex/utilities/mesh_projection.py`.

---

## BattleforgeMesh
<a id="battleforgemesh"></a>

A single mesh entry with faces, vertex streams, bounding box, and `CDspMaterialCore` material data.

| Field | Type | Description |
|------:|------|-------------|
| `vertex_count` | `int32` | Number of vertices |
| `face_count` | `int32` | Number of triangles |
| `faces` | `Face[face_count]` | List of triangles (3×`uint16` indices) |
| `mesh_count` | `uint8` | Number of vertex streams |
| `mesh_data` | `MeshData[mesh_count]` | Vertex streams |
| `bounding_box_lower_left_corner` | [Vector3](../drs/common.md#vector3) | Local AABB min |
| `bounding_box_upper_right_corner` | [Vector3](../drs/common.md#vector3) | Local AABB max |
| `material_id` | `int16` | Material handler ID (e.g. `25702` = `0x6466` `Default`) |
| `material_parameters` | `int32` | `CDspMaterialCore` version tag (`0xFADED001`..`0xFADED006`) |

### `CDspMaterialCore` Versions (`material_parameters`)

The engine accepts exactly six material core versions (`-86061055` through `-86061050`):

| Version Hex | Signed `int32` | Fields | Notes |
|---:|---:|---|---|
| `0xFADED006` | `-86061050` | `material_stuff`, `bool_parameter`, `textures`, `refraction`, `materials`, `level_of_detail`, `empty_string`, `flow` | Current standard |
| `0xFADED005` | `-86061051` | `material_stuff`, `bool_parameter`, `textures`, `refraction`, `materials`, `level_of_detail`, `empty_string` | No `flow` block |
| `0xFADED004` | `-86061052` | `material_stuff`, `bool_parameter`, `textures`, `refraction`, `materials`, `level_of_detail`, `empty_string` | Engine forces `bool_parameter \|= 1` (AlphaTest) on load |
| `0xFADED003` | `-86061053` | `bool_parameter`, `textures`, `refraction`, `materials`, `level_of_detail`, `empty_string` | `material_stuff = -1`, forces `bool_parameter \|= 1` |
| `0xFADED002` | `-86061054` | `bool_parameter`, `textures`, `refraction`, `materials`, `level_of_detail` | `material_stuff = -1`, forces `bool_parameter \|= 1` |
| `0xFADED001` | `-86061055` | `bool_parameter`, `textures`, `refraction`, `materials` | `material_stuff = -1`, forces `bool_parameter \|= 1` |

---

## MeshData & Vertex Formats
<a id="meshdata"></a>

A single vertex stream.

| Field | Type | Description |
|------:|------|-------------|
| `revision` | `int32` | Vertex element bitmask (subset of the 29 engine vertex bits) |
| `vertex_size` | `int32` | Byte stride of one vertex (must match the sum of bitmask element sizes) |
| `vertices` | `byte[vertex_size × vertex_count]` | Raw vertex array |

### Engine Fast-Path Vertex Formats (`CDspStaticMesh::LoadVertices`)

| Bitmask Hex | Decimal | Stride | Engine Class | Layout |
|---:|---:|---:|---|---|
| `0x00000001` | `1` | 12 B | `CDspSimpleVerticesBase` | `XYZ` (3f) |
| `0x0000000C` | `12` | 8 B | `CDspSkinnedVerticesBase` | `BoneWeight` (4B) + `BoneIndices` (4B) |
| `0x00000060` | `96` | 16 B | `CDspShortTangentVerticesBase` | `TangentShort` (4h) + `BinormalShort` (4h) |
| `0x00000801` | `2049` | 24 B | `CDspPosNrmVerticesBase` | `XYZ` (3f) + `Normal` (3f) |
| `0x00003000` | `12288` | 24 B | `CDspTangentVerticesBase` | `Tangent` (3f) + `Binormal` (3f) |
| `0x00020001` | `131073` | 20 B | `CDspVerticesGeneric` | `XYZ` (3f) + `Tex1` (2f) |
| `0x00020801` | `133121` | 32 B | `CDspStdVerticesBase` | `XYZ` (3f) + `Normal` (3f) + `Tex1` (2f) |
| `0x00028001` | `163841` | 24 B | `CDspStdColoredVerticesBase` | `XYZ` (3f) + `Diffuse` (4B BGRA) + `Tex1` (2f) |
| `0x08024001` | `134365185` | 32 B | `CDspP3fN4sPsize1fT2fVerticesBase` | `XYZ` (3f) + `NormalShort` (4h) + `PSize` (1f) + `Tex1` (2f) |
| `0x08028001` | `134381569` | 32 B | `CDspP3fN4sCT2fVerticesBase` | `XYZ` (3f) + `NormalShort` (4h) + `Diffuse` (4B) + `Tex1` (2f) |
| `0x20008002` | `536903682` | 16 B | `CDspP4sCT2sVerticesBase` | `XYZWShort` (4h) + `Diffuse` (4B) + `Tex1Short` (2h) |
| `0x20008801` | `536905729` | 32 B | `CDspP3fN3fCT2sVerticesBase` | `XYZ` (3f) + `Normal` (3f) + `Diffuse` (4B) + `Tex1Short` (2h) |
| `0x2800C001` | `671137793` | 32 B | `CDspP3fN4sPsize1fCT2sVerticesBase` | `XYZ` (3f) + `NormalShort` (4h) + `PSize` (1f) + `Diffuse` (4B) + `Tex1Short` (2h) |

### Complete 29-Bit Engine Vertex Element Order (`CDspVerticesGeneric`)

Elements are serialized strictly in the engine's descriptor-table order:

`XY (0x10, 8B)` → `XYShort (0x2000000, 4B)` → `XYZ (0x1, 12B)` → `XYZW (0x4000000, 16B)` → `XYZWShort (0x2, 8B)` → `BoneWeight (0x4, 4B)` → `BoneIndices (0x8, 4B)` → `Normal (0x800, 12B)` → `NormalShort (0x8000000, 8B)` → `NormalByte (0x10000000, 4B)` → `PSize (0x4000, 4B)` → `Diffuse (0x8000, 4B)` → `Specular (0x10000, 4B)` → `Tex1 (0x20000, 8B)` → `Tex1Short (0x20000000, 4B)` → `Tex1Short4D (0x40000000, 8B)` → `Tex2 (0x40000, 8B)` → `Tex3 (0x80000, 8B)` → `Tex4 (0x100000, 8B)` → `Tangent (0x1000, 12B)` → `TangentShort (0x20, 8B)` → `TangentByte (0x80, 4B)` → `Binormal (0x2000, 12B)` → `BinormalShort (0x40, 8B)` → `BinormalByte (0x100, 4B)` → `1Scalar (0x200000, 4B)` → `2Scalars (0x400000, 8B)` → `3Scalars (0x800000, 12B)` → `4Scalars (0x1000000, 16B)`.

---

## Materials, Textures, Refraction, LOD, Strings & Flow

- **Textures:** `length: int32` followed by `Texture[length]` (`identifier: int32`, `length: int32`, `name: byte[length]`, `spacer/texture_bias: float32/int32`).
- **Refraction:** `length: int32` followed by `length` entries of `(identifier: int32, rgb: float32[3])`. Multi-entry lists round-trip losslessly.
- **Materials:** `length: int32` followed by `length` entries of `(identifier: int32, value: float32)`. Unknown identifiers preserve their raw 4-byte pattern.
- **LevelOfDetail:** `length: int32` followed by `int32[length]`. Multi-entry lists round-trip losslessly.
- **EmptyString (material string parameter list):** `length: int32` count of strings, followed by `length` entries each consisting of `(byte_length: int32, raw_bytes: byte[byte_length])`.
- **Flow (only in `0xFADED006`):** `length: int32` followed by `length` entries of `(identifier: int32, value: Vector4)`. Unknown identifiers are preserved.

---

## Cross-References

- **Header link:** [Header → NodeInformation](../drs/header.md#nodeinformation)
- **Common structures:** [Vector3](../drs/common.md#vector3), [Vector4](../drs/common.md#vertex-struct), [Face](../drs/common.md#face-struct)
- **Related blocks:** [CGeoMesh](./cgeomesh.md), [CDspJointMap](./cdspjointmap.md), [CollisionShape](./collisionshape.md)
