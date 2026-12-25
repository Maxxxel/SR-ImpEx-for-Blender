"""
OBB (Oriented Bounding Box) tree class definitions for DRS files.

This module contains classes related to OBB tree data structures:
- OBBNode: Individual oriented bounding box node with children and triangle info
- CGeoOBBTree: Complete OBB tree with nodes and face data
"""
from __future__ import annotations

from dataclasses import dataclass, field
from io import BytesIO
from struct import pack, unpack
from typing import BinaryIO, List

from sr_impex.definitions.base_types import (
    CMatCoordinateSystem,
    Face,
)


@dataclass(eq=False, repr=False)
class OBBNode:
    oriented_bounding_box: CMatCoordinateSystem = field(
        default_factory=CMatCoordinateSystem
    )
    first_child_index: int = 0
    second_child_index: int = 0
    skip_pointer: int = 0
    node_depth: int = 0
    triangle_offset: int = 0
    total_triangles: int = 0

    def read(self, file: BinaryIO) -> "OBBNode":
        self.oriented_bounding_box = CMatCoordinateSystem().read(file)
        (
            self.first_child_index,
            self.second_child_index,
            self.skip_pointer,
            self.node_depth,
            self.triangle_offset,
            self.total_triangles,
        ) = unpack("4H2I", file.read(16))
        return self

    def write(self, file: BinaryIO) -> None:
        self.oriented_bounding_box.write(file)
        file.write(
            pack(
                "4H2I",
                self.first_child_index,
                self.second_child_index,
                self.skip_pointer,
                self.node_depth,
                self.triangle_offset,
                self.total_triangles,
            )
        )

    def size(self) -> int:
        return self.oriented_bounding_box.size() + 16


@dataclass(eq=False, repr=False)
class CGeoOBBTree:
    magic: int = 1845540702
    version: int = 3
    matrix_count: int = 0
    obb_nodes: List[OBBNode] = field(default_factory=list)
    triangle_count: int = 0
    faces: List[Face] = field(default_factory=list)

    def read(self, file: BinaryIO) -> "CGeoOBBTree":
        self.magic,self.version=unpack('<2I',file.read(8))
        if self.magic!=1845540702 or self.version not in (1,2,3):
            raise ValueError(f'Unsupported OBB tree signature/version: {self.magic:08X}/{self.version}')
        if self.version in (1,2):
            raw=file.read(4096)
            if len(raw)!=4096:raise EOFError('Truncated legacy OBB node block')
            self._legacy_node_bytes=raw
            self.matrix_count=64
            self.obb_nodes=[OBBNode().read(BytesIO(raw[i*64:(i+1)*64])) for i in range(64)]
            # Native 100E69B0: heap children are occupied when either of their
            # two presence words is nonzero. Preserve raw words separately.
            for i,node in enumerate(self.obb_nodes):
                node.first_child_index=node.second_child_index=node.skip_pointer=node.node_depth=0
            for i in range(31):
                node=self.obb_nodes[i]
                for attr,index in (('first_child_index',i*2+1),('second_child_index',i*2+2)):
                    if any(unpack('<2I',raw[index*64+48:index*64+56])):
                        setattr(node,attr,index);self.obb_nodes[index].node_depth=node.node_depth+1
            def skip(index,next_index):
                node=self.obb_nodes[index];node.skip_pointer=next_index
                if node.first_child_index:skip(node.first_child_index,node.second_child_index or next_index)
                if node.second_child_index:skip(node.second_child_index,next_index)
            skip(0,0)
            self.triangle_count=unpack('<I',file.read(4))[0] if self.version==2 else 0
            self._legacy_triangles=file.read(self.triangle_count*16)
            if len(self._legacy_triangles)!=self.triangle_count*16:raise EOFError('Truncated legacy OBB triangles')
            self.faces=[Face(indices=list(unpack('<3H',self._legacy_triangles[i*16+8:i*16+14]))) for i in range(self.triangle_count)]
            self._legacy_snapshot=self._snapshot()
            return self
        self.matrix_count=unpack('<I',file.read(4))[0]
        self.obb_nodes = [OBBNode().read(file) for _ in range(self.matrix_count)]
        self.triangle_count = unpack("<I", file.read(4))[0]
        self.faces = [Face().read(file) for _ in range(self.triangle_count)]
        return self

    def write(self, file: BinaryIO) -> None:
        if self.magic != 1845540702:
            raise ValueError(f'Unsupported OBB tree signature: {self.magic:08X}')
        if self.version in (1,2):
            if not hasattr(self,'_legacy_snapshot') or self._snapshot()!=self._legacy_snapshot:
                raise ValueError('Changed legacy OBB data must be exported as version 3')
            file.write(pack('<2I',self.magic,self.version));file.write(self._legacy_node_bytes)
            if self.version==2:
                file.write(pack('<I',len(self.faces)));file.write(self._legacy_triangles)
            return
        if self.version!=3:raise ValueError(f'Unsupported OBB tree version {self.version}')
        self.matrix_count=len(self.obb_nodes);self.triangle_count=len(self.faces)
        file.write(pack("<3I", self.magic, self.version, self.matrix_count))
        for obb_node in self.obb_nodes:
            obb_node.write(file)
        file.write(pack("<I", self.triangle_count))
        for face in self.faces:
            face.write(file)

    def size(self) -> int:
        if self.version in (1,2):return 4104+(4+16*len(self.faces) if self.version==2 else 0)
        return (
            16
            + sum(obb_node.size() for obb_node in self.obb_nodes)
            + sum(face.size() for face in self.faces)
        )

    def _snapshot(self):
        stream=BytesIO()
        for node in self.obb_nodes:node.write(stream)
        for face in self.faces:face.write(stream)
        return stream.getvalue()
