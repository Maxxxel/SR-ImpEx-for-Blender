from typing import BinaryIO
from struct import calcsize, unpack, pack
from dataclasses import dataclass, field


@dataclass(eq=False, repr=False)
class SKAHeader:
    tick: int = 0  # uint
    interval: int = 0  # uint
    type: int = 0  # uint
    bone_id: int = 0  # uint

    def read(self, file: BinaryIO) -> "SKAHeader":
        raw = file.read(16)
        if len(raw) != 16:
            raise EOFError("Truncated SKAHeader")
        self.tick, self.interval, self.type, self.bone_id = unpack("<4I", raw)
        return self

    def write(self, file: BinaryIO) -> None:
        file.write(pack("<4I", self.tick, self.interval, self.type, self.bone_id))


@dataclass(eq=False, repr=False)
class SKAKeyframe:
    x: float = 0.0
    y: float = 0.0
    z: float = 0.0
    w: float = 0.0
    tan_x: float = 0.0
    tan_y: float = 0.0
    tan_z: float = 0.0
    tan_w: float = 0.0

    def read(self, file: BinaryIO) -> "SKAKeyframe":
        raw = file.read(32)
        if len(raw) != 32:
            raise EOFError("Truncated SKAKeyframe")
        (
            self.x,
            self.y,
            self.z,
            self.w,
            self.tan_x,
            self.tan_y,
            self.tan_z,
            self.tan_w,
        ) = unpack("<8f", raw)
        return self

    def write(self, file: BinaryIO) -> None:
        file.write(
            pack(
                "<8f",
                self.x,
                self.y,
                self.z,
                self.w,
                self.tan_x,
                self.tan_y,
                self.tan_z,
                self.tan_w,
            )
        )


@dataclass(eq=False, repr=False)
class SKA:
    magic: int = -1491828473
    type: int = 0  # uint (engine versions 1..7)
    header_count: int = 0
    headers: list[SKAHeader] = field(default_factory=list)
    time_count: int = 0
    times: list[float] = field(default_factory=list)
    keyframes: list[SKAKeyframe] = field(default_factory=list)
    duration: float = 0.0
    repeat: int = 0
    stutter_mode: int = 0  # Engine tangent mode: 0 hold, 1 linear, 2 cubic.
    unused1: int = 0  # Version 7 CSkAnimation::ECompleteness value (0 or 1 in stock assets).
    unused2: int = 0
    unused3: int = 0
    unused4: int = 0
    unused5: int = 0
    unused6: list[int] = field(default_factory=list)
    frame_length: int = 0  # Engine NumKeyframes, present in versions 4..7.
    zeroes: list[int] = field(default_factory=list)
    target_ids: list[int] = field(default_factory=list)
    text_markers: list[bytes] = field(default_factory=list)  # 8 bytes each: float time, uint16 offset and length.
    annotation_bytes: bytes = b""

    @property
    def completeness(self) -> int:
        """Version-7 CSkAnimation::ECompleteness word."""
        return self.unused1

    @completeness.setter
    def completeness(self, value: int) -> None:
        self.unused1 = value

    def read(self, file_name: str) -> "SKA":
        with open(file_name, "rb") as reader:
            hdr = reader.read(8)
            if len(hdr) != 8:
                raise EOFError("Truncated SKA header")
            self.magic, self.type = unpack("<iI", hdr)
            if self.magic != -1491828473:
                raise ValueError("Invalid SKA magic")
            if self.type not in (1, 2, 3, 4, 5, 6, 7):
                raise ValueError(f"Unsupported SKA version: {self.type}")

            # Every engine version (1..7) begins with the shared track/keyframe loader.
            self.header_count = unpack("<I", reader.read(4))[0]
            self.headers = [SKAHeader().read(reader) for _ in range(self.header_count)]
            self.time_count = unpack("<I", reader.read(4))[0]
            raw_times = reader.read(4 * self.time_count)
            if len(raw_times) != 4 * self.time_count:
                raise EOFError("Truncated SKA keyframe times")
            self.times = list(unpack(f"<{self.time_count}f", raw_times))
            self.keyframes = [SKAKeyframe().read(reader) for _ in range(self.time_count)]

            # Engine defaults for fields absent in earlier versions.
            self.duration = 1.0
            self.repeat = 1
            self.stutter_mode = 2
            self.unused1 = 0
            self.frame_length = 0
            self.target_ids = []
            self.text_markers = []
            self.annotation_bytes = b""
            self.zeroes = []

            if self.type >= 2:
                self.duration = unpack("<f", reader.read(4))[0]
            if self.type >= 3:
                self.repeat = unpack("<I", reader.read(4))[0]
            if self.type >= 4:
                self.stutter_mode = unpack("<I", reader.read(4))[0]
            if self.type == 7:
                self.unused1 = unpack("<I", reader.read(4))[0]
            if self.type >= 4:
                self.frame_length = unpack("<I", reader.read(4))[0]
            if self.type >= 5:
                target_count = unpack("<I", reader.read(4))[0]
                raw_targets = reader.read(4 * target_count)
                if len(raw_targets) != 4 * target_count:
                    raise EOFError("Truncated SKA target IDs")
                self.target_ids = list(unpack(f"<{target_count}I", raw_targets))
            if self.type >= 6:
                marker_count = unpack("<I", reader.read(4))[0]
                self.text_markers = []
                for _ in range(marker_count):
                    marker = reader.read(8)
                    if len(marker) != 8:
                        raise EOFError("Truncated SKA text marker")
                    self.text_markers.append(marker)
                annotation_length = unpack("<I", reader.read(4))[0]
                self.annotation_bytes = reader.read(annotation_length)
                if len(self.annotation_bytes) != annotation_length:
                    raise EOFError("Truncated SKA annotation text")
                self.zeroes = (
                    [0, 0, 0]
                    if not (len(self.target_ids) or marker_count or annotation_length)
                    else []
                )
        return self

    def write(self, file_name: str) -> None:
        # Validate before opening a destination: a malformed event must not
        # truncate an artist's previous animation export.
        import math
        if self.type not in (1, 2, 3, 4, 5, 6, 7):
            raise ValueError(f"Unsupported SKA version: {self.type}")
        self.header_count, self.time_count = len(self.headers), len(self.times)
        if len(self.keyframes) != self.time_count:
            raise ValueError("SKA time/keyframe count mismatch")
        if any(h.tick < 0 or h.interval < 0 or h.tick + h.interval > self.time_count for h in self.headers):
            raise ValueError("SKA header references keyframes outside the arrays")
        if self.type >= 2 and (not math.isfinite(self.duration) or self.duration < 0):
            raise ValueError("Invalid SKA duration")
        if self.type >= 6:
            if any(len(m) != 8 for m in self.text_markers):
                raise ValueError("SKA text markers must contain exactly 8 bytes")
            for raw in self.text_markers:
                _, offset, length = unpack("<fHH", raw)
                if offset + length > len(self.annotation_bytes):
                    raise ValueError("SKA marker points outside annotation buffer")
        with open(file_name, "wb") as file:
            file.write(pack("<iI", self.magic, self.type))
            file.write(pack("<I", self.header_count))
            for header in self.headers:
                header.write(file)
            file.write(pack("<I", self.time_count))
            if self.times:
                file.write(pack(f"<{self.time_count}f", *self.times))
            for keyframe in self.keyframes:
                keyframe.write(file)
            if self.type >= 2:
                file.write(pack("<f", self.duration))
            if self.type >= 3:
                file.write(pack("<I", self.repeat))
            if self.type >= 4:
                file.write(pack("<I", self.stutter_mode))
            if self.type == 7:
                file.write(pack("<I", self.unused1))
            if self.type >= 4:
                file.write(pack("<I", self.frame_length))
            if self.type >= 5:
                file.write(pack("<I", len(self.target_ids)))
                if self.target_ids:
                    file.write(pack(f"<{len(self.target_ids)}I", *self.target_ids))
            if self.type >= 6:
                file.write(pack("<I", len(self.text_markers)))
                for marker in self.text_markers:
                    file.write(marker)
                file.write(pack("<I", len(self.annotation_bytes)))
                file.write(self.annotation_bytes)
