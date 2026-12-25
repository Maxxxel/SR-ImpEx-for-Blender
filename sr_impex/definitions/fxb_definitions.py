from __future__ import annotations

from dataclasses import dataclass, field
from struct import pack, unpack
from typing import BinaryIO, List, Optional, Tuple, Union

from sr_impex.definitions.base_types import Vector3, _read_node_text, _write_node_text, _node_text


@dataclass(eq=False, repr=False)
class FloatStaticTrack:
    value: float = 0.0

    def read(self, file: BinaryIO) -> "FloatStaticTrack":
        self.value = unpack("f", file.read(4))[0]
        return self

    def write(self, file: BinaryIO) -> None:
        file.write(pack("f", self.value))

    def size(self) -> int:
        return 4


@dataclass(eq=False, repr=False)
class Vector3StaticTrack:
    value: Vector3 = field(default_factory=Vector3)

    def read(self, file: BinaryIO) -> "Vector3StaticTrack":
        self.value = Vector3().read(file)
        return self

    def write(self, file: BinaryIO) -> None:
        self.value.write(file)

    def size(self) -> int:
        return 12


@dataclass(eq=False, repr=False)
class StringStaticTrack:
    length: int = 0
    value: str = ""

    def read(self, file: BinaryIO) -> "StringStaticTrack":
        self.length = unpack("I", file.read(4))[0]
        self.value = file.read(self.length).decode("utf-8").strip("\x00")
        return self

    def write(self, file: BinaryIO) -> None:
        raw = self.value.encode("utf-8")
        self.length = len(raw)
        file.write(pack("I", self.length))
        file.write(raw)

    def size(self) -> int:
        return 4 + len(self.value.encode("utf-8"))


@dataclass(eq=False, repr=False)
class Vector3OtherStaticTrack:
    value: Vector3 = field(default_factory=Vector3)

    def read(self, file: BinaryIO) -> "Vector3OtherStaticTrack":
        self.value = Vector3().read(file)
        return self

    def write(self, file: BinaryIO) -> None:
        self.value.write(file)

    def size(self) -> int:
        return 12


@dataclass(eq=False, repr=False)
class Static:
    header: int = 4166493980
    version: int = 1
    track_type: int = 0
    data_type_header: int = 0
    data: Union[FloatStaticTrack, Vector3StaticTrack, StringStaticTrack, Vector3OtherStaticTrack, None] = None

    def read(self, file: BinaryIO) -> "Static":
        (self.header, self.version, self.track_type, self.data_type_header) = unpack("IIII", file.read(16))
        assert self.header == 4166493980, f"Invalid Static header: {self.header}"
        assert self.version == 1, f"Unsupported Static version: {self.version}"
        if self.data_type_header == 0xF857A7F7:
            self.data = FloatStaticTrack().read(file)
        elif self.data_type_header == 0xF857A77C:
            self.data = Vector3StaticTrack().read(file)
        elif self.data_type_header == 0xF857A757:
            self.data = StringStaticTrack().read(file)
        elif self.data_type_header == 0xF857A747:
            self.data = Vector3OtherStaticTrack().read(file)
        else:
            raise ValueError(f"Unknown data type header: {self.data_type_header}")
        return self


@dataclass(eq=False, repr=False)
class TrackKeyframe:
    frame: float = 0.0
    data: Union[float, Vector3] = 0.0

    def size(self) -> int:
        if isinstance(self.data, float):
            return 8
        if isinstance(self.data, Vector3):
            return 16
        raise ValueError("Invalid data type for TrackKeyframe")


@dataclass(eq=False, repr=False)
class FloatKeyframe(TrackKeyframe):
    header: int = 0xF87EF70A
    start_control_point_header: int = 0xF87EFC95
    control_point_header: int = 0xF87EF7C9
    frame: float = 0.0
    data: float = 0.0

    def read(self, file: BinaryIO) -> "FloatKeyframe":
        (self.header,) = unpack("I", file.read(4))
        self.frame = unpack("f", file.read(4))[0]
        self.data = unpack("f", file.read(4))[0]
        return self

    def write(self, file: BinaryIO) -> None:
        file.write(pack("I", self.header))
        file.write(pack("f", self.frame))
        file.write(pack("f", self.data))

    def size(self) -> int:
        return 12


@dataclass(eq=False, repr=False)
class Vector3Keyframe(TrackKeyframe):
    header: int = 0xF87E7EC7
    start_control_point_header: int = 0xF87E7C95
    control_point_header: int = 0xF87E7EC9
    frame: float = 0.0
    data: Vector3 = field(default_factory=Vector3)

    def read(self, file: BinaryIO) -> "Vector3Keyframe":
        (self.header,) = unpack("I", file.read(4))
        self.frame = unpack("f", file.read(4))[0]
        self.data = Vector3().read(file)
        return self

    def write(self, file: BinaryIO) -> None:
        file.write(pack("I", self.header))
        file.write(pack("f", self.frame))
        self.data.write(file)

    def size(self) -> int:
        return 20


def _read_entries_and_control_points(file: BinaryIO) -> Tuple[List[TrackKeyframe], List[TrackKeyframe]]:
    entries, control_points = [], []
    key_types = {0xF87EF70A: FloatKeyframe, 0xF87E7EC7: Vector3Keyframe,
                 0xF87E47A7: Vector3Keyframe}  # Quaternion token stores three Euler angles.
    controls = {0xF87EF7C9: FloatKeyframe, 0xF87E7EC9: Vector3Keyframe}
    while True:
        raw = file.peek(4)
        if len(raw) != 4:
            raise ValueError('Truncated FX track; missing end token')
        token, = unpack('<I', raw)
        if token == 0xF876AC3E:
            file.read(4)
            return entries, control_points
        if token in (0xF87EFC95, 0xF87E7C95, 0xF87E4C95, 0xF87E47C9):
            # Quaternion control tag 47C9 has NO following time/value payload.
            file.read(4)
        elif token in key_types:
            entries.append(key_types[token]().read(file))
        elif token in controls:
            control_points.append(controls[token]().read(file))
        else:
            raise ValueError(f'Unknown FX keyframe token {token:#x}')


@dataclass(eq=False, repr=False)
class Track:
    header: int = 0xF876AC30
    start_track_header: int = 0xF8575767
    version: int = 4
    track_type: int = 0
    length: float = 0.0
    track_dim: int = 0
    track_mode: int = 0
    interpolation_type: int = 0
    evaluation_type: int = 0
    entries: List[TrackKeyframe] = field(default_factory=list)
    control_points: List[TrackKeyframe] = field(default_factory=list)
    quaternion_keys: bool = False

    def read(self, file: BinaryIO) -> "Track":
        (self.header, self.version, self.track_type) = unpack("III", file.read(12))
        assert self.header == 0xF876AC30, f"Invalid Track header: {self.header}"
        self.length = unpack("f", file.read(4))[0]
        self.track_dim, self.track_mode = unpack('<2I', file.read(8))
        self.interpolation_type = unpack('<I', file.read(4))[0] if self.version > 1 else 0
        self.evaluation_type = unpack('<I', file.read(4))[0] if self.version > 3 else 0
        self.entries, self.control_points = _read_entries_and_control_points(file)
        self.quaternion_keys = any(key.header == 0xF87E47A7 for key in self.entries)
        if len(self.entries) == 0:
            raise ValueError("Track must have at least one entry")
        return self


@dataclass(eq=False, repr=False)
class MaterialTrack:
    """CFxMaterial track; its semantic is NOT an EFxTrackData number.

    Foundation 10DE4A80/10DE2AD0: scalar=0, vector=1, color=2.
    No evaluation_type word is stored in this layout.
    """
    version: int = 1
    parameter_type: int = 0
    semantic: int = 0
    length: float = 1.0
    track_dim: int = 0
    track_mode: int = 2
    interpolation_type: int = 0
    vector_prefix: int = 0  # Read/discarded by the engine; retained for inspection.
    entries: List[TrackKeyframe] = field(default_factory=list)
    control_points: List[TrackKeyframe] = field(default_factory=list)

    def read(self, file: BinaryIO) -> "MaterialTrack":
        header, self.version, self.parameter_type, self.semantic = unpack('<4I', file.read(16))
        if header != 0xF876AC30 or self.parameter_type not in (0, 1, 2):
            raise ValueError('Unsupported FXB material track header/version/type')
        self.length, self.track_dim, self.track_mode, self.interpolation_type = unpack('<f3I', file.read(16))
        if self.parameter_type == 1:
            self.vector_prefix = unpack('<I', file.read(4))[0]
        width = (1, 4, 3)[self.parameter_type]
        key_header = 0xF87EF70A if width == 1 else 0xF87E7EC7
        cp_start = 0xF87EFC95 if width == 1 else 0xF87E7C95
        cp_header = 0xF87EF7C9 if width == 1 else 0xF87E7EC9
        def entries(header):
            result = []
            while unpack('<I', file.peek(4))[0] == header:
                file.read(4)
                values = unpack('<'+'f'*(width+1), file.read(4*(width+1)))
                result.append(TrackKeyframe(frame=values[0], data=values[1] if width == 1 else tuple(values[1:])))
            return result
        self.entries = entries(key_header)
        self.control_points = []
        if unpack('<I', file.peek(4))[0] == cp_start:
            file.read(4)
            self.control_points = entries(cp_header)
        end = unpack('<I', file.read(4))[0]
        if end != 0xF876AC3E:
            raise ValueError(f'Invalid FXB material track end: {end:#x}')
        return self


@dataclass(eq=False, repr=False)
class MaterialBlock:
    """MAT override, separate from the containing node's transform tracks."""
    version: int = 0
    material_id: int = 0
    tracks: List[MaterialTrack] = field(default_factory=list)

    def read(self, file: BinaryIO) -> "MaterialBlock":
        header, self.version, self.material_id = unpack('<3I', file.read(12))
        if header != 0xF84D4154:
            raise ValueError('Unsupported FXB material block')
        self.tracks = []
        while unpack('<I', file.peek(4))[0] == 0xF876AC30:
            self.tracks.append(MaterialTrack().read(file))
        end = unpack('<I', file.read(4))[0]
        if end != 0xF876E2D0:
            raise ValueError(f'Invalid FXB material block end: {end:#x}')
        return self


@dataclass(eq=False, repr=False)
class NodeLink:
    header: int = 0xF82D712E
    version: int = 0
    parent_length: int = 0
    parent: str = ""
    slot_length: int = 0
    slot: str = ""
    destination_slot_length: int = 0
    destination_slot: str = ""
    world: int = 0
    node: int = 0
    floor: int = 0
    aim: int = 0
    span: int = 0
    locator: int = 0

    def read(self, file: BinaryIO) -> "NodeLink":
        self.header = unpack("I", file.read(4))[0]
        assert self.header == 0xF82D712E, f"Invalid NodeLink header: {self.header}"
        version = self.version = unpack("I", file.read(4))[0]
        assert version in [1, 2, 3], f"Unsupported NodeLink version: {version}"
        parent_length = self.parent_length = unpack("I", file.read(4))[0]
        self.parent = file.read(parent_length).decode("utf-8").strip("\x00")
        slot_length = self.slot_length = unpack("I", file.read(4))[0]
        self.slot = file.read(slot_length).decode("utf-8").strip("\x00")
        destination_slot_length = self.destination_slot_length = unpack("I", file.read(4))[0]
        self.destination_slot = file.read(destination_slot_length).decode("utf-8").strip("\x00")
        (self.world, self.node, self.floor, self.aim, self.span) = unpack("IIIII", file.read(20))
        if version > 2:
            self.locator = unpack("I", file.read(4))[0]
        return self

    def write(self, file: BinaryIO) -> None:
        parent_raw = self.parent.encode("utf-8")
        slot_raw = self.slot.encode("utf-8")
        dest_raw = self.destination_slot.encode("utf-8")
        self.parent_length = len(parent_raw)
        self.slot_length = len(slot_raw)
        self.destination_slot_length = len(dest_raw)
        file.write(pack("I", self.header))
        file.write(pack("I", self.version))
        file.write(pack("I", self.parent_length))
        file.write(parent_raw)
        file.write(pack("I", self.slot_length))
        file.write(slot_raw)
        file.write(pack("I", self.destination_slot_length))
        file.write(dest_raw)
        file.write(pack("IIIII", self.world, self.node, self.floor, self.aim, self.span))
        if self.version > 2:
            file.write(pack("I", self.locator))

    def size(self) -> int:
        size = (
            12
            + len(self.parent.encode("utf-8"))
            + 4
            + len(self.slot.encode("utf-8"))
            + 4
            + len(self.destination_slot.encode("utf-8"))
            + 20
        )
        if self.version > 2:
            size += 4
        return size


@dataclass(eq=False, repr=False)
class Element:
    end_element_children_header = 0xF8E2DE2D
    node_link: NodeLink = field(default_factory=NodeLink)
    start_element_header = 0xF8E7EAA7
    version: int = 1
    name_length: int = 0
    name: str = ""
    element_type_header: int = 0
    end_element_header = 0xF8E75E2D
    static_tracks: List[Static] = field(default_factory=list)
    tracks: List[Track] = field(default_factory=list)
    materials: List[MaterialBlock] = field(default_factory=list)
    start_element_children_header = 0xF876E2D0
    parent: Optional["Element"] = field(default=None)
    children: List["Element"] = field(default_factory=list)

    def read(self, file: BinaryIO, parent: "Element", ignores: List[int], depth: int) -> "Element":
        self.node_link = NodeLink().read(file)
        # Some older EA FXB assets (e.g. effect_test_tornado2.fxb) emit a MAT
        # override block between NodeLink and the element start marker.
        pre_materials: List[MaterialBlock] = []
        while unpack("<I", file.peek(4))[0] == 0xF84D4154:
            pre_materials.append(MaterialBlock().read(file))
        start_element_header = unpack("I", file.read(4))[0]
        assert start_element_header == self.start_element_header, f"Invalid start element header: {start_element_header}"
        (self.version,) = unpack("I", file.read(4))
        assert self.version == 1, f"Unsupported Element version: {self.version}"
        self.name_length = unpack("I", file.read(4))[0]
        raw = file.read(self.name_length)
        try:
            self.name = raw.decode("utf-8").strip("\x00")
        except UnicodeDecodeError:
            self.name = raw.decode("latin-1").strip("\x00")
        self.element_type_header = unpack("I", file.peek(4))[0]
        header = self.element_type_header

        match header:
            case header if header in _element_type_map:
                element_class = _element_type_map[header]
                element_instance = element_class().read(file)
                setattr(self, element_class.__name__.lower(), element_instance)
            case _:
                raise ValueError(f"Unknown element type header: {self.element_type_header}")

        end_element_header = unpack("I", file.read(4))[0]
        assert end_element_header == self.end_element_header, f"Invalid end element header: {end_element_header}"

        # F8575767 separates parameter sections; it is not a track count.
        # Material nodes insert MAT between their two parameter separators.
        self.static_tracks, self.tracks, self.materials = [], [], pre_materials
        while True:
            current_header = unpack('<I', file.peek(4))[0]
            if current_header == Track.start_track_header:
                file.read(4)
            elif current_header == Static.header:
                self.static_tracks.append(Static().read(file))
            elif current_header == Track.header:
                self.tracks.append(Track().read(file))
            elif current_header == 0xF84D4154:
                self.materials.append(MaterialBlock().read(file))
            else:
                break

        self.start_element_children_header = unpack("I", file.read(4))[0]
        assert self.start_element_children_header == 0xF876E2D0, f"Invalid start_element_children_header: {self.start_element_children_header}"

        if self.element_type_header == 0xF8EFFE37:
            ignores[depth] += 1

        parent.children.append(self)
        self.parent = parent
        next_parent: Optional[Element] = self
        depth += 1

        current_header = unpack("I", file.peek(4))[0]
        while current_header == Element.end_element_children_header:
            self.end_element_children_header = unpack("I", file.read(4))[0]
            if ignores[depth] > 0:
                ignores[depth] -= 1
            else:
                if next_parent is not None:
                    next_parent = next_parent.parent
                else:
                    if depth != 0:
                        raise ValueError("Element parent is None but depth is not zero")
                depth -= 1
            if depth == -1:
                return self
            current_header = unpack("I", file.peek(4))[0]

        if depth == -1:
            return self

        return Element().read(file, next_parent, ignores, depth)


@dataclass(eq=False, repr=False)
class Light(Element):
    header: int = 0xF8716470
    version: int = 1
    range: float = 0.0

    def read(self, file: BinaryIO) -> "Light":
        (self.header,) = unpack("I", file.read(4))
        assert self.header == 0xF8716470, f"Invalid Light header: {self.header}"
        self.version = unpack("I", file.read(4))[0]
        # ParseElementLight reads but does not branch on this word. Custom
        # shipped effects also contain 5 with the same following float layout.
        self.range = unpack("f", file.read(4))[0]
        return self

    def write(self, file: BinaryIO) -> None:
        file.write(pack("I", self.header))
        file.write(pack("I", self.version))
        file.write(pack("f", self.range))

    def size(self) -> int:
        return 12


@dataclass(eq=False, repr=False)
class StaticDecal(Element):
    header: int = 0xF85DECA7
    version: int = 1
    color_texture_length: int = 0
    color_texture: str = ""
    normal_texture_length: int = 0
    normal_texture: str = ""

    def read(self, file: BinaryIO) -> "StaticDecal":
        (self.header,) = unpack("I", file.read(4))
        assert self.header == 0xF85DECA7, f"Invalid StaticDecal header: {self.header}"
        (self.version,) = unpack("I", file.read(4))
        assert self.version in [1, 2], f"Unsupported StaticDecal version: {self.version}"
        self.color_texture_length = unpack("I", file.read(4))[0]
        self.color_texture = file.read(self.color_texture_length).decode("utf-8").strip("\x00")
        if self.version == 2:
            self.normal_texture_length = unpack("I", file.read(4))[0]
            self.normal_texture = file.read(self.normal_texture_length).decode("utf-8").strip("\x00")
        return self

    def write(self, file: BinaryIO) -> None:
        color_raw = self.color_texture.encode("utf-8")
        self.color_texture_length = len(color_raw)
        file.write(pack("I", self.header))
        file.write(pack("I", self.version))
        file.write(pack("I", self.color_texture_length))
        file.write(color_raw)
        if self.version == 2:
            normal_raw = self.normal_texture.encode("utf-8")
            self.normal_texture_length = len(normal_raw)
            file.write(pack("I", self.normal_texture_length))
            file.write(normal_raw)

    def size(self) -> int:
        return (
            12
            + len(self.color_texture.encode("utf-8"))
            + (4 + len(self.normal_texture.encode("utf-8")) if self.version == 2 else 0)
        )


@dataclass(eq=False, repr=False)
class Sound(Element):
    header: int = 0xF850C5D0
    version: int = 1
    sound_file_length: int = 0
    sound_file: str = ""

    def read(self, file: BinaryIO) -> "Sound":
        (self.header,) = unpack("I", file.read(4))
        assert self.header == 0xF850C5D0, f"Invalid Sound header: {self.header}"
        self.version = unpack("I", file.read(4))[0]
        assert self.version == 1, f"Unsupported Sound version: {self.version}"
        self.sound_file_length = unpack("I", file.read(4))[0]
        self.sound_file = file.read(self.sound_file_length).decode("utf-8").strip("\x00")
        return self

    def write(self, file: BinaryIO) -> None:
        raw = self.sound_file.encode("utf-8")
        self.sound_file_length = len(raw)
        file.write(pack("I", self.header))
        file.write(pack("I", self.version))
        file.write(pack("I", self.sound_file_length))
        file.write(raw)

    def size(self) -> int:
        return 12 + len(self.sound_file.encode("utf-8"))


@dataclass(eq=False, repr=False)
class Billboard(Element):
    header: int = 0xF88177BD
    version: int = 1
    texture_one_length: int = 0
    texture_one: str = ""
    texture_two_length: int = 0
    texture_two: str = ""

    def read(self, file: BinaryIO) -> "Billboard":
        (self.header,) = unpack("I", file.read(4))
        assert self.header == 0xF88177BD, f"Invalid Billboard header: {self.header}"
        (self.version,) = unpack("I", file.read(4))
        assert self.version in [1, 2], f"Unsupported Billboard version: {self.version}"
        self.texture_one_length = unpack("I", file.read(4))[0]
        self.texture_one = file.read(self.texture_one_length).decode("utf-8").strip("\x00")
        if self.version == 2:
            self.texture_two_length = unpack("I", file.read(4))[0]
            self.texture_two = file.read(self.texture_two_length).decode("utf-8").strip("\x00")
        else:
            self.texture_two_length = 0
            self.texture_two = ""
        return self

    def write(self, file: BinaryIO) -> None:
        if self.version not in (1, 2):
            raise ValueError(f"Unsupported Billboard version: {self.version}")
        first = self.texture_one.encode("utf-8")
        second = self.texture_two.encode("utf-8") if self.version == 2 else b""
        self.texture_one_length = len(first)
        self.texture_two_length = len(second)
        file.write(pack("I", self.header))
        file.write(pack("I", self.version))
        file.write(pack("I", self.texture_one_length))
        file.write(first)
        if self.version == 2:
            file.write(pack("I", self.texture_two_length))
            file.write(second)

    def size(self) -> int:
        if self.version not in (1, 2):
            raise ValueError(f"Unsupported Billboard version: {self.version}")
        return 12 + len(self.texture_one.encode("utf-8")) + (4 + len(self.texture_two.encode("utf-8")) if self.version == 2 else 0)


@dataclass(eq=False, repr=False)
class Emitter(Element):
    header: int = 0xF8E31777
    version: int = 1
    emitter_file_length: int = 0
    emitter_file: str = ""
    particle_count: int = 0

    def read(self, file: BinaryIO) -> "Emitter":
        expected_header = type(self).header
        (self.header,) = unpack("I", file.read(4))
        assert self.header == expected_header, f"Invalid {type(self).__name__} header: {self.header}"
        (self.version,) = unpack("I", file.read(4))
        assert self.version == 1, f"Unsupported Emitter version: {self.version}"
        self.emitter_file_length = unpack("I", file.read(4))[0]
        self.emitter_file = file.read(self.emitter_file_length).decode("utf-8").strip("\x00")
        self.particle_count = unpack("I", file.read(4))[0]
        return self

    def write(self, file: BinaryIO) -> None:
        raw = self.emitter_file.encode("utf-8")
        self.emitter_file_length = len(raw)
        file.write(pack("I", self.header))
        file.write(pack("I", self.version))
        file.write(pack("I", self.emitter_file_length))
        file.write(raw)
        file.write(pack("I", self.particle_count))

    def size(self) -> int:
        return 16 + len(self.emitter_file.encode("utf-8"))


@dataclass(eq=False, repr=False)
class CameraShake(Element):
    header: int = 0xF8C5AAEE
    version: int = 1

    def read(self, file: BinaryIO) -> "CameraShake":
        (self.header,) = unpack("I", file.read(4))
        assert self.header == 0xF8C5AAEE, f"Invalid CameraShake header: {self.header}"
        (self.version,) = unpack("I", file.read(4))
        assert self.version == 1, f"Unsupported CameraShake version: {self.version}"
        return self

    def write(self, file: BinaryIO) -> None:
        file.write(pack("I", self.header))
        file.write(pack("I", self.version))

    def size(self) -> int:
        return 8


@dataclass(eq=False, repr=False)
class EffectMesh(Element):
    header: int = 0xF83E5400
    version: int = 1
    mesh_file_length: int = 0
    mesh_file: str = ""

    def read(self, file: BinaryIO) -> "EffectMesh":
        (self.header,) = unpack("I", file.read(4))
        assert self.header == 0xF83E5400, f"Invalid EffectMesh header: {self.header}"
        (self.version,) = unpack("I", file.read(4))
        assert self.version == 1, f"Unsupported EffectMesh version: {self.version}"
        self.mesh_file_length = unpack("I", file.read(4))[0]
        self.mesh_file = file.read(self.mesh_file_length).decode("utf-8").strip("\x00")
        return self

    def write(self, file: BinaryIO) -> None:
        raw = self.mesh_file.encode("utf-8")
        self.mesh_file_length = len(raw)
        file.write(pack("I", self.header))
        file.write(pack("I", self.version))
        file.write(pack("I", self.mesh_file_length))
        file.write(raw)

    def size(self) -> int:
        return 12 + len(self.mesh_file.encode("utf-8"))


@dataclass(eq=False, repr=False)
class Effect(Element):
    header: int = 0xF8EFFE37
    version: int = 1
    effect_file_length: int = 0
    effect_file: str = ""
    embedded: int = 0
    length: float = 0.0

    def read(self, file: BinaryIO) -> "Effect":
        (self.header,) = unpack("I", file.read(4))
        assert self.header == 0xF8EFFE37, f"Invalid Effect header: {self.header}"
        (self.version,) = unpack("I", file.read(4))
        assert self.version == 1, f"Unsupported Effect version: {self.version}"
        self.effect_file_length = unpack("I", file.read(4))[0]
        self.effect_file = file.read(self.effect_file_length).decode("utf-8").strip("\x00")
        self.embedded = unpack("I", file.read(4))[0]
        self.length = unpack("f", file.read(4))[0]
        return self

    def write(self, file: BinaryIO) -> None:
        raw = self.effect_file.encode("utf-8")
        self.effect_file_length = len(raw)
        file.write(pack("I", self.header))
        file.write(pack("I", self.version))
        file.write(pack("I", self.effect_file_length))
        file.write(raw)
        file.write(pack("I", self.embedded))
        file.write(pack("f", self.length))

    def size(self) -> int:
        return 20 + len(self.effect_file.encode("utf-8"))


@dataclass(eq=False, repr=False)
class Trail(Element):
    header: int = 0xF878A175
    version: int = 1
    trail_file_length: int = 0
    trail_file: str = ""

    def read(self, file: BinaryIO) -> "Trail":
        (self.header,) = unpack("I", file.read(4))
        assert self.header == 0xF878A175, f"Invalid Trail header: {self.header}"
        (self.version,) = unpack("I", file.read(4))
        assert self.version == 1, f"Unsupported Trail version: {self.version}"
        self.trail_file_length = unpack("I", file.read(4))[0]
        self.trail_file = file.read(self.trail_file_length).decode("utf-8").strip("\x00")
        return self

    def write(self, file: BinaryIO) -> None:
        raw = self.trail_file.encode("utf-8")
        self.trail_file_length = len(raw)
        file.write(pack("I", self.header))
        file.write(pack("I", self.version))
        file.write(pack("I", self.trail_file_length))
        file.write(raw)

    def size(self) -> int:
        return 12 + len(self.trail_file.encode("utf-8"))


@dataclass(eq=False, repr=False)
class PhysicGroup(Element):
    header: int = 0xF8504752
    version: int = 1

    def read(self, file: BinaryIO) -> "PhysicGroup":
        (self.header,) = unpack("I", file.read(4))
        assert self.header == 0xF8504752, f"Invalid PhysicGroup header: {self.header}"
        (self.version,) = unpack("I", file.read(4))
        assert self.version == 1, f"Unsupported PhysicGroup version: {self.version}"
        return self

    def write(self, file: BinaryIO) -> None:
        file.write(pack("I", self.header))
        file.write(pack("I", self.version))

    def size(self) -> int:
        return 8


@dataclass(eq=False, repr=False)
class Physic(Element):
    header: int = 0xF8504859
    version: int = 1
    physic_file_length: int = 0
    physic_file: str = ""

    def read(self, file: BinaryIO) -> "Physic":
        (self.header,) = unpack("I", file.read(4))
        assert self.header == 0xF8504859, f"Invalid Physic header: {self.header}"
        (self.version,) = unpack("I", file.read(4))
        assert self.version == 1, f"Unsupported Physic version: {self.version}"
        self.physic_file_length = unpack("I", file.read(4))[0]
        self.physic_file = file.read(self.physic_file_length).decode("utf-8").strip("\x00")
        return self

    def write(self, file: BinaryIO) -> None:
        raw = self.physic_file.encode("utf-8")
        self.physic_file_length = len(raw)
        file.write(pack("I", self.header))
        file.write(pack("I", self.version))
        file.write(pack("I", self.physic_file_length))
        file.write(raw)

    def size(self) -> int:
        return 12 + len(self.physic_file.encode("utf-8"))


@dataclass(eq=False, repr=False)
class Decal(Element):
    header: int = 0xF8DECA70
    version: int = 1
    decal_file_length: int = 0
    decal_file: str = ""

    def read(self, file: BinaryIO) -> "Decal":
        (self.header,) = unpack("I", file.read(4))
        assert self.header == 0xF8DECA70, f"Invalid Decal header: {self.header}"
        (self.version,) = unpack("I", file.read(4))
        assert self.version == 1, f"Unsupported Decal version: {self.version}"
        self.decal_file_length = unpack("I", file.read(4))[0]
        self.decal_file = file.read(self.decal_file_length).decode("utf-8").strip("\x00")
        return self

    def write(self, file: BinaryIO) -> None:
        raw = self.decal_file.encode("utf-8")
        self.decal_file_length = len(raw)
        file.write(pack("I", self.header))
        file.write(pack("I", self.version))
        file.write(pack("I", self.decal_file_length))
        file.write(raw)

    def size(self) -> int:
        return 12 + len(self.decal_file.encode("utf-8"))


@dataclass(eq=False, repr=False)
class Force(Element):
    header: int = 0xF8466F72
    version: int = 1

    def read(self, file: BinaryIO) -> "Force":
        (self.header,) = unpack("I", file.read(4))
        assert self.header == 0xF8466F72, f"Invalid Force header: {self.header}"
        (self.version,) = unpack("I", file.read(4))
        assert self.version == 1, f"Unsupported Force version: {self.version}"
        return self

    def write(self, file: BinaryIO) -> None:
        file.write(pack("I", self.header))
        file.write(pack("I", self.version))

    def size(self) -> int:
        return 8


@dataclass(eq=False, repr=False)
class ForcePoint(Element):
    header: int = 0xF8504650
    version: int = 1

    def read(self, file: BinaryIO) -> "ForcePoint":
        (self.header,) = unpack("I", file.read(4))
        assert self.header == 0xF8504650, f"Invalid ForcePoint header: {self.header}"
        (self.version,) = unpack("I", file.read(4))
        assert self.version == 1, f"Unsupported ForcePoint version: {self.version}"
        return self

    def write(self, file: BinaryIO) -> None:
        file.write(pack("I", self.header))
        file.write(pack("I", self.version))

    def size(self) -> int:
        return 8


@dataclass(eq=False, repr=False)
class AnimatedMesh(Element):
    header: int = 0xF8A23E54
    version: int = 1
    mesh_file_length: int = 0
    mesh_file: str = ""
    animation_file_length: int = 0
    animation_file: str = ""

    def read(self, file: BinaryIO) -> "AnimatedMesh":
        expected_header = type(self).header
        (self.header,) = unpack("I", file.read(4))
        assert self.header == expected_header, f"Invalid {type(self).__name__} header: {self.header}"
        (self.version,) = unpack("I", file.read(4))
        assert self.version == 1, f"Unsupported AnimatedMesh version: {self.version}"
        self.mesh_file_length = unpack("I", file.read(4))[0]
        self.mesh_file = file.read(self.mesh_file_length).decode("utf-8").strip("\x00")
        self.animation_file_length = unpack("I", file.read(4))[0]
        self.animation_file = file.read(self.animation_file_length).decode("utf-8").strip("\x00")
        return self

    def write(self, file: BinaryIO) -> None:
        mesh_raw = self.mesh_file.encode("utf-8")
        anim_raw = self.animation_file.encode("utf-8")
        self.mesh_file_length = len(mesh_raw)
        self.animation_file_length = len(anim_raw)
        file.write(pack("I", self.header))
        file.write(pack("I", self.version))
        file.write(pack("I", self.mesh_file_length))
        file.write(mesh_raw)
        file.write(pack("I", self.animation_file_length))
        file.write(anim_raw)

    def size(self) -> int:
        return 16 + len(self.mesh_file.encode("utf-8")) + len(self.animation_file.encode("utf-8"))


@dataclass(eq=False, repr=False)
class MeshMaterial(Element):
    header: int = 0xF8534D4D
    version: int = 1
    mesh_material_file_length: int = 0
    mesh_material_file: str = ""

    def read(self, file: BinaryIO) -> "MeshMaterial":
        (self.header,) = unpack("I", file.read(4))
        assert self.header == 0xF8534D4D, f"Invalid MeshMaterial header: {self.header}"
        (self.version,) = unpack("I", file.read(4))
        assert self.version == 1, f"Unsupported MeshMaterial version: {self.version}"
        self.mesh_material_file_length = unpack("I", file.read(4))[0]
        self.mesh_material_file = file.read(self.mesh_material_file_length).decode("utf-8").strip("\x00")
        return self

    def write(self, file: BinaryIO) -> None:
        raw = self.mesh_material_file.encode("utf-8")
        self.mesh_material_file_length = len(raw)
        file.write(pack("I", self.header))
        file.write(pack("I", self.version))
        file.write(pack("I", self.mesh_material_file_length))
        file.write(raw)

    def size(self) -> int:
        return 12 + len(self.mesh_material_file.encode("utf-8"))


@dataclass(eq=False, repr=False)
class WaterDecal(Element):
    header: int = 0xF8ADECA7
    version: int = 1
    decal_file_length: int = 0
    decal_file: str = ""

    def read(self, file: BinaryIO) -> "WaterDecal":
        (self.header,) = unpack("I", file.read(4))
        assert self.header == 0xF8ADECA7, f"Invalid WaterDecal header: {self.header}"
        (self.version,) = unpack("I", file.read(4))
        assert self.version == 1, f"Unsupported WaterDecal version: {self.version}"
        self.decal_file_length = unpack("I", file.read(4))[0]
        self.decal_file = file.read(self.decal_file_length).decode("utf-8").strip("\x00")
        return self

    def write(self, file: BinaryIO) -> None:
        raw = self.decal_file.encode("utf-8")
        self.decal_file_length = len(raw)
        file.write(pack("I", self.header))
        file.write(pack("I", self.version))
        file.write(pack("I", self.decal_file_length))
        file.write(raw)

    def size(self) -> int:
        return 12 + len(self.decal_file.encode("utf-8"))


@dataclass(eq=False, repr=False)
class SfpSystem(Element):
    header: int = 0xF85F6575
    version: int = 1
    system_file_length: int = 0
    system_file: str = ""

    def read(self, file: BinaryIO) -> "SfpSystem":
        (self.header,) = unpack("I", file.read(4))
        assert self.header == 0xF85F6575, f"Invalid SfpSystem header: {self.header}"
        (self.version,) = unpack("I", file.read(4))
        assert self.version == 1, f"Unsupported SfpSystem version: {self.version}"
        self.system_file_length = unpack("I", file.read(4))[0]
        self.system_file = file.read(self.system_file_length).decode("utf-8").strip("\x00")
        return self

    def write(self, file: BinaryIO) -> None:
        raw = self.system_file.encode("utf-8")
        self.system_file_length = len(raw)
        file.write(pack("I", self.header))
        file.write(pack("I", self.version))
        file.write(pack("I", self.system_file_length))
        file.write(raw)

    def size(self) -> int:
        return 12 + len(self.system_file.encode("utf-8"))


@dataclass(eq=False, repr=False)
class SfpEmitter(Element):
    header: int = 0xF85F6E31
    version: int = 1

    def read(self, file: BinaryIO) -> "SfpEmitter":
        (self.header,) = unpack("I", file.read(4))
        assert self.header == 0xF85F6E31, f"Invalid SfpEmitter header: {self.header}"
        (self.version,) = unpack("I", file.read(4))
        assert self.version == 1, f"Unsupported SfpEmitter version: {self.version}"
        return self

    def write(self, file: BinaryIO) -> None:
        file.write(pack("I", self.header))
        file.write(pack("I", self.version))

    def size(self) -> int:
        return 8


@dataclass(eq=False, repr=False)
class SfpForceField(Element):
    header: int = 0xF85F6FFD
    version: int = 1

    def read(self, file: BinaryIO) -> "SfpForceField":
        (self.header,) = unpack("I", file.read(4))
        assert self.header == 0xF85F6FFD, f"Invalid SfpForceField header: {self.header}"
        (self.version,) = unpack("I", file.read(4))
        assert self.version == 1, f"Unsupported SfpForceField version: {self.version}"
        return self

    def write(self, file: BinaryIO) -> None:
        file.write(pack("I", self.header))
        file.write(pack("I", self.version))

    def size(self) -> int:
        return 8


@dataclass(eq=False, repr=False)
class Satellite(Emitter):
    """Legacy satellite particle node, separate from the standard emitter."""
    header: int = 0xF85A7717


@dataclass(eq=False, repr=False)
class AnimatedMeshMaterial(AnimatedMesh):
    """Skeletal mesh + SKA resource and MAT override section."""
    header: int = 0xF8414D4D


_element_type_map = {
    0xF8716470: Light,
    0xF85DECA7: StaticDecal,
    0xF850C5D0: Sound,
    0xF88177BD: Billboard,
    0xF8E31777: Emitter,
    0xF85A7717: Satellite,
    0xF8C5AAEE: CameraShake,
    0xF83E5400: EffectMesh,
    0xF8EFFE37: Effect,
    0xF878A175: Trail,
    0xF8504752: PhysicGroup,
    0xF8504859: Physic,
    0xF8DECA70: Decal,
    0xF8466F72: Force,
    0xF8504650: ForcePoint,
    0xF8A23E54: AnimatedMesh,
    0xF8534D4D: MeshMaterial,
    0xF8414D4D: AnimatedMeshMaterial,
    0xF8ADECA7: WaterDecal,
    0xF85F6575: SfpSystem,
    0xF85F6E31: SfpEmitter,
    0xF85F6FFD: SfpForceField,
}


def _read_static_tracks(file: BinaryIO) -> List[Static]:
    static_tracks: List[Static] = []
    current_header = unpack("I", file.peek(4))[0]
    while current_header == Static().header:
        static_track = Static().read(file)
        static_tracks.append(static_track)
        current_header = unpack("I", file.peek(4))[0]
    return static_tracks


def _read_tracks(file: BinaryIO) -> List[Track]:
    tracks: List[Track] = []
    current_header = unpack("I", file.peek(4))[0]
    while current_header == Track().header:
        track = Track().read(file)
        tracks.append(track)
        current_header = unpack("I", file.peek(4))[0]
    return tracks


@dataclass(eq=False, repr=False, init=True)
class SpecialEffect(Element):
    header: int = 0xF8AEADE7
    length: float = 0.0
    play_length: float = 0.0
    setup_file_name_length: int = 0
    setup_file_name: str = ""
    setup_source_id: int = 0
    setup_target_id: int = 0
    static_tracks: List[Static] = field(default_factory=list)
    tracks: List[Track] = field(default_factory=list)



def _read_element(file: BinaryIO, parent: Optional[Element] = None) -> Optional[Element]:
    current_header = unpack("I", file.peek(4))[0]
    if current_header != Element.end_element_children_header:
        depth = 1
        ignores = [0] * 16
        return Element().read(file, parent, ignores, depth)
    return None


@dataclass(eq=False, repr=False)
class FxMaster:
    version: int = 1
    magic: int = 4172197351
    revision: int = 2
    name_length: int = 0
    name: str = ""
    length: float = 0.0
    setup_file_name_length: int = 0
    setup_file_name: str = ""
    setup_source_id: int = 0
    setup_target_id: int = 0
    play_length: float = 0.0
    unknown_zero_1: int = 0
    unknown_zero_2: int = 0
    skeleton_file: str = ""
    animation_file: str = ""
    header_one: int = 4166473575
    header_two: int = 4166473575
    static_tracks: List[Static] = field(default_factory=list)
    tracks: List[Track] = field(default_factory=list)
    start_element_children_header: int = 0xF876E2D0
    end_element_children_header: int = 0xF8E2DE2D
    special_effect: SpecialEffect = field(default_factory=SpecialEffect)

    def read(self, file: BinaryIO) -> "FxMaster":
        (self.version, self.magic, self.revision) = unpack("III", file.read(12))
        assert self.magic == 4172197351, f"Invalid FxMaster magic: {self.magic}"
        self.name_length = unpack("I", file.read(4))[0]
        self.name = file.read(self.name_length).decode("utf-8").strip("\x00")
        self.length = unpack("f", file.read(4))[0]
        self.setup_file_name_length = unpack("I", file.read(4))[0]
        self.setup_file_name = file.read(self.setup_file_name_length).decode("utf-8").strip("\x00")
        (self.setup_source_id, self.setup_target_id) = unpack("ii", file.read(8))
        self.play_length = unpack("f", file.read(4))[0] if self.revision > 1 else 0.
        self.skeleton_file = _read_node_text(file)
        self.animation_file = _read_node_text(file)
        self.unknown_zero_1 = len(_node_text(self.skeleton_file))
        self.unknown_zero_2 = len(_node_text(self.animation_file))
        (self.header_one, self.header_two) = unpack("II", file.read(8))
        assert self.header_one == 4166473575, f"Invalid header_one: {self.header_one}"
        assert self.header_two == 4166473575, f"Invalid header_two: {self.header_two}"
        self.static_tracks = _read_static_tracks(file)
        self.tracks = _read_tracks(file)
        self.start_element_children_header = unpack("I", file.read(4))[0]
        assert self.start_element_children_header == 0xF876E2D0, f"Invalid start_element_children_header: {self.start_element_children_header}"
        self.special_effect = SpecialEffect()
        _read_element(file, self.special_effect)
        # Empty root trees return before consuming their closing delimiters.
        # Nonempty trees normally consume these while unwinding Element.read.
        while file.peek(4) == pack('<I', Element.end_element_children_header):
            file.read(4)
        return self

    def write(self, file: BinaryIO) -> None:
        if self.special_effect.children:
            raise ValueError('FX tree authoring is not supported; preserve the original FxMaster payload')
        name_raw = self.name.encode("utf-8")
        setup_raw = self.setup_file_name.encode("utf-8")
        self.name_length = len(name_raw)
        self.setup_file_name_length = len(setup_raw)
        file.write(pack("III", self.version, self.magic, self.revision))
        file.write(pack("I", self.name_length))
        file.write(name_raw)
        file.write(pack("f", self.length))
        file.write(pack("I", self.setup_file_name_length))
        file.write(setup_raw)
        file.write(pack("ii", self.setup_source_id, self.setup_target_id))
        if self.revision > 1:
            file.write(pack("f", self.play_length))
        self.unknown_zero_1 = _write_node_text(file, self.skeleton_file)
        self.unknown_zero_2 = _write_node_text(file, self.animation_file)
        file.write(pack("II", self.header_one, self.header_two))
        for static_track in self.static_tracks:
            static_track.write(file)
        for track in self.tracks:
            track.write(file)
        file.write(pack("I", self.start_element_children_header))
        file.write(pack("I", self.end_element_children_header))
        # Elements currently omitted; implement when writing FX trees is needed.

    def size(self) -> int:
        size = (12 + 4 + len(self.name.encode("utf-8")) + 4 + 4 + len(self.setup_file_name.encode("utf-8")) + 8
                + (4 if self.revision > 1 else 0) + 8 + len(_node_text(self.skeleton_file))
                + len(_node_text(self.animation_file)) + 8 + 4 + 4)
        for static_track in self.static_tracks:
            size += static_track.size()
        for track in self.tracks:
            size += track.size()
        return size
