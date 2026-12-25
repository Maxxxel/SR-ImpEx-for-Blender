# CGeoOBBTree (Oriented Bounding Box Tree)
<a id="cgeoobb"></a>

Stores an **oriented bounding box hierarchy** (flat array of nodes) plus a compact **triangle list** for fast hit-tests, selection and simple collisions. Nodes are `OBBNode` structs with transform + child/skip indices and triangle span.

---

## Overview

- **Purpose:** Broad/narrow-phase acceleration for mesh intersection and selection.
- **Where it shows up:** Most renderable assets that need picking or collisions.
- **Engine impact:** Tighter boxes and fewer nodes = fewer tests and faster queries.

---

## Structure
<a id="cgeoobb-struct"></a>

| Field              | Type   | Default | Description |
|-------------------:|-------:|:-------:|-------------|
| `magic`            | `uint32` | 1845540702 | Block signature (`0x6E00B75E`, not `NodeInformation.magic`). |
| `version`          | `uint32` | 3 | Layout version (`1`, `2`, or `3`; current exports write `3`). |
| `matrix_count`     | `uint32` | – | Number of OBB nodes (v3; fixed 64-node heap in v1/v2). |
| `obb_nodes`        | `array` | – | `matrix_count` × [OBBNode](#obbnode). |
| `triangle_count`   | `uint32` | – | Number of triangles referenced by the tree (absent in v1). |
| `faces`            | `array` | – | `triangle_count` × `Face` (v3: 6 bytes each; v2: 16-byte legacy triangle records). See [Face](../drs/common.md#face-struct). |

> Nodes are stored **contiguously**; parent/child relations are via indices into this array. Faces form one **global** list shared by all leaves. See shared structs in [Common](../drs/common.md).

---

## OBBNode
<a id="obbnode"></a>

| Field                    | Type                       | Bytes | Description |
|-------------------------|----------------------------|------:|-------------|
| `oriented_bounding_box` | `CMatCoordinateSystem`     | 48    | Orientation and box size encoded together in `Matrix3x3`, plus center position (`Vector3`). |
| `first_child_index`     | `uint16`                   | 2     | Index into `obb_nodes`, or `0` if leaf. |
| `second_child_index`    | `uint16`                   | 2     | Index into `obb_nodes`, or `0` if leaf. |
| `skip_pointer`          | `uint16`                   | 2     | Index used to **skip** an entire subtree (stackless traversal). |
| `node_depth`            | `uint16`                   | 2     | Depth (root = 0). |
| `triangle_offset`       | `uint32`                   | 4     | Start into the global face list for this node’s span. |
| `total_triangles`       | `uint32`                   | 4     | Number of triangles covered by this node. |

**Leaf vs. Internal**
- **Leaf:** both child indices are `0`; triangles are defined by `triangle_offset` + `total_triangles`.
- **Internal:** child indices point to two nodes; triangle span may be `0` for non-leaves.

---

## Authoring & In-Game Behavior

- **What artists control:** The shape ultimately follows your exported mesh. Cleaner topology → tighter OBBs → fewer false hits.
- **Transforms:** OBB size is part of the matrix, not a separate dimensions field. The current exporter multiplies its fitted axes by the corresponding **half-extents**, transposes that scaled basis for storage, and stores the box center in `position`. Do not normalize the serialized basis to unit length: that would erase the box dimensions. See [CMatCoordinateSystem](common.md#cmatcoordinatesystem) and the [export implementation](../../utilities/drs_utility.py#L3338). This confirms scaled bases for OBBs, not for every other block that uses the same structure.
- **Exporter note:** The plugin uses a newer OBB fitting that can produce **smaller boxes** than legacy data — that’s expected and good. 
- **Triangles:** The tree references the **same face list** (3×`uint16` indices). Respect 16-bit limits from [Face](../drs/common.md#face-struct).

---

## Validation Rules

| Rule | Why it matters |
|------|----------------|
| `magic == 1845540702`, `version == 3` | Confirms block layout.
| `matrix_count == len(obb_nodes)` | Node array integrity.
| Child/skip indices `< matrix_count` (or `0` for leaf) | Prevents OOB traversal.
| `triangle_offset + total_triangles ≤ triangle_count` | Valid leaf spans.
| Face indices `< vertex_count` (from the linked mesh) | Keeps references valid (16-bit).
| OBB basis finite, nondegenerate, with fitted axis lengths preserved | The stored axes include size; only their directions form the orientation basis. |

---

## Performance Notes

- **Tighter OBBs** and balanced splits reduce tests.
- **Skip pointer** enables **stackless** traversal; big win in broad-phase pruning.
- Triangle list is shared → good cache behavior when testing neighboring leaves.

---

## Cross-References

- **Header link:** How the node points here → [Header → NodeInformation](../drs/header.md#nodeinformation).
- **Glossary:** [MagicValues → `CGeoOBBTree`](../glossary.md#magicvalues) for the container-level magic ID.
- **Common data:** [CMatCoordinateSystem](../drs/common.md#cmatcoordinatesystem), [Vector3](../drs/common.md#vector3), [Matrix3x3](../drs/common.md#matrix3x3), [Face](../drs/common.md#face-struct).
- **Related geometry:** The faces come from your visual mesh; see [CGeoMesh](./cgeomesh.md).

---

## Known Variants / Game Differences

- **Versions 1 and 2 (legacy fixed heap):** Store a fixed 64-node (`4096`-byte) implicit binary heap (`children = 2*i+1, 2*i+2` when occupied) instead of `matrix_count`; version 1 omits triangles, while version 2 appends `triangle_count` 16-byte triangle records (face indices at bytes `8..14`). Unmodified legacy trees round-trip losslessly; edited trees export as version 3.
- **Child path `CGeoOBBTree/collisionShape`:** Some assets attach a separate collision OBB tree as a child of the root `CGeoOBBTree`; it does not overwrite the root tree.

---

## Nice to know

- Nodes are laid out to favor **sequential reads** (CPU cache friendly). Leaves often cluster triangles from nearby space.
