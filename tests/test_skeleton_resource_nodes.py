"""Binary regressions for Ghidra-verified skeleton/resource layouts, without Blender."""
import importlib
import io
from pathlib import Path
import struct
import sys
import types
import unittest

ROOT = Path(__file__).resolve().parents[1]
for name in ('sr_impex', 'sr_impex.definitions', 'sr_impex.utilities', 'sr_impex.core'):
    if name not in sys.modules:
        package = types.ModuleType(name)
        package.__path__ = [str(ROOT / name.replace('.', '/'))]
        sys.modules[name] = package
if 'mathutils' not in sys.modules:
    sys.modules['mathutils'] = types.ModuleType('mathutils')
for name in ('Vector', 'Matrix', 'Quaternion'):
    if not hasattr(sys.modules['mathutils'], name):
        setattr(sys.modules['mathutils'], name, tuple)

base = importlib.import_module('sr_impex.definitions.base_types')
skeleton = importlib.import_module('sr_impex.definitions.skeleton_definitions')
resource = importlib.import_module('sr_impex.definitions.resource_definitions')
locators = importlib.import_module('sr_impex.definitions.locator_definitions')
metadata = importlib.import_module('sr_impex.utilities.skeleton_metadata')


def fixture(version=3):
    data = struct.pack('<III', 0x5ce1e704, version, 3)
    for index, (parent, reverse) in enumerate(((-1, 1), (0, 2), (-1, 0))):
        rows = ((1, 0, 0), (0, 1, 0), (0, 0, 1), (index, 2, 3))
        words = (parent, reverse, -842150451, 123)
        if version == 1:
            data += struct.pack('<Ii', reverse, parent)
            data += b''.join(struct.pack('<3f', *row) for row in rows)
            data += struct.pack('<2i', words[2], words[3])
        else:
            data += b''.join(struct.pack('<3fi', *row, word) for row, word in zip(rows, words))
    data += struct.pack('<I', 3)
    for key, index, name, children in ((100, 2, b'extra_root', ()),
                                       (200, 0, b'root', (1,)), (300, 1, b'child', ())):
        data += struct.pack('<IiI', key, index, len(name)) + name
        data += struct.pack('<I', len(children)) + struct.pack(f'<{len(children)}i', *children)
    if version == 3:
        data += struct.pack('<16f', 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 4, 5, 6, 1)
    return data


class SkeletonTests(unittest.TestCase):
    def setUp(self):
        base.Vector = tuple

    def test_sorted_metadata_reverse_indices_forest_and_raw_words_round_trip(self):
        for version in (1, 2, 3):
            source = fixture(version)
            stream = io.BytesIO(source + b'NEXT')
            parsed = skeleton.CSkSkeleton().read(stream)
            self.assertEqual(stream.read(), b'NEXT')
            output = io.BytesIO()
            parsed.write(output)
            self.assertEqual(output.getvalue(), source)
            self.assertEqual(parsed.size(), len(source))

    def test_names_are_not_ui_normalized_truncated_or_nul_stripped(self):
        name = ('building_frost_fortress_' + 'ä' * 40 + '\0').encode('utf8')
        source = struct.pack('<IiI', 0xdeadbeef, 0, len(name)) + name + struct.pack('<I', 0)
        bone = skeleton.Bone().read(io.BytesIO(source))
        output = io.BytesIO()
        bone.write(output)
        self.assertEqual(output.getvalue(), source)
        self.assertEqual(bone.size(), len(source))

    def test_reject_bad_reverse_reference_and_unsorted_keys(self):
        parsed = skeleton.CSkSkeleton().read(io.BytesIO(fixture()))
        parsed.bone_matrices[0].bone_vertices[1].parent = 0
        with self.assertRaisesRegex(ValueError, 'metadata index'):
            parsed.write(io.BytesIO())
        parsed = skeleton.CSkSkeleton().read(io.BytesIO(fixture()))
        parsed.bones.reverse()
        with self.assertRaisesRegex(ValueError, 'sorted'):
            parsed.write(io.BytesIO())

    def test_reject_unsupported_version_before_consuming_wrong_layout(self):
        with self.assertRaisesRegex(ValueError, 'Unsupported CSkSkeleton version'):
            skeleton.CSkSkeleton().read(io.BytesIO(struct.pack('<III', 0x5ce1e704, 4, 0)))


class ResourceTests(unittest.TestCase):
    def test_v0_v1_and_unrestricted_class_values_round_trip(self):
        name = b'9608A7451B4511DCBD0B001109DD64CE'
        for version, cls in ((0, 0), (1, 0), (1, 1), (1, 1242580), (1, 0xffffffff)):
            source = struct.pack('<I', version)
            if version:
                source += struct.pack('<I', cls)
            source += struct.pack('<I', len(name)) + name
            parsed = resource.DrwResourceMeta().read(io.BytesIO(source))
            self.assertEqual(parsed.resource_class, cls)
            output = io.BytesIO()
            parsed.write(output)
            self.assertEqual(output.getvalue(), source)
            self.assertEqual(parsed.size(), len(source))

    def test_edited_identifier_uses_byte_length(self):
        meta = resource.DrwResourceMeta(hash='ä\0x', length=999)
        output = io.BytesIO()
        meta.write(output)
        self.assertEqual(meta.length, 4)
        self.assertEqual(len(output.getvalue()), meta.size())
        self.assertEqual(resource.DrwResourceMeta().read(io.BytesIO(output.getvalue())).hash, 'ä\0x')

    def test_zero_byte_parent_still_links_to_collision_child(self):
        root = base.RootNodeInformation(node_information_count=3)
        parent = base.NodeInformation(node_name='CGeoPrimitiveContainer')
        sibling = base.NodeInformation(node_name='DrwResourceMeta')
        child = base.NodeInformation(node_name='collisionShape')
        container = base.BaseContainer(node_informations=[root, parent, sibling, child])
        container.link_collision_primitive_child()
        self.assertEqual(root.node_information_count, 2)
        self.assertEqual(struct.unpack('<4i', struct.pack('16b', *parent.spacer)), (0, 3, 1, 0))
        self.assertEqual(struct.unpack('<4i', struct.pack('16b', *child.spacer)), (1, 0, 0, 0))
        self.assertTrue(container.is_collision_primitive_child(3))
        self.assertFalse(container.is_collision_primitive_child(2))
        parent.magic = 100449016  # CGeoMesh/collisionShape is not a primitive array.
        self.assertFalse(container.is_collision_primitive_child(3))


class BoneIdentityTests(unittest.TestCase):
    def test_stable_display_alias_and_original_identity_until_renamed(self):
        class Bone(dict):
            name = ''
        original = 'building_frost_fortress_' + 'long_name_' * 15
        alias = metadata.display_bone_name(original, 0x12345678)
        self.assertLessEqual(len(alias.encode('utf8')), 63)
        self.assertEqual(alias, metadata.display_bone_name(original, 0x12345678))
        bone = Bone({metadata.SOURCE_NAME: original, metadata.SOURCE_KEY: '12345678', metadata.DISPLAY_NAME: alias})
        bone.name = alias
        self.assertEqual(metadata.export_bone_identities([bone], {})[alias], {'name': original, 'key': 0x12345678})
        bone.name = 'renamed'
        self.assertEqual(metadata.export_bone_identities([bone], {})['renamed']['name'], 'renamed')


class LocatorTests(unittest.TestCase):
    def setUp(self):
        # These binary tests use no Blender math operations.
        self._matrix, self._vector = base.Matrix, base.Vector
        base.Matrix = base.Vector = tuple

    def tearDown(self):
        base.Matrix, base.Vector = self._matrix, self._vector

    def test_v4_v5_preserve_names_parents_subids_and_exact_sizes(self):
        matrix = struct.pack('<12f', 1,0,0, 0,1,0, 0,0,1, 2,3,4)
        name = 'effect_ä\0.fxb'.encode('utf8')
        for version in (4,5):
            source = struct.pack('<3I', 0x10ca7025, version, 2)
            for parent, subid in ((-2, 7), (3, 1)):
                source += matrix + struct.pack('<iiI',9,parent,len(name)) + name
                if version==5: source += struct.pack('<i',subid)
            parsed = locators.CDrwLocatorList().read(io.BytesIO(source))
            output = io.BytesIO()
            parsed.write(output)
            self.assertEqual(output.getvalue(),source)
            self.assertEqual(parsed.size(),len(source))
            self.assertEqual(parsed.slocators[0].bone_id,-2)
            self.assertEqual(parsed.slocators[0].sub_id,7 if version==5 else -1)

    def test_legacy_plugin_zero_magic_and_edited_filename_length(self):
        parsed = locators.CDrwLocatorList(magic=0)
        parsed.slocators = [locators.SLocator(file_name='ä', file_name_length=999)]
        parsed.slocators[0].cmat_coordinate_system.matrix.matrix = (1,0,0,0,1,0,0,0,1)
        output = io.BytesIO()
        parsed.write(output)
        self.assertEqual(parsed.length,1)
        self.assertEqual(parsed.slocators[0].file_name_length,2)
        self.assertEqual(parsed.size(),len(output.getvalue()))
        self.assertEqual(locators.CDrwLocatorList().read(io.BytesIO(output.getvalue())).magic,0)


if __name__ == '__main__':
    unittest.main()
