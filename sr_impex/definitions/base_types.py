from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, field
from struct import calcsize, pack, unpack
from typing import BinaryIO, List, Union
from mathutils import Vector, Matrix

from sr_impex.definitions.enums import MagicValues


class ExportError(RuntimeError):
    """Unified export error that bubbles up to the operator/UI."""



@contextmanager
def error_context(ctx: str):
    """Attach human-readable context to any exception and re-raise as ExportError."""
    try:
        yield
    except ExportError:
        raise
    except Exception as exc:  # pragma: no cover - defensive guard
        raise ExportError(f"{ctx}: {exc}") from exc


def _wrap_write_method(cls):
    """Wrap cls.write(self, file, ...) so any exception becomes ExportError with class/name context."""
    original = getattr(cls, "write", None)
    if not callable(original):
        return

    def wrapped(self, *args, **kwargs):
        try:
            return original(self, *args, **kwargs)
        except ExportError:
            raise
        except Exception as exc:  # pragma: no cover - defensive guard
            ident = None
            for attr in ("name", "id", "mesh_name", "material_name"):
                if hasattr(self, attr):
                    ident = getattr(self, attr)
                    if ident:
                        break
            extra = f" name={ident}" if ident else ""
            raise ExportError(f"{cls.__name__}.write failed{extra}: {exc}") from exc

    setattr(cls, "write", wrapped)


def _auto_wrap_all_write_methods(module_globals: dict):
    """Find all classes defined in this module and wrap their write methods."""
    for _name, obj in list(module_globals.items()):
        if (isinstance(obj, type) and obj.__module__ == module_globals.get("__name__")
                and hasattr(obj, "write") and callable(getattr(obj, "write"))):
            _wrap_write_method(obj)


@dataclass(eq=False, repr=False)
class Face:
    indices: List[int] = field(default_factory=lambda: [0] * 3)

    def read(self, file: BinaryIO) -> "Face":
        self.indices = list(unpack("3H", file.read(6)))
        return self

    def write(self, file: BinaryIO) -> None:
        file.write(pack("3H", *self.indices))

    def size(self) -> int:
        return 6


@dataclass(repr=False)
class Vector4:
    x: float = 0.0
    y: float = 0.0
    z: float = 0.0
    w: float = 0.0
    xyz: Vector = field(default_factory=lambda: Vector((0, 0, 0)))

    def __post_init__(self):
        self.xyz = Vector((self.x, self.y, self.z))

    def read(self, file: BinaryIO) -> "Vector4":
        self.x, self.y, self.z, self.w = unpack("<4f", file.read(16))
        self.xyz = Vector((self.x, self.y, self.z))
        return self

    def write(self, file: BinaryIO) -> None:
        file.write(pack("<4f", self.x, self.y, self.z, self.w))

    def size(self) -> int:
        return 16


@dataclass(repr=False)
class Vector3:
    x: float = 0.0
    y: float = 0.0
    z: float = 0.0
    xyz: Vector = field(default_factory=lambda: Vector((0, 0, 0)))

    def __post_init__(self):
        self.xyz = Vector((self.x, self.y, self.z))

    def read(self, file: BinaryIO) -> "Vector3":
        self.x, self.y, self.z = unpack("3f", file.read(12))
        self.xyz = Vector((self.x, self.y, self.z))
        return self

    def write(self, file: BinaryIO) -> None:
        file.write(pack("3f", self.x, self.y, self.z))

    def size(self) -> int:
        return 12


@dataclass(eq=True, repr=False)
class Matrix4x4:
    matrix: tuple = ((0, 0, 0, 0), (0, 0, 0, 0), (0, 0, 0, 0), (0, 0, 0, 0))

    def read(self, file: BinaryIO) -> "Matrix4x4":
        self.matrix = unpack("16f", file.read(64))
        return self

    def write(self, file: BinaryIO) -> None:
        # read() returns a flat tuple; authored defaults use four rows.
        values = tuple(self.matrix)
        if len(values) == 4:
            values = tuple(value for row in values for value in row)
        if len(values) != 16:
            raise ValueError("Matrix4x4 requires exactly 16 components")
        file.write(pack("<16f", *values))

    def size(self) -> int:
        return 64


@dataclass(eq=True, repr=False)
class Matrix3x3:
    matrix: tuple = ((0, 0, 0), (0, 0, 0), (0, 0, 0))
    math_matrix: Matrix = field(default_factory=lambda: Matrix(((0, 0, 0), (0, 0, 0), (0, 0, 0))))

    def read(self, file: BinaryIO) -> "Matrix3x3":
        self.matrix = unpack("9f", file.read(36))
        self.math_matrix = Matrix(
            (
                (self.matrix[0], self.matrix[1], self.matrix[2]),
                (self.matrix[3], self.matrix[4], self.matrix[5]),
                (self.matrix[6], self.matrix[7], self.matrix[8]),
            )
        )
        return self

    def write(self, file: BinaryIO) -> None:
        # read() returns a flat tuple; authored defaults use three rows.
        values = tuple(self.matrix)
        if len(values) == 3:
            values = tuple(value for row in values for value in row)
        if len(values) != 9:
            raise ValueError("Matrix3x3 requires exactly 9 components")
        file.write(pack("<9f", *values))

    def size(self) -> int:
        return 36


@dataclass(eq=True, repr=False)
class CMatCoordinateSystem:
    matrix: Matrix3x3 = field(default_factory=Matrix3x3)
    position: Vector3 = field(default_factory=Vector3)

    def read(self, file: BinaryIO) -> "CMatCoordinateSystem":
        self.matrix = Matrix3x3().read(file)
        self.position = Vector3().read(file)
        return self

    def write(self, file: BinaryIO) -> None:
        self.matrix.write(file)
        self.position.write(file)

    def size(self) -> int:
        return self.matrix.size() + self.position.size()


def _read_node_text(file: BinaryIO) -> str:
    """Chunk metadata stores byte lengths, including any embedded/trailing NULs."""
    header = file.read(4)
    if len(header) != 4:
        raise ValueError("Truncated node text length")
    length, = unpack("<I", header)
    raw = file.read(length)
    if len(raw) != length:
        raise ValueError("Truncated node text")
    return raw.decode("utf-8", errors="surrogateescape")


def _node_text(value: str) -> bytes:
    return value.encode("utf-8", errors="surrogateescape")


def _write_node_text(file: BinaryIO, value: str) -> int:
    raw = _node_text(value)
    file.write(pack("<I", len(raw)))
    file.write(raw)
    return len(raw)


@dataclass(eq=False, repr=False)
class RootNode:
    identifier: int = 0
    unknown: int = 0
    length: int = field(default=9, init=False)
    name: str = "root node"
    key: str = ""  # First string; name is the root's second text for compatibility.

    def read(self, file: BinaryIO) -> "RootNode":
        self.identifier, = unpack("<I", file.read(4))
        self.key = _read_node_text(file)
        self.name = _read_node_text(file)
        self.unknown, self.length = len(_node_text(self.key)), len(_node_text(self.name))
        return self

    def write(self, file: BinaryIO) -> None:
        file.write(pack("<I", self.identifier))
        self.unknown = _write_node_text(file, self.key)
        self.length = _write_node_text(file, self.name)

    def size(self) -> int:
        return 12 + len(_node_text(self.key)) + len(_node_text(self.name))


@dataclass(eq=False, repr=False)
class Node:
    info_index: int = 0
    length: int = field(default=0, init=False)
    name: str = ""
    zero: int = 0
    description: str = ""  # Second length-prefixed text, not padding.

    def __post_init__(self):
        self.length = len(_node_text(self.name))

    def read(self, file: BinaryIO) -> "Node":
        self.info_index, = unpack("<I", file.read(4))
        self.name = _read_node_text(file)
        self.description = _read_node_text(file)
        self.length = len(_node_text(self.name))
        self.zero = len(_node_text(self.description))
        return self

    def write(self, file: BinaryIO) -> None:
        file.write(pack("<I", self.info_index))
        self.length = _write_node_text(file, self.name)
        self.zero = _write_node_text(file, self.description)

    def size(self) -> int:
        return 12 + len(_node_text(self.name)) + len(_node_text(self.description))


@dataclass(eq=False, repr=False)
class RootNodeInformation:
    zeroes: List[int] = field(default_factory=lambda: [0] * 16)
    neg_one: int = -1
    one: int = 1
    node_information_count: int = 0
    zero: int = 0
    data_object: None = None
    node_size: int = 0
    node_name: str = ""

    def read(self, file: BinaryIO) -> "RootNodeInformation":
        self.zeroes = unpack("16b", file.read(16))
        self.neg_one, self.one, self.node_information_count, self.zero = unpack("iiii", file.read(16))
        return self

    def write(self, file: BinaryIO) -> None:
        file.write(pack("16biiii", *self.zeroes, self.neg_one, self.one, self.node_information_count, self.zero))

    def size(self) -> int:
        return 32

    def update_offset(self, _: int) -> None:  # pragma: no cover - compatibility hook
        pass


@dataclass(eq=False, repr=False)
class NodeInformation:
    magic: int = field(init=False)
    identifier: int = -1
    offset: int = -1
    node_size: int = field(init=False)
    spacer: List[int] = field(default_factory=lambda: [0] * 16)
    node_name: str = ""

    def __post_init__(self):
        self.magic = MagicValues.get(self.node_name) if self.node_name else 0

    def read(self, file: BinaryIO) -> "NodeInformation":
        self.magic, self.identifier, self.offset, self.node_size = unpack("iiii", file.read(16))
        self.spacer = unpack("16b", file.read(16))
        return self

    def write(self, file: BinaryIO) -> None:
        file.write(pack("iiii", self.magic, self.identifier, self.offset, self.node_size))
        file.write(pack("16b", *self.spacer))

    def update_offset(self, offset: int) -> None:
        self.offset = offset

    def size(self) -> int:
        return calcsize("iiii16b")


@dataclass(eq=False, repr=False)
class BaseContainer:
    """Base class for DRS, BMG, FXB file formats sharing common packaging structure."""

    operator: object = None
    context: object = None
    keywords: object = None
    magic: int = -981667554
    number_of_models: int = 1
    node_information_offset: int = 20
    node_hierarchy_offset: int = 20
    data_offset: int = 20
    node_count: int = 1
    nodes: List[Union[RootNode, Node]] = field(default_factory=lambda: [RootNode()])
    node_informations: List[Union[NodeInformation, RootNodeInformation]] = field(default_factory=lambda: [RootNodeInformation()])
    model_type: str = None

    @property
    def chunk_file_version(self) -> int:
        """Verified header word; historical number_of_models remains an API alias."""
        return self.number_of_models

    @chunk_file_version.setter
    def chunk_file_version(self, value: int) -> None:
        self.number_of_models = value

    def parent_index(self, info_index: int) -> int:
        """Return the parent node-info index stored in spacer[0:4]."""
        info = self.node_informations[info_index]
        return unpack("<i", pack("4b", *info.spacer[:4]))[0]

    def is_collision_primitive_child(self, info_index: int) -> bool:
        """Distinguish primitive, geometry and OBB children with the same node name."""
        info = self.node_informations[info_index]
        if info.magic != 268607026:
            return False
        parent = self.parent_index(info_index)
        return (0 < parent < len(self.node_informations) and
                self.node_informations[parent].magic == 1396683476)

    def link_collision_primitive_child(self) -> None:
        """Write the tree links used by CGeoPrimitiveContainer/collisionShape lookup.

        Children occupy contiguous ranges in the CRC-sorted node-info table.
        The current export layouts put the collisionShape child last.
        """
        indices = {info.node_name: i for i, info in enumerate(self.node_informations) if i}
        parent = indices.get("CGeoPrimitiveContainer")
        child = indices.get("collisionShape")
        if parent is None or child is None:
            return
        if child != len(self.node_informations) - 1:
            raise ValueError("collisionShape must follow all root-level node-info entries")
        self.node_informations[0].node_information_count = len(indices) - 1
        self.node_informations[parent].spacer = list(unpack("16b", pack("<4i", 0, child, 1, 0)))
        self.node_informations[child].spacer = list(unpack("16b", pack("<4i", parent, 0, 0, 0)))
