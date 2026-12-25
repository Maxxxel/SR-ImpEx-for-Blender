from __future__ import annotations

from dataclasses import dataclass, field
from io import BytesIO
from pathlib import Path
from struct import pack, unpack
from typing import Dict, Optional, Tuple

from sr_impex.core.file_io import FileReader
from sr_impex.definitions.base_types import BaseContainer,ExportError,Node,NodeInformation,RootNode,RootNodeInformation, _auto_wrap_all_write_methods, error_context
from sr_impex.definitions.enums import WriteOrder, InformationIndices
from sr_impex.definitions.fxb_definitions import FxMaster
from sr_impex.definitions.mesh_definitions import CGeoMesh, CDspMeshFile
from sr_impex.definitions.skeleton_definitions import CSkSkeleton,CSkSkinInfo,CDspJointMap
from sr_impex.definitions.collision_definitions import CollisionShape
from sr_impex.definitions.obb_definitions import CGeoOBBTree
from sr_impex.definitions.locator_definitions import CDrwLocatorList
from sr_impex.definitions.resource_definitions import (
    CGeoPrimitiveContainer,
    CPhyInertia,
    CPhyMaterial,
    DrwResourceMeta,
)
from sr_impex.definitions.animation_definitions import AnimationSet, AnimationTimings
from sr_impex.definitions.effect_definitions import EffectSet

LEGACY_DRS_MAGIC = 0x64727273  # 'drrs' (CDrwResource::StreamedConstructOld)


@dataclass(eq=False, repr=False)
class DRS(BaseContainer):
    """DRS (DirectResource System) file format for models"""
    animation_set_node: Node = None
    cdsp_mesh_file_node: Node = None
    cgeo_mesh_node: Node = None
    csk_skin_info_node: Node = None
    csk_skeleton_node: Node = None
    animation_timings_node: Node = None
    cdsp_joint_map_node: Node = None
    cgeo_obb_tree_node: Node = None
    drw_resource_meta_node: Node = None
    cgeo_primitive_container_node: Node = None
    collision_shape_node: Node = None
    effect_set_node: Node = None
    cdrw_locator_list_node: Node = None
    fx_master_node: Node = None
    animation_set: AnimationSet = None
    cdsp_mesh_file: CDspMeshFile = None
    cgeo_mesh: CGeoMesh = None
    csk_skin_info: CSkSkinInfo = None
    csk_skeleton: CSkSkeleton = None
    cdsp_joint_map: CDspJointMap = None
    cgeo_obb_tree: CGeoOBBTree = None
    drw_resource_meta: DrwResourceMeta = None
    cgeo_primitive_container: CGeoPrimitiveContainer = None
    collision_shape: CollisionShape = None
    cdrw_locator_list: CDrwLocatorList = None
    effect_set: EffectSet = None
    animation_timings: AnimationTimings = None
    fx_master: "FxMaster" = None
    collision_mesh: Optional[CGeoMesh] = None
    occlusion_mesh: Optional[CGeoMesh] = None
    collision_obb_tree: Optional[CGeoOBBTree] = None
    physic_material: Optional[CPhyMaterial] = None
    physic_inertia: Optional[CPhyInertia] = None
    physic_volume_raw: Optional[bytes] = None
    drw_resource_meta_raw: Optional[bytes] = None
    unknown_nodes: Dict[int, Tuple[str, bytes]] = field(default_factory=dict)
    locator_source_name: str = "CDrwLocatorList"
    legacy_format: bool = False

    def __post_init__(self):
        self.nodes = [RootNode()]
        if self.model_type is not None:
            model_struct = InformationIndices[self.model_type]
            # Prefill the node_informations with the RootNodeInformation and empty NodeInformations
            self.node_informations = [
                RootNodeInformation(node_information_count=len(model_struct))
            ]
            self.node_count = len(model_struct) + 1
            for _ in range(len(model_struct)):
                self.node_informations.append(NodeInformation())

            for index, (node_name, info_index) in enumerate(model_struct.items()):
                node = Node(info_index, node_name)
                self.nodes.append(node)
                node_info = NodeInformation(identifier=index + 1, node_name=node_name)
                # Fix for missing node_size as size is 0 and not Note for CGeoPrimitiveContainer
                if node_name == "CGeoPrimitiveContainer":
                    node_info.node_size = 0
                self.node_informations[info_index] = node_info
            self.link_collision_primitive_child()

    def push_node_infos(self, class_name: str, data_object: object):
        # Get the right node from self.node_informations
        for node_info in self.node_informations:
            if node_info.node_name == class_name:
                node_info.data_object = data_object
                node_info.node_size = data_object.size()
                break

    def update_offsets(self):
        self.data_offset = 20
        for node_name in WriteOrder[self.model_type]:
            # get the right node_infortmation froms self.node_informations
            node_information = next(
                (
                    node_info
                    for node_info in self.node_informations
                    if node_info.node_name == node_name
                ),
                None,
            )
            node_information.offset = self.data_offset
            self.data_offset += node_information.node_size

    def read(self, file_name: str) -> "DRS":
        reader = FileReader(file_name)
        try:
            return self._read_stream(reader)
        finally:
            reader.close()

    def _reset_parsed_state(self) -> None:
        self.nodes = [RootNode()]
        self.node_informations = [RootNodeInformation()]
        self.legacy_format = False
        self.cdrw_locator_list = None
        self.effect_set_raw = None
        self.__dict__.pop("unsupported_effect_set_version", None)
        self.drw_resource_meta_raw = None
        self.__dict__.pop("unsupported_drw_resource_meta_version", None)
        self.gd_locator_list_raw = None
        self.collision_mesh = None
        self.occlusion_mesh = None
        self.collision_obb_tree = None
        self.physic_material = None
        self.physic_inertia = None
        self.physic_volume_raw = None
        self.unknown_nodes = {}
        self.locator_source_name = "CDrwLocatorList"

    def _read_legacy_stream(self, reader) -> "DRS":
        """Read legacy FourCC DRS container (magic 0x64727273 / 'drrs')."""
        self.legacy_format = True
        self.number_of_models = unpack("<I", reader.read(4))[0]
        self.node_count = 1
        while True:
            hdr = reader.read(12)
            if len(hdr) < 4:
                break
            fourcc = unpack("<I", hdr[:4])[0]
            if fourcc == 0x454F462E:  # '.EOF'
                break
            if len(hdr) != 12:
                raise EOFError("Truncated legacy DRS chunk header")
            _, chunk_size, extra = unpack("<3I", hdr)
            payload = reader.read(chunk_size)
            if len(payload) != chunk_size:
                raise EOFError(f"Truncated legacy DRS chunk 0x{fourcc:08X}")
            stream = BytesIO(payload)
            if fourcc == 0x6D657368:  # 'mesh'
                self.cdsp_mesh_file = CDspMeshFile().read(stream)
            elif fourcc == 0x6A6F696E:  # 'join'
                self.cdsp_joint_map = CDspJointMap().read(stream)
            elif fourcc == 0x67656F6D:  # 'geom'
                if self.cgeo_mesh is None:
                    self.cgeo_mesh = CGeoMesh().read(stream)
                elif self.collision_mesh is None:
                    self.collision_mesh = CGeoMesh().read(stream)
            elif fourcc == 0x736B696E:  # 'skin'
                self.csk_skin_info = CSkSkinInfo().read(stream)
            elif fourcc == 0x736B656C:  # 'skel'
                self.csk_skeleton = CSkSkeleton().read(stream)
            elif fourcc == 0x6C6F6361:  # 'loca'
                self.cdrw_locator_list = CDrwLocatorList().read(stream)
            elif fourcc == 0x6D657461:  # 'meta'
                if chunk_size >= 4:
                    cls_id = unpack("<I", payload[:4])[0]
                    self.drw_resource_meta = DrwResourceMeta(version=1, unknown=cls_id, hash="")
            elif fourcc == 0x61736574:  # 'aset' (skipped by engine)
                continue
            else:
                self.unknown_nodes[len(self.unknown_nodes) + 1] = (f"0x{fourcc:08X}", payload)
        return self

    def _read_stream(self, reader) -> "DRS":
        # Reusing a parser must not retain nodes or locators from its last model.
        self._reset_parsed_state()
        node_information_map = {
            -475734043: "animation_set_node",
            -1900395636: "cdsp_mesh_file_node",
            100449016: "cgeo_mesh_node",
            -761174227: "csk_skin_info_node",
            -2110567991: "csk_skeleton_node",
            -1403092629: "animation_timings_node",
            -1340635850: "cdsp_joint_map_node",
            -933519637: "cgeo_obb_tree_node",
            -183033339: "drw_resource_meta_node",
            1396683476: "cgeo_primitive_container_node",
            268607026: "collision_shape_node",
            688490554: "effect_set_node",
            735146985: "cdrw_locator_list_node",
            -196433635: "gd_locator_list_node",
            -1424862619: "fx_master_node",
        }
        for attribute in node_information_map.values():
            setattr(self, attribute, None)
            if hasattr(self, attribute.removesuffix("_node")):
                setattr(self, attribute.removesuffix("_node"), None)

        first_word_raw = reader.read(4)
        if len(first_word_raw) != 4:
            raise TypeError("Truncated DRS header")
        self.magic = unpack("<i", first_word_raw)[0]
        if (self.magic & 0xFFFFFFFF) == LEGACY_DRS_MAGIC:
            return self._read_legacy_stream(reader)

        rest = reader.read(16)
        if len(rest) != 16:
            raise TypeError("Truncated DRS header")
        (
            self.number_of_models,
            self.node_information_offset,
            self.node_hierarchy_offset,
            self.node_count,
        ) = unpack("<iiiI", rest)

        if self.magic != -981667554 or self.chunk_file_version != 1 or self.node_count < 1:
            raise TypeError(
                f"This is not a valid file. Magic: {self.magic}, NodeCount: {self.node_count}"
            )

        # Read Node Informations
        reader.seek(self.node_information_offset)
        self.node_informations[0] = RootNodeInformation().read(reader)

        for _ in range(self.node_count - 1):
            node_info = NodeInformation().read(reader)
            if node_info.magic in node_information_map:
                # Avoid letting a child node clobber a root node's slot reference.
                parent = unpack("<i", pack("4b", *node_info.spacer[:4]))[0]
                if parent == 0 or node_info.magic == 268607026:
                    setattr(self, node_information_map[node_info.magic], node_info)
            self.node_informations.append(node_info)

        # Read Node Hierarchy
        reader.seek(self.node_hierarchy_offset)
        self.nodes[0] = RootNode().read(reader)

        node_map = {
            "AnimationSet": "animation_set_node",
            "CDspMeshFile": "cdsp_mesh_file_node",
            "CGeoMesh": "cgeo_mesh_node",
            "CSkSkinInfo": "csk_skin_info_node",
            "CSkSkeleton": "csk_skeleton_node",
            "AnimationTimings": "animation_timings_node",
            "CDspJointMap": "cdsp_joint_map_node",
            "CGeoOBBTree": "cgeo_obb_tree_node",
            "DrwResourceMeta": "drw_resource_meta_node",
            "CGeoPrimitiveContainer": "cgeo_primitive_container_node",
            "collisionShape": "collision_shape_node",
            "EffectSet": "effect_set_node",
            "CDrwLocatorList": "cdrw_locator_list_node",
            "CGdLocatorList": "gd_locator_list_node",
            "FxMaster": "fx_master_node",
        }

        for _ in range(self.node_count - 1):
            node = Node().read(reader)
            if not 0 < node.info_index < self.node_count:
                raise ValueError(f"DRS hierarchy references invalid node-info index {node.info_index}")
            self.node_informations[node.info_index].node_name = node.name
            if node.name in node_map:
                parent = self.parent_index(node.info_index)
                if parent == 0 or (
                    node.name == "collisionShape"
                    and self.is_collision_primitive_child(node.info_index)
                ):
                    setattr(self, node_map[node.name], node)
            self.nodes.append(node)

        for node in self.nodes[1:]:
            node_info = self.node_informations[node.info_index]
            if node_info is None:
                raise TypeError(f"Node {node.name} not found")

            # Optional zero-byte entries are present in shipped BF assets.
            # Their offset can point at the next payload, not at an OBB header.
            if node_info.node_size == 0:
                continue

            parent_idx = self.parent_index(node.info_index)
            parent_magic = (
                self.node_informations[parent_idx].magic
                if 0 < parent_idx < len(self.node_informations)
                else 0
            )

            # The engine opens a path, not a globally unique node name.
            # Non-root children must never overwrite root-level blocks.
            if parent_idx != 0:
                reader.seek(node_info.offset)
                if self.is_collision_primitive_child(node.info_index):
                    self.collision_shape = CollisionShape().read(reader)
                elif parent_magic == 100449016:  # CGeoMesh child
                    if node.name == "occlusionShape" or node_info.magic == -280278797:
                        self.occlusion_mesh = CGeoMesh().read(reader)
                    elif node.name in ("collisionShape", "CGeoMesh") or node_info.magic == 268607026:
                        self.collision_mesh = CGeoMesh().read(reader)
                    else:
                        self.unknown_nodes[node.info_index] = (node.name, reader.read(node_info.node_size))
                elif parent_magic == -933519637:  # CGeoOBBTree child
                    if node.name in ("collisionShape", "CGeoOBBTree") or node_info.magic == 268607026:
                        self.collision_obb_tree = CGeoOBBTree().read(reader)
                    else:
                        self.unknown_nodes[node.info_index] = (node.name, reader.read(node_info.node_size))
                else:
                    self.unknown_nodes[node.info_index] = (node.name, reader.read(node_info.node_size))
                continue

            reader.seek(node_info.offset)

            if node.name == "FxMaster":
                self.fx_master = FxMaster().read(reader)
                continue

            if node.name == "PhysicMaterial":
                self.physic_material = CPhyMaterial().read(reader)
                continue

            if node.name == "PhysicInertia":
                self.physic_inertia = CPhyInertia().read(reader)
                continue

            if node.name == "PhysicVolume":
                payload = reader.read(node_info.node_size)
                if len(payload) != node_info.node_size:
                    raise ValueError("Truncated PhysicVolume payload")
                self.physic_volume_raw = payload
                continue

            if node.name == "CGdLocatorList":
                # Defer fallback selection until every modern node was read.
                self.gd_locator_list_raw = reader.read(node_info.node_size)
                if len(self.gd_locator_list_raw) != node_info.node_size:
                    raise ValueError("Truncated CGdLocatorList payload")
                continue

            if node.name == "CDrwLocatorList":
                payload = reader.read(node_info.node_size)
                stream = BytesIO(payload)
                self.cdrw_locator_list = CDrwLocatorList().read(stream)
                if stream.tell() != node_info.node_size:
                    raise ValueError("Unparsed bytes in CDrwLocatorList")
                continue

            if node.name == "EffectSet":
                payload = reader.read(node_info.node_size)
                version = unpack("<H", payload[:2])[0]
                if version not in (10, 11, 12):
                    self.effect_set_raw = payload
                    self.unsupported_effect_set_version = version
                    continue
                self.effect_set = EffectSet().read(BytesIO(payload))
                continue

            if node.name == "DrwResourceMeta":
                payload = reader.read(node_info.node_size)
                if len(payload) != node_info.node_size:
                    raise ValueError("Truncated DrwResourceMeta payload")
                version = unpack("<I", payload[:4])[0] if len(payload) >= 4 else -1
                if version not in (0, 1):
                    # Retail BattleForge.exe skips non-v1 DrwResourceMeta without failing.
                    self.drw_resource_meta_raw = payload
                    self.unsupported_drw_resource_meta_version = version
                    self.drw_resource_meta = DrwResourceMeta(
                        version=version, unknown=0, hash="", _opaque_raw=payload
                    )
                    continue
                stream = BytesIO(payload)
                meta = DrwResourceMeta().read(stream)
                if version == 0 and stream.tell() < len(payload):
                    meta._trailing_bytes = payload[stream.tell():]
                self.drw_resource_meta = meta
                continue

            if node.name == "collisionShape":
                # Root-level collisionShape without a CGeoPrimitiveContainer parent is not a primitive container child.
                self.unknown_nodes[node.info_index] = (node.name, reader.read(node_info.node_size))
                continue

            attr = node_map.get(node.name)
            if attr is None:
                payload = reader.read(node_info.node_size)
                self.unknown_nodes[node.info_index] = (node.name, payload)
                continue

            node_attr = attr.removesuffix("_node")
            setattr(self, node_attr, globals()[node.name]().read(reader))

        self.locator_source_name = "CDrwLocatorList"
        if self.cdrw_locator_list is None and self.gd_locator_list_raw is not None:
            stream = BytesIO(self.gd_locator_list_raw)
            self.cdrw_locator_list = CDrwLocatorList().read(stream)
            if stream.tell() != len(self.gd_locator_list_raw):
                raise ValueError("Unparsed bytes in CGdLocatorList")
            self.locator_source_name = "CGdLocatorList"
        return self

    def save(self, file_name: str):
        # Construct and validate first; a missing resource must not truncate a file.
        Path(file_name).write_bytes(self.to_bytes())

    def to_bytes(self) -> bytes:
        """Serialize a generated DRS using actual payload sizes on every call."""
        writer = BytesIO()
        try:
            if self.model_type not in WriteOrder:
                raise ValueError('Choose an export model type before generating a DRS')
            if self.chunk_file_version != 1:
                raise ValueError('Only chunk file version 1 is supported')
            payloads = []
            for node_name in WriteOrder[self.model_type]:
                info = next((ni for ni in self.node_informations if ni.node_name == node_name), None)
                if info is None:
                    raise ValueError(f'Missing {node_name} node')
                if node_name == 'CGeoPrimitiveContainer':
                    info.node_size = 0
                    continue
                with error_context(f'{node_name}.write'):
                    payload = BytesIO()
                    info.data_object.write(payload)
                    data = payload.getvalue()
                info.node_size = len(data)
                payloads.append(data)
            self.node_count = len(self.node_informations)
            if len(self.nodes) != self.node_count:
                raise ValueError('DRS node metadata count does not match the node table')
            self.update_offsets()
            self.node_information_offset = self.data_offset
            self.node_hierarchy_offset = self.node_information_offset + self.node_count * 32

            # header
            with error_context("DRS header"):
                writer.write(pack(
                    "iiiiI",
                    self.magic,
                    self.number_of_models,
                    self.node_information_offset,
                    self.node_hierarchy_offset,
                    self.node_count,
                ))

            for payload in payloads:
                writer.write(payload)

            # node infos
            for node_info in self.node_informations:
                with error_context(f"NodeInformation[{node_info.node_name}].write"):
                    node_info.write(writer)

            # hierarchy
            for node in self.nodes:
                with error_context(f"Hierarchy node '{node.name}'.write"):
                    node.write(writer)
            return writer.getvalue()

        except ExportError:
            # bubble normalized errors
            raise
        except Exception as e:
            # normalize anything else
            raise ExportError(f"DRS.save failed: {e}") from e
        finally:
            writer.close()

_auto_wrap_all_write_methods(globals())
