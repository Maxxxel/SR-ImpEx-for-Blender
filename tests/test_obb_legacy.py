"""Native legacy heap conversion and exact preservation of discarded words."""
from io import BytesIO
from pathlib import Path
import importlib,struct,tempfile,unittest
from test_chunk_metadata import chunk,drs,tools
obb=importlib.import_module('sr_impex.definitions.obb_definitions')
editing=importlib.import_module('sr_impex.utilities.resource_editing')


class LegacyGeometryTests(unittest.TestCase):
    def test_legacy_heap_and_triangle_versions(self):
        nodes=[]
        for index in range(64):
            present=index in (1,4)
            nodes.append(struct.pack('<12f4I',1,0,0,0,1,0,0,0,1,index,0,0,
                int(present),0,0,1 if present else 0))
        triangle=struct.pack('<2I4H',0x11223344,0x55667788,2,3,4,0xabcd)
        for version in (1,2):
            raw=struct.pack('<2I',1845540702,version)+b''.join(nodes)
            if version==2:raw+=struct.pack('<I',1)+triangle
            stream=BytesIO(raw+b'NEXT');tree=obb.CGeoOBBTree().read(stream)
            self.assertEqual(stream.read(),b'NEXT')
            self.assertEqual(tree.obb_nodes[0].first_child_index,1)
            self.assertEqual(tree.obb_nodes[0].second_child_index,0)
            self.assertEqual(tree.obb_nodes[1].second_child_index,4)
            self.assertEqual(tree.obb_nodes[4].node_depth,2)
            self.assertEqual(tools.payload_bytes(tree),raw)
            if version==2:self.assertEqual(tree.faces[0].indices,[2,3,4])
            tree.version=3
            modern=obb.CGeoOBBTree().read(BytesIO(tools.payload_bytes(tree)))
            self.assertEqual(modern.matrix_count,64)
            self.assertEqual(modern.obb_nodes[1].second_child_index,4)

    def test_zero_byte_optional_tree_does_not_read_next_payload(self):
        raw=chunk([(-933519637,b'CGeoOBBTree',b'')])
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'empty.drs';path.write_bytes(raw)
            self.assertIsNone(drs.DRS().read(str(path)).cgeo_obb_tree)

    def test_unsupported_legacy_effect_graph_retains_source_bytes(self):
        payload=struct.pack('<H',5)+b'opaque legacy event graph'
        raw=chunk([(688490554,b'EffectSet',payload)])
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'legacy.drs';path.write_bytes(raw)
            parsed=drs.DRS().read(str(path))
            self.assertEqual(parsed.effect_set_raw,payload)
            root={'_bmg_source_container':tools.snapshot(raw)}
            replacement=chunk([(688490554,b'EffectSet',struct.pack('<H',12))])
            retained=editing.preserve_opaque_nodes(replacement,root)
            entry=next(e for e in tools.container_nodes(retained)[-1].values() if e[0]=='EffectSet')
            self.assertEqual(retained[entry[1]:entry[1]+entry[2]],payload)


if __name__=='__main__':unittest.main()
