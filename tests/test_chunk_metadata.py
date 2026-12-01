"""Independent byte fixtures for the native two-string chunk metadata layout."""
from io import BytesIO
import importlib
from pathlib import Path
import struct
import tempfile
import unittest
from test_bms import containers, grid

base = importlib.import_module('sr_impex.definitions.base_types')
tools = importlib.import_module('sr_impex.utilities.resource_container')
locators = importlib.import_module('sr_impex.definitions.locator_definitions')
drs = importlib.import_module('sr_impex.definitions.drs_definitions')


def text(value):
    return struct.pack('<I', len(value)) + value


def chunk(records, root_key=b'', root_description=b'root node', texts=None, metadata_first=False):
    """records: (CRC, node key bytes, payload bytes). No product serializer used."""
    count = len(records) + 1
    metadata = struct.pack('<I', 0) + text(root_key) + text(root_description)
    for index, (_, name, _) in enumerate(records, 1):
        metadata += struct.pack('<I', index) + text(name) + text((texts or {}).get(name, b''))
    table = 20
    hierarchy = table + 32 * count if metadata_first else table + 32 * count + sum(len(r[2]) for r in records)
    cursor = hierarchy + len(metadata) if metadata_first else table + 32 * count
    infos = bytes(16) + struct.pack('<4i', -1, 1 if records else 0, len(records), 0)
    payloads = b''
    for index, (crc, _, payload) in enumerate(records, 1):
        infos += struct.pack('<4I4i', crc & 0xffffffff, index, cursor, len(payload), 0, 0, 0, 0)
        cursor += len(payload); payloads += payload
    return (struct.pack('<i4I', -981667554, 1, table, hierarchy, count) + infos
            + (metadata + payloads if metadata_first else payloads + metadata))


MATRIX = struct.pack('<12f', 1, 0, 0, 0, 1, 0, 0, 0, 1, 2, 3, 4)


def locator(version, class_id=8):
    payload = MATRIX
    if version == 1: payload += text(b'discarded\xff\0')
    if version >= 2: payload += struct.pack('<i', class_id)
    if version >= 3: payload += struct.pack('<i', -2)
    if version >= 4: payload += text(b'fire.fxb\0')
    if version >= 5: payload += struct.pack('<i', 7)
    return struct.pack('<3I', 0x10ca7025, version, 1) + payload


class MetadataTests(unittest.TestCase):
    def test_generated_drs_repeated_save_and_failed_save_leave_destination_intact(self):
        value = drs.DRS(model_type='StaticObjectNoCollision')
        # The container builder only needs stream objects; independently supplied
        # bytes make offset tests independent of the mesh serializers.
        class Payload:
            def __init__(self, raw): self.raw = raw
            def write(self, stream): stream.write(self.raw)
            def size(self): return 999  # Serialization must use actual bytes.
        for index, info in enumerate(value.node_informations[1:], 1):
            value.push_node_infos(info.node_name, Payload(bytes([index]) * (index + 1)))
        original = value.to_bytes()
        self.assertEqual(value.to_bytes(), original)
        _, _, _, _, entries = tools.container_nodes(original)
        for _, offset, size in entries.values():
            self.assertEqual(len(original[offset:offset+size]), size)
            self.assertNotEqual(size, 999)
        with tempfile.TemporaryDirectory() as tmp:
            destination = Path(tmp) / 'test.drs'
            value.save(destination); value.save(destination)
            self.assertEqual(destination.read_bytes(), original)
            value.node_informations[1].data_object = None
            with self.assertRaises(base.ExportError): value.save(destination)
            self.assertEqual(destination.read_bytes(), original)

    def test_two_texts_byte_lengths_nuls_and_non_utf8_survive(self):
        raw = struct.pack('<I', 3) + text('ä\0'.encode()) + text(b'author\xff\0text')
        node = base.Node().read(BytesIO(raw))
        output = BytesIO(); node.write(output)
        self.assertEqual(output.getvalue(), raw)
        self.assertEqual(node.size(), len(raw))
        node.description = 'größer'; node.name = 'länger'
        output = BytesIO(); node.write(output)
        self.assertEqual(output.getvalue(), struct.pack('<I', 3) + text(node.name.encode()) + text(node.description.encode()))
        self.assertEqual(node.size(), len(output.getvalue()))
        root_raw = struct.pack('<I', 0) + text(b'root-key\xff\0') + text(b'root description\0')
        root = base.RootNode().read(BytesIO(root_raw))
        output = BytesIO(); root.write(output)
        self.assertEqual(output.getvalue(), root_raw)
        self.assertEqual(root.size(), len(root_raw))

    def test_truncated_text_is_rejected_instead_of_consuming_the_next_node(self):
        with self.assertRaisesRegex(ValueError, 'Truncated node text'):
            base.Node().read(BytesIO(struct.pack('<I', 1) + text(b'name') + struct.pack('<I', 99) + b'x'))

    def test_copy_texts_relocates_payloads_before_and_after_metadata(self):
        original = chunk([(10, b'one', b'old'), (20, b'two', b'unknown')],
                         b'root-key', b'root-description\0', {b'one': b'description\xff'})
        for metadata_first in (True, False):
            target = chunk([(20, b'two', b'KEEP'), (10, b'one', b'NEW GEOMETRY')], metadata_first=metadata_first)
            changed = tools.preserve_node_texts(target, original)
            _, at, _, _, entries = tools.container_nodes(changed)
            stream = BytesIO(changed); stream.seek(at)
            root = base.RootNode().read(stream)
            self.assertEqual(root.key, 'root-key')
            self.assertEqual(root.name, 'root-description\0')
            nodes = [base.Node().read(stream) for _ in range(2)]
            self.assertEqual(nodes[1].description.encode('utf8', errors='surrogateescape'), b'description\xff')
            self.assertEqual({name: changed[start:start+size] for name, start, size in entries.values()},
                             {'two': b'KEEP', 'one': b'NEW GEOMETRY'})
            self.assertEqual(tools.preserve_node_texts(changed, original), changed)

    def test_optional_node_rebuild_preserves_authoring_text(self):
        source = chunk([(120902304, b'StateBasedMeshSet', b'payload')],
                       texts={b'StateBasedMeshSet': b'artist annotation'})
        changed = tools.edit_optional_nodes(source, {'EffectSet': b'new'}, set())
        _, at, count, _, _ = tools.container_nodes(changed)
        stream = BytesIO(changed); stream.seek(at); base.RootNode().read(stream)
        nodes = [base.Node().read(stream) for _ in range(count - 1)]
        self.assertEqual(next(n.description for n in nodes if n.name == 'StateBasedMeshSet'), 'artist annotation')

    def test_header_version_is_not_a_model_count(self):
        value = base.BaseContainer()
        value.chunk_file_version = 1
        self.assertEqual(value.number_of_models, 1)
        raw = bytearray(containers.BMS(state_based_mesh_set=grid.StateBasedMeshSet()).to_bytes())
        struct.pack_into('<I', raw, 4, 2)
        with self.assertRaises(ValueError): tools.container_nodes(raw)
        with self.assertRaises(TypeError): containers.BMS().read_bytes(raw)


class LegacyLocatorTests(unittest.TestCase):
    def setUp(self):
        self.vector, self.matrix = base.Vector, base.Matrix
        base.Vector = base.Matrix = tuple

    def tearDown(self):
        base.Vector, base.Matrix = self.vector, self.matrix

    def test_all_five_versions_keep_stream_boundaries_and_exact_bytes(self):
        for version in range(1, 6):
            raw = locator(version)
            stream = BytesIO(raw + b'NEXT')
            parsed = locators.CDrwLocatorList().read(stream)
            self.assertEqual(stream.read(), b'NEXT')
            output = BytesIO(); parsed.write(output)
            self.assertEqual(output.getvalue(), raw)
            self.assertEqual(parsed.size(), len(raw))
            self.assertEqual(parsed.slocators[0].bone_id, -1 if version < 3 else -2)
            if version == 1: self.assertEqual(parsed.slocators[0].file_name, '')

    def test_native_modern_precedence_and_parser_reuse(self):
        parser = drs.DRS()
        legacy = chunk([(-196433635, b'CGdLocatorList', locator(2, 8))])
        parser.read(legacy)
        self.assertEqual(parser.locator_source_name, 'CGdLocatorList')
        self.assertEqual(parser.cdrw_locator_list.slocators[0].class_id, 8)
        both = chunk([(-196433635, b'CGdLocatorList', locator(2, 8)),
                      (735146985, b'CDrwLocatorList', locator(5, 29))])
        parser.read(both)
        self.assertEqual(parser.locator_source_name, 'CDrwLocatorList')
        self.assertEqual(parser.cdrw_locator_list.slocators[0].class_id, 29)
        self.assertEqual(len(parser.node_informations), 3)
        parser.read(chunk([]))
        self.assertIsNone(parser.cdrw_locator_list)


if __name__ == '__main__':
    unittest.main()
