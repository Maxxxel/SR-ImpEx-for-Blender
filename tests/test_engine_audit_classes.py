"""Engine-audited binary format regressions across all DRS/SKA/FXB classes."""
from __future__ import annotations

import ast
import __future__
import importlib
from io import BytesIO
from pathlib import Path
import struct
import sys
import tempfile
import types
import unittest

ROOT = Path(__file__).resolve().parents[1]
for name in ("sr_impex", "sr_impex.definitions", "sr_impex.core", "sr_impex.utilities"):
    if name not in sys.modules:
        package = types.ModuleType(name)
        package.__path__ = [str(ROOT / name.replace(".", "/"))]
        sys.modules[name] = package
if "mathutils" not in sys.modules:
    sys.modules["mathutils"] = types.ModuleType("mathutils")
for name in ("Vector", "Matrix", "Quaternion"):
    if not hasattr(sys.modules["mathutils"], name):
        setattr(sys.modules["mathutils"], name, tuple)

base = importlib.import_module("sr_impex.definitions.base_types")
enums = importlib.import_module("sr_impex.definitions.enums")
mesh_defs = importlib.import_module("sr_impex.definitions.mesh_definitions")
skel_defs = importlib.import_module("sr_impex.definitions.skeleton_definitions")
res_defs = importlib.import_module("sr_impex.definitions.resource_definitions")
coll_defs = importlib.import_module("sr_impex.definitions.collision_definitions")
obb_defs = importlib.import_module("sr_impex.definitions.obb_definitions")
loc_defs = importlib.import_module("sr_impex.definitions.locator_definitions")
anim_defs = importlib.import_module("sr_impex.definitions.animation_definitions")
eff_defs = importlib.import_module("sr_impex.definitions.effect_definitions")
ska_defs = importlib.import_module("sr_impex.definitions.ska_definitions")
fxb_defs = importlib.import_module("sr_impex.definitions.fxb_definitions")
drs_defs = importlib.import_module("sr_impex.definitions.drs_definitions")
file_io = importlib.import_module("sr_impex.core.file_io")


def _text(raw: bytes) -> bytes:
    return struct.pack("<I", len(raw)) + raw


def _build_drs_tree(nodes):
    """Build a DRS container with explicit tree links.

    nodes: list of (crc, name_bytes, payload_bytes, parent_index, first_child, child_count)
    Indices are 1-based matching the node_informations table.
    """
    count = len(nodes) + 1
    payloads = b""
    cursor = 20
    infos = bytes(16) + struct.pack("<4i", -1, 1 if nodes else 0, sum(1 for n in nodes if n[3] == 0), 0)
    metadata = struct.pack("<I", 0) + _text(b"") + _text(b"root node")
    for idx, (crc, name, payload, parent, fchild, nchild) in enumerate(nodes, 1):
        infos += struct.pack("<4I4i", crc & 0xFFFFFFFF, idx, cursor, len(payload), parent, fchild, nchild, 0)
        cursor += len(payload)
        payloads += payload
        metadata += struct.pack("<I", idx) + _text(name) + _text(b"")
    table = cursor
    hierarchy = table + 32 * count
    return struct.pack("<i4I", -981667554, 1, table, hierarchy, count) + payloads + infos + metadata


class BaseTypesAndEnumsTests(unittest.TestCase):
    def setUp(self):
        self._vec, self._mat = base.Vector, base.Matrix
        base.Vector = base.Matrix = tuple

    def tearDown(self):
        base.Vector, base.Matrix = self._vec, self._mat

    def test_vector4_post_init_populates_xyz(self):
        v = base.Vector4(1.0, 2.0, 3.0, 1.0)
        self.assertEqual(tuple(v.xyz), (1.0, 2.0, 3.0))

    def test_matrix3x3_default_nested_and_flat_write(self):
        out = BytesIO()
        base.Matrix3x3().write(out)
        self.assertEqual(out.getvalue(), struct.pack("<9f", *([0.0] * 9)))
        m = base.Matrix3x3().read(BytesIO(struct.pack("<9f", *range(9))))
        out = BytesIO()
        m.write(out)
        self.assertEqual(out.getvalue(), struct.pack("<9f", *range(9)))
        with self.assertRaises(ValueError):
            base.Matrix3x3(matrix=(1, 2, 3, 4)).write(BytesIO())

    def test_chunk_crc_matches_all_magic_values(self):
        for name, expected in enums.MagicValues.items():
            with self.subTest(name=name):
                self.assertEqual(enums.chunk_crc(name), expected)
        for extra in ("occlusionShape", "PhysicMaterial", "PhysicInertia", "PhysicVolume"):
            self.assertIn(extra, enums.MagicValues)


class VertexFormatAndMeshTests(unittest.TestCase):
    def setUp(self):
        self._vec = base.Vector
        base.Vector = tuple

    def tearDown(self):
        base.Vector = self._vec

    def test_all_13_engine_vertex_formats_and_generic_round_trip(self):
        samples = [
            (0x00000001, 12, struct.pack("<3f", 1.0, 2.0, 3.0)),
            (0x0000000C, 8, struct.pack("<4B4B", 200, 55, 0, 0, 1, 2, 0, 0)),
            (0x00000060, 16, struct.pack("<4h4h", 32767, 0, 0, 0, 0, 32767, 0, 0)),
            (0x00000801, 24, struct.pack("<6f", 1.0, 2.0, 3.0, 0.0, 1.0, 0.0)),
            (0x00003000, 24, struct.pack("<6f", 1.0, 0.0, 0.0, 0.0, 0.0, 1.0)),
            (0x00020001, 20, struct.pack("<5f", 1.0, 2.0, 3.0, 0.25, 0.75)),
            (0x00020801, 32, struct.pack("<8f", 1.0, 2.0, 3.0, 0.0, 1.0, 0.0, 0.25, 0.75)),
            (0x00028001, 24, struct.pack("<3f4B2f", 1.0, 2.0, 3.0, 10, 20, 30, 255, 0.5, 0.5)),
            (0x08024001, 32, struct.pack("<3f4hf2f", 1.0, 2.0, 3.0, 0, 32767, 0, 0, 2.5, 0.25, 0.5)),
            (0x08028001, 32, struct.pack("<3f4h4B2f", 1.0, 2.0, 3.0, 0, 32767, 0, 0, 1, 2, 3, 255, 0.25, 0.5)),
            (0x20008002, 16, struct.pack("<4h4B2h", 100, -200, 300, 32767, 10, 20, 30, 255, 16384, -16384)),
            (0x20008801, 32, struct.pack("<6f4B2h", 1.0, 2.0, 3.0, 0.0, 1.0, 0.0, 4, 5, 6, 255, 1000, 2000)),
            (0x2800C001, 32, struct.pack("<3f4hf4B2h", 1.0, 2.0, 3.0, 0, 32767, 0, 0, 1.5, 7, 8, 9, 255, 500, 600)),
            # Generic combination (XYZ + Tex1 + Tex2 = 28 bytes)
            (0x00060001, 28, struct.pack("<7f", 1.0, 2.0, 3.0, 0.1, 0.2, 0.3, 0.4)),
        ]
        for rev, stride, vertex_bytes in samples:
            with self.subTest(revision=hex(rev)):
                self.assertEqual(mesh_defs.vertex_format_stride(rev), stride)
                raw = struct.pack("<ii", rev, stride) + vertex_bytes
                md = mesh_defs.MeshData().read(BytesIO(raw), 1)
                self.assertEqual(md.vertices[0].size(rev), stride)
                out = BytesIO()
                md.write(out)
                self.assertEqual(out.getvalue(), raw)
                if rev == 0x08024001:
                    self.assertAlmostEqual(md.vertices[0].psize, 2.5, places=5)
                    self.assertAlmostEqual(md.vertices[0].normal[1], 1.0, places=4)

    def test_invalid_vertex_bitmasks_rejected(self):
        for bad in (0, -1, 1234, 0x80000000, 0x00000200, 0x00000400):
            self.assertIsNone(mesh_defs.vertex_format_stride(bad))

    def test_cgeomesh_validation_reuse_and_count_sync(self):
        with self.assertRaisesRegex(ValueError, "CGeoMesh version"):
            mesh_defs.CGeoMesh().read(BytesIO(struct.pack("<iii", 2, 0, 0)))
        raw = struct.pack("<ii3Hi4f", 1, 3, 0, 0, 0, 1, 1.0, 2.0, 3.0, 1.0)
        gm = mesh_defs.CGeoMesh()
        gm.read(BytesIO(raw))
        gm.read(BytesIO(raw))
        self.assertEqual(len(gm.vertices), 1)
        gm.vertices.append(base.Vector4(4.0, 5.0, 6.0, 1.0))
        out = BytesIO()
        gm.write(out)
        reread = mesh_defs.CGeoMesh().read(BytesIO(out.getvalue()))
        self.assertEqual(reread.vertex_count, 2)
        self.assertEqual(gm.size(), len(out.getvalue()))

    def test_battleforge_mesh_size_rejects_unknown_material_parameters(self):
        with self.assertRaises(TypeError):
            mesh_defs.BattleforgeMesh(material_parameters=999).size()

    def test_cdsp_meshfile_point_aliases(self):
        mf = mesh_defs.CDspMeshFile()
        self.assertEqual((mf.point0.x, mf.point_u.x, mf.point_v.z), (0, 1, 1))
        mf.point_u = base.Vector4(5.0, 0.0, 0.0, 1.0)
        self.assertEqual(mf.some_points[1].x, 5.0)


class SkeletonCollisionObbLocatorTests(unittest.TestCase):
    def setUp(self):
        self._vec, self._mat = base.Vector, base.Matrix
        base.Vector = base.Matrix = tuple

    def tearDown(self):
        base.Vector, base.Matrix = self._vec, self._mat

    def test_joint_map_unsigned_short_validation_and_reuse(self):
        raw = struct.pack("<III2H", 1, 1, 2, 0, 40000)
        jm = skel_defs.CDspJointMap()
        jm.read(BytesIO(raw))
        self.assertEqual(jm.joint_groups[0].joints, [0, 40000])
        jm.joint_groups[0].read(BytesIO(struct.pack("<IH", 1, 12)))
        self.assertEqual(jm.joint_groups[0].joints, [12])
        out = BytesIO()
        jm.write(out)
        self.assertEqual(out.getvalue(), struct.pack("<IIIH", 1, 1, 1, 12))
        with self.assertRaisesRegex(ValueError, "CDspJointMap version"):
            skel_defs.CDspJointMap().read(BytesIO(struct.pack("<II", 2, 0)))
        with self.assertRaisesRegex(ValueError, "unsigned 16-bit"):
            skel_defs.JointGroup(joints=[-1]).write(BytesIO())

    def test_skin_info_version_validation_and_count_sync(self):
        with self.assertRaisesRegex(ValueError, "CSkSkinInfo version"):
            skel_defs.CSkSkinInfo().read(BytesIO(struct.pack("<II", 2, 0)))
        si = skel_defs.CSkSkinInfo(vertex_count=99, vertex_data=[mesh_defs.VertexData()])
        out = BytesIO()
        si.write(out)
        self.assertEqual(len(out.getvalue()), si.size())
        self.assertEqual(skel_defs.CSkSkinInfo().read(BytesIO(out.getvalue())).vertex_count, 1)

    def test_collision_shape_version_and_count_sync(self):
        with self.assertRaisesRegex(ValueError, "CollisionShape version"):
            coll_defs.CollisionShape().read(BytesIO(struct.pack("<B3I", 2, 0, 0, 0)))
        cs = coll_defs.CollisionShape(boxes=[coll_defs.BoxShape()])
        out = BytesIO()
        cs.write(out)
        self.assertEqual(len(out.getvalue()), cs.size())
        parsed = coll_defs.CollisionShape().read(BytesIO(out.getvalue()))
        self.assertEqual(parsed.box_count, 1)

    def test_obb_rejects_bad_magic_on_write(self):
        with self.assertRaisesRegex(ValueError, "signature"):
            obb_defs.CGeoOBBTree(magic=123).write(BytesIO())

    def test_animation_timings_magic_and_effectset_negative_counts(self):
        with self.assertRaisesRegex(ValueError, "magic"):
            anim_defs.AnimationTimings().read(BytesIO(struct.pack("<IHH", 999, 4, 0)))
        with self.assertRaisesRegex(ValueError, "animation count"):
            eff_defs.EffectSet().read(BytesIO(struct.pack("<hii", 12, 0, -1)))


class DrsContainerAndResourceTests(unittest.TestCase):
    def setUp(self):
        self._vec, self._mat = base.Vector, base.Matrix
        base.Vector = base.Matrix = tuple

    def tearDown(self):
        base.Vector, base.Matrix = self._vec, self._mat

    def test_child_nodes_do_not_overwrite_root_cgeomesh_or_obb(self):
        root_gm = struct.pack("<ii3Hi4f", 1, 3, 0, 0, 0, 1, 1, 2, 3, 1)
        child_gm = struct.pack("<iii", 1, 0, 0)
        occ_gm = struct.pack("<ii3Hi4f", 1, 3, 0, 0, 0, 1, 9, 8, 7, 1)
        root_obb = struct.pack("<4I", 1845540702, 3, 0, 0)
        child_obb = struct.pack("<4I3H", 1845540702, 3, 0, 1, 0, 0, 0)
        phys_mat = struct.pack("<3f", 0.5, 0.6, 0.2)
        phys_ine = struct.pack("<8f", 1, 2, 3, 10, 4, 5, 6, 7)
        raw = _build_drs_tree([
            (enums.MagicValues["CGeoMesh"], b"CGeoMesh", root_gm, 0, 5, 2),
            (enums.MagicValues["CGeoOBBTree"], b"CGeoOBBTree", root_obb, 0, 7, 1),
            (enums.MagicValues["PhysicMaterial"], b"PhysicMaterial", phys_mat, 0, 0, 0),
            (enums.MagicValues["PhysicInertia"], b"PhysicInertia", phys_ine, 0, 0, 0),
            # Child named CGeoMesh with collisionShape CRC (reproduces me_woodland_tendril_001.drs)
            (enums.MagicValues["collisionShape"], b"CGeoMesh", child_gm, 1, 0, 0),
            (enums.MagicValues["occlusionShape"], b"occlusionShape", occ_gm, 1, 0, 0),
            (enums.MagicValues["collisionShape"], b"CGeoOBBTree", child_obb, 2, 0, 0),
            (enums.chunk_crc("CustomChunk"), b"CustomChunk", b"hello", 0, 0, 0),
        ])
        d = drs_defs.DRS().read(raw)
        self.assertEqual(d.cgeo_mesh.vertex_count, 1)
        self.assertEqual(d.collision_mesh.vertex_count, 0)
        self.assertEqual(d.occlusion_mesh.vertices[0].x, 9.0)
        self.assertEqual(d.cgeo_obb_tree.triangle_count, 0)
        self.assertEqual(d.collision_obb_tree.triangle_count, 1)
        self.assertAlmostEqual(d.physic_material.param0, 0.5)
        self.assertAlmostEqual(d.physic_inertia.mass, 10.0)
        self.assertEqual(list(d.unknown_nodes.values()), [("CustomChunk", b"hello")])

    def test_non_v1_and_12byte_zero_drwresourcemeta_round_trip(self):
        # 1) Non-0/1 version (reproduces unit_forest_elder_promo.drs: version=65537)
        promo_meta = bytes.fromhex("010001000100000000000000")
        raw = _build_drs_tree([(enums.MagicValues["DrwResourceMeta"], b"DrwResourceMeta", promo_meta, 0, 0, 0)])
        d = drs_defs.DRS().read(raw)
        self.assertEqual(d.unsupported_drw_resource_meta_version, 65537)
        out = BytesIO()
        d.drw_resource_meta.write(out)
        self.assertEqual(out.getvalue(), promo_meta)
        self.assertEqual(d.drw_resource_meta.size(), 12)
        # 2) 12-byte all-zero v0 (reproduces Kopp1.drs etc.)
        zero12 = b"\x00" * 12
        raw2 = _build_drs_tree([(enums.MagicValues["DrwResourceMeta"], b"DrwResourceMeta", zero12, 0, 0, 0)])
        d2 = drs_defs.DRS().read(raw2)
        out2 = BytesIO()
        d2.drw_resource_meta.write(out2)
        self.assertEqual(out2.getvalue(), zero12)
        self.assertEqual(d2.drw_resource_meta.size(), 12)

    def test_legacy_drs_fourcc_container(self):
        gm = struct.pack("<iii", 1, 0, 0)
        jm = struct.pack("<II", 1, 0)
        meta = struct.pack("<I", 2)
        raw = (
            struct.pack("<II", 0x64727273, 1)
            + struct.pack("<3I", 0x67656F6D, len(gm), 0) + gm
            + struct.pack("<3I", 0x6A6F696E, len(jm), 0) + jm
            + struct.pack("<3I", 0x6D657461, len(meta), 0) + meta
            + struct.pack("<3I", 0x454F462E, 0, 0)
        )
        d = drs_defs.DRS().read(raw)
        self.assertTrue(d.legacy_format)
        self.assertIsNotNone(d.cgeo_mesh)
        self.assertIsNotNone(d.cdsp_joint_map)
        self.assertEqual(d.drw_resource_meta.resource_class, 2)


class SkaAllVersionsTests(unittest.TestCase):
    def test_all_seven_engine_versions_round_trip(self):
        for version in range(1, 8):
            with self.subTest(version=version), tempfile.TemporaryDirectory() as folder:
                raw = struct.pack("<iII", -1491828473, version, 1)
                raw += struct.pack("<4I", 0, 1, 0, 77)
                raw += struct.pack("<If8f", 1, 0.5, 1, 2, 3, 4, 0, 0, 0, 0)
                if version >= 2:
                    raw += struct.pack("<f", 1.25)
                if version >= 3:
                    raw += struct.pack("<I", 1)
                if version >= 4:
                    raw += struct.pack("<I", 2)
                if version == 7:
                    raw += struct.pack("<I", 1)
                if version >= 4:
                    raw += struct.pack("<I", 15)
                if version >= 5:
                    raw += struct.pack("<II", 1, 99)
                if version >= 6:
                    raw += struct.pack("<IfHHI", 1, 0.5, 0, 2, 2) + b"hi"
                inp = Path(folder) / f"v{version}.ska"
                outp = Path(folder) / f"v{version}_out.ska"
                inp.write_bytes(raw)
                s = ska_defs.SKA().read(str(inp))
                self.assertEqual(s.type, version)
                if version == 1:
                    self.assertEqual((s.duration, s.repeat, s.stutter_mode), (1.0, 1, 2))
                if version == 7:
                    self.assertEqual(s.completeness, 1)
                s.write(str(outp))
                self.assertEqual(outp.read_bytes(), raw)


class FxbAndUtilityRegressionTests(unittest.TestCase):
    def setUp(self):
        self._vec = base.Vector
        base.Vector = tuple

    def tearDown(self):
        base.Vector = self._vec

    def test_fxb_pre_element_material_block_and_string_length_sync(self):
        # NodeLink followed directly by MAT (0xF84D4154) then Element start (0xF8E7EAA7)
        link = struct.pack("<3I", 0xF82D712E, 1, 0) + struct.pack("<7I", 0, 0, 0, 0, 0, 0, 0)
        mat = struct.pack("<4I", 0xF84D4154, 0, 0, 0xF876E2D0)
        elem = (
            struct.pack("<3I", 0xF8E7EAA7, 1, 4) + b"Node"
            + struct.pack("<3I", 0xF8534D4D, 1, 5) + b"a.drs"
            + struct.pack("<3I", 0xF8E75E2D, 0xF876E2D0, 0xF8E2DE2D)
        )
        root = fxb_defs.SpecialEffect()
        stream = file_io.FileReader(link + mat + elem + struct.pack("<2I", 0xF8E2DE2D, 0xF8E2DE2D))
        fxb_defs.Element().read(stream, root, [0] * 16, 1)
        self.assertEqual(len(root.children), 1)
        self.assertEqual(root.children[0].name, "Node")
        self.assertEqual(len(root.children[0].materials), 1)

        # String length sync when editing FXB element fields
        snd = fxb_defs.Sound(sound_file="sound/länger.xml")
        out = BytesIO()
        snd.write(out)
        self.assertEqual(len(out.getvalue()), snd.size())
        self.assertEqual(fxb_defs.Sound().read(BytesIO(out.getvalue())).sound_file, "sound/länger.xml")

    def test_update_mesh_file_root_reference_handles_slot0_and_any_stream_index(self):
        src = ROOT / "sr_impex/utilities/drs_utility.py"
        tree = ast.parse(src.read_text(encoding="utf8"))
        fn_nodes = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "update_mesh_file_root_reference"]
        ns = {"CDspMeshFile": mesh_defs.CDspMeshFile, "List": list, "Dict": dict}
        exec(compile(ast.Module(body=fn_nodes, type_ignores=[]), str(src), "exec", flags=__future__.annotations.compiler_flag), ns)
        skin_stream = mesh_defs.MeshData(revision=12, vertex_size=8, vertices=[
            mesh_defs.Vertex(raw_weights=[0, 0, 0, 0], bone_indices=[-1, -1, -1, -1]),
            mesh_defs.Vertex(raw_weights=[255, 0, 0, 0], bone_indices=[2, -1, -1, -1]),
        ])
        # Skinning stream at index 1 (e.g. 0x28001 + 12 color+skin layout, no index 2!)
        m = mesh_defs.BattleforgeMesh(vertex_count=2, mesh_count=2, mesh_data=[
            mesh_defs.MeshData(revision=0x28001, vertex_size=24),
            skin_stream,
        ])
        mf = mesh_defs.CDspMeshFile(mesh_count=1, meshes=[m])
        ns["update_mesh_file_root_reference"](mf, [{"root_ref": 3}])
        self.assertEqual(skin_stream.vertices[0].bone_indices, [3, 3, 3, 3])
        self.assertEqual(skin_stream.vertices[1].bone_indices, [2, 3, 3, 3])


if __name__ == "__main__":
    unittest.main()
