"""Check that invalid index counts cannot desynchronize the DRS reader."""
import importlib.util
import io
from pathlib import Path
import struct
import sys
import types
import unittest

root = Path(__file__).resolve().parents[1]
for name in ('sr_impex', 'sr_impex.definitions'):
    if name not in sys.modules:
        package = types.ModuleType(name)
        package.__path__ = [str(root / name.replace('.', '/'))]
        sys.modules[name] = package
if 'mathutils' not in sys.modules:
    mathutils = types.ModuleType('mathutils')
    mathutils.Vector = type('Vector', (), {})
    mathutils.Matrix = type('Matrix', (), {})
    sys.modules['mathutils'] = mathutils
spec = importlib.util.spec_from_file_location('mesh_definitions_test', root / 'sr_impex/definitions/mesh_definitions.py')
module = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = module
spec.loader.exec_module(module)


class CGeoMeshValidationTests(unittest.TestCase):
    def test_reject_index_count_that_would_shift_vertex_data(self):
        for count in (-1, 1, 2, 4):
            with self.subTest(count=count), self.assertRaisesRegex(ValueError, 'index count'):
                module.CGeoMesh().read(io.BytesIO(struct.pack('<ii', 1, count)))

    def test_valid_empty_mesh(self):
        mesh = module.CGeoMesh().read(io.BytesIO(struct.pack('<iii', 1, 0, 0)))
        self.assertEqual((mesh.index_count, mesh.vertex_count), (0, 0))


class MeshFileHeaderTests(unittest.TestCase):
    def test_legacy_and_versioned_negative_headers_have_no_point_bytes(self):
        sys.modules['sr_impex.definitions.base_types'].Vector = list
        bbox = struct.pack('<6f', 0, 0, 0, 1, 2, 3)
        for header in (struct.pack('<i', 0), struct.pack('<iii', 1314189598, -1, 0)):
            with self.subTest(header=header):
                source = header + bbox
                stream = io.BytesIO(source + b'NEXT')
                mesh = module.CDspMeshFile().read(stream)
                self.assertEqual(stream.read(), b'NEXT')
                self.assertEqual((mesh.some_points[1].x, mesh.some_points[1].y), (1, 0))
                output = io.BytesIO()
                mesh.write(output)
                self.assertEqual(output.getvalue(), source)
                self.assertEqual(mesh.size(), len(source))

    def test_mismatched_mesh_count_is_rejected(self):
        sys.modules['sr_impex.definitions.base_types'].Vector = list
        with self.assertRaisesRegex(ValueError, 'mesh count'):
            module.CDspMeshFile(mesh_count=1).write(io.BytesIO())


class BoundingBoxTests(unittest.TestCase):
    def test_mesh_and_combined_bounds_do_not_include_unrelated_origin(self):
        sys.modules['sr_impex.definitions.base_types'].Vector = list
        lo, hi = module.bounds_from_positions([module.Vector3(2, 3, 4), module.Vector3(5, 7, 8)])
        self.assertEqual((lo.x, lo.y, lo.z), (2, 3, 4))
        self.assertEqual((hi.x, hi.y, hi.z), (5, 7, 8))
        first = module.BattleforgeMesh(bounding_box_lower_left_corner=lo, bounding_box_upper_right_corner=hi)
        second = module.BattleforgeMesh(bounding_box_lower_left_corner=module.Vector3(6, 4, 1),
                                        bounding_box_upper_right_corner=module.Vector3(9, 6, 2))
        lo, hi = module.combined_mesh_bounds([first, second])
        self.assertEqual((lo.x, lo.y, lo.z), (2, 3, 1))
        self.assertEqual((hi.x, hi.y, hi.z), (9, 7, 8))


class VertexStreamTests(unittest.TestCase):
    def test_position_normal_format_2049(self):
        original = struct.pack('<ii6f', 2049, 24, 1, 2, 3, 0, 0, 1)
        stream = module.MeshData().read(io.BytesIO(original), 1)
        self.assertEqual(stream.vertices[0].position, [1, 2, 3])
        self.assertEqual(stream.vertices[0].normal, [0, 0, 1])
        self.assertEqual(stream.vertices[0].tangent, [])
        out = io.BytesIO()
        stream.write(out)
        self.assertEqual(out.getvalue(), original)

    def test_format_163841_preserves_diffuse_and_uv(self):
        vertices = (struct.pack('<3f4B2f', 1, 2, 3, 9, 20, 30, 255, .25, .5)
                    + struct.pack('<3f4B2f', 4, 5, 6, 2, 3, 4, 5, .75, 1))
        original = struct.pack('<ii', 163841, 24) + vertices
        mesh = module.MeshData().read(io.BytesIO(original), 2)
        self.assertEqual(mesh.vertices[0].diffuse, [9, 20, 30, 255])
        self.assertEqual(mesh.vertices[0].texture, [.25, .5])
        self.assertEqual(mesh.vertices[1].position, [4, 5, 6])
        output = io.BytesIO()
        mesh.write(output)
        self.assertEqual(output.getvalue(), original)

    def test_position_uv_format_131073(self):
        original = struct.pack('<ii5f', 131073, 20, 1, 2, 3, .25, .5)
        mesh = module.MeshData().read(io.BytesIO(original), 1)
        self.assertEqual(mesh.vertices[0].position, [1, 2, 3])
        self.assertEqual(mesh.vertices[0].texture, [.25, .5])
        output = io.BytesIO()
        mesh.write(output)
        self.assertEqual(output.getvalue(), original)

    def test_unknown_format_and_invalid_stride_are_rejected(self):
        for revision, stride in ((1234, 24), (163841, 20)):
            with self.subTest(revision=revision), self.assertRaises(ValueError):
                module.MeshData().read(io.BytesIO(struct.pack('<ii', revision, stride)), 1)

    def test_export_rejects_stream_vertex_count_mismatch(self):
        sys.modules['sr_impex.definitions.base_types'].Vector = list
        mesh = module.BattleforgeMesh(vertex_count=1, mesh_count=1,
                                     mesh_data=[module.MeshData(revision=131073, vertex_size=20)])
        with self.assertRaisesRegex(ValueError, 'vertex stream count'):
            mesh.write(io.BytesIO())


class RefractionTests(unittest.TestCase):
    def test_multiple_entries_round_trip_and_edit_last(self):
        original = struct.pack('<iifffifff', 2, 17, .25, .5, .75, 18, 1, 2, 3)
        refraction = module.Refraction().read(io.BytesIO(original))
        self.assertEqual(len(refraction.entries), 2)
        self.assertEqual(refraction.rgb, [1, 2, 3])
        out = io.BytesIO()
        refraction.write(out)
        self.assertEqual(out.getvalue(), original)
        self.assertEqual(refraction.size(), len(original))
        refraction.rgb = [4, 5, 6]
        out = io.BytesIO()
        refraction.write(out)
        self.assertEqual(out.getvalue()[:20], original[:20])
        self.assertEqual(struct.unpack('<3f', out.getvalue()[-12:]), (4, 5, 6))

    def test_missing_preserved_entries_are_rejected(self):
        with self.assertRaises(ValueError):
            module.Refraction(length=2).write(io.BytesIO())


class MaterialStringTests(unittest.TestCase):
    def test_multiple_raw_strings_round_trip_and_leave_following_block(self):
        encoded = struct.pack('<I', 2) + struct.pack('<I', 3) + b'abc' + struct.pack('<I', 2) + b'\xff\x00'
        stream = io.BytesIO(encoded + b'NEXT')
        block = module.EmptyString().read(stream)
        self.assertEqual(block.entries, [b'abc', b'\xff\x00'])
        self.assertEqual(stream.read(), b'NEXT')
        output = io.BytesIO()
        block.write(output)
        self.assertEqual(output.getvalue(), encoded)
        self.assertEqual(block.size(), len(encoded))

    def test_truncated_string_is_rejected(self):
        with self.assertRaises(EOFError):
            module.EmptyString().read(io.BytesIO(struct.pack('<II', 1, 3) + b'a'))

    def test_texture_bias_preserves_binary_float(self):
        texture = module.Texture(identifier=1, name='a')
        texture.texture_bias = 1.5
        stream = io.BytesIO()
        texture.write(stream)
        result = module.Texture().read(io.BytesIO(stream.getvalue()))
        self.assertEqual(result.texture_bias, 1.5)
        self.assertEqual(result.spacer, struct.unpack('<i', struct.pack('<f', 1.5))[0])


class FlowTests(unittest.TestCase):
    def test_one_entry_is_consumed_and_round_trips(self):
        sys.modules['sr_impex.definitions.base_types'].Vector = list
        original = struct.pack('<ii4f', 1, 1668707377, .25, .75, 5, 0)
        stream = io.BytesIO(original + b'NEXT')
        flow = module.Flow().read(stream)
        self.assertEqual(stream.read(), b'NEXT')
        self.assertEqual(flow.max_flow_speed.x, .25)
        output = io.BytesIO()
        flow.write(output)
        self.assertEqual(output.getvalue(), original)
        self.assertEqual(flow.size(), len(original))

    def test_unknown_entry_is_preserved(self):
        sys.modules['sr_impex.definitions.base_types'].Vector = list
        original = struct.pack('<ii4f', 1, 987654, 1, 2, 3, 4)
        flow = module.Flow().read(io.BytesIO(original))
        output = io.BytesIO()
        flow.write(output)
        self.assertEqual(output.getvalue(), original)


class MaterialVariantTests(unittest.TestCase):
    def test_nonempty_material_strings_do_not_shift_following_flow(self):
        sys.modules['sr_impex.definitions.base_types'].Vector = list
        mesh = module.BattleforgeMesh(material_parameters=-86061050)
        mesh.empty_string.entries = [b'one', b'\xfftwo']
        mesh.flow.length = 1
        mesh.flow.entries = [(987, module.Vector4(1, 2, 3, 4))]
        out = io.BytesIO()
        mesh.write(out)
        result = module.BattleforgeMesh().read(io.BytesIO(out.getvalue()))
        self.assertEqual(result.empty_string.entries, [b'one', b'\xfftwo'])
        self.assertEqual(result.flow.entries[0][0], 987)
        self.assertEqual(result.flow.entries[0][1].z, 3)
        self.assertEqual(result.size(), len(out.getvalue()))

    def test_multiple_level_entries_are_consumed_and_preserved(self):
        original = struct.pack('<7i', 6, 0, 1, 2, 3, 4, 5)
        src = io.BytesIO(original + b'NEXT')
        detail = module.LevelOfDetail().read(src)
        self.assertEqual(src.read(), b'NEXT')
        self.assertEqual(detail.levels, [0, 1, 2, 3, 4, 5])
        out = io.BytesIO()
        detail.write(out)
        self.assertEqual(out.getvalue(), original)
        self.assertEqual(detail.size(), len(original))

    def test_texture_name_padding_and_edited_utf8_length(self):
        original = struct.pack('<ii', 42, 8) + b'tex\0\0\0\0\0' + struct.pack('<i', 9)
        texture = module.Texture().read(io.BytesIO(original))
        self.assertEqual(texture.name, 'tex')
        out = io.BytesIO()
        texture.write(out)
        self.assertEqual(out.getvalue(), original)
        self.assertEqual(texture.size(), len(original))
        texture.name = 'ö'
        out = io.BytesIO()
        texture.write(out)
        self.assertEqual(out.getvalue(), struct.pack('<ii', 42, 2) + 'ö'.encode() + struct.pack('<i', 9))
        self.assertEqual(texture.size(), len(out.getvalue()))

    def test_unknown_scalar_parameter_preserves_identifier_and_raw_bits(self):
        original = struct.pack('<iI', 1936745324, 0x7fc01234)
        material = module.Material().read(io.BytesIO(original))
        out = io.BytesIO()
        material.write(out)
        self.assertEqual(out.getvalue(), original)

    def test_every_readable_material_variant_round_trips_and_reports_size(self):
        sys.modules['sr_impex.definitions.base_types'].Vector = list
        for material_type in range(-86061055, -86061049):
            with self.subTest(material_type=material_type):
                mesh = module.BattleforgeMesh(material_parameters=material_type)
                mesh.materials = module.Materials(length=0, materials=[])
                mesh.level_of_detail.length = 0
                mesh.flow.length = 0
                out = io.BytesIO()
                mesh.write(out)
                data = out.getvalue()
                self.assertEqual(mesh.size(), len(data))
                readback = module.BattleforgeMesh().read(io.BytesIO(data))
                result = io.BytesIO()
                readback.write(result)
                self.assertEqual(result.getvalue(), data)


if __name__ == '__main__':
    unittest.main()
