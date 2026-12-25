"""
Locator class definitions for DRS files.

This module contains classes related to locator data structures:
- SLocator: Individual locator with position, class, bone, and filename
- CDrwLocatorList: Complete locator list container
"""
from __future__ import annotations

from dataclasses import dataclass, field
from struct import pack, unpack
from typing import BinaryIO, List

from sr_impex.definitions.base_types import CMatCoordinateSystem, _read_node_text, _node_text, _write_node_text
from sr_impex.definitions.enums import LocatorClass


@dataclass(eq=False, repr=False)
class SLocator:
    cmat_coordinate_system: CMatCoordinateSystem = field(
        default_factory=CMatCoordinateSystem
    )
    class_id: int = 0
    bone_id: int = 0
    file_name_length: int = 0
    file_name: str = ""
    uk_int: int = -1  # Compatibility field name: version-5 SubID.
    class_type: str = ""
    legacy_file_name: str = ""  # Version 1 string; consumed but discarded by runtime.

    @property
    def sub_id(self) -> int:
        return self.uk_int

    @sub_id.setter
    def sub_id(self, value: int) -> None:
        self.uk_int = value

    def read(self, file: BinaryIO, version: int) -> "SLocator":
        self.cmat_coordinate_system = CMatCoordinateSystem().read(file)
        self.class_id, self.bone_id = 0, -1
        self.file_name, self.file_name_length, self.legacy_file_name = "", 0, ""
        if version == 1:
            self.legacy_file_name = _read_node_text(file)
        if version >= 2:
            self.class_id, = unpack("<i", file.read(4))
        if version >= 3:
            self.bone_id, = unpack("<i", file.read(4))
        if version >= 4:
            self.file_name = _read_node_text(file)
            self.file_name_length = len(_node_text(self.file_name))
        # Get LocatorClass from ClassID
        self.class_type = LocatorClass.get(self.class_id, "Unknown")
        self.uk_int = unpack("<i", file.read(4))[0] if version == 5 else -1
        return self

    def write(self, file: BinaryIO, version: int = 5) -> None:
        self.file_name_length = len(_node_text(self.file_name))
        self.cmat_coordinate_system.write(file)
        if version == 1:
            _write_node_text(file, self.legacy_file_name)
        if version >= 2:
            file.write(pack("<i", self.class_id))
        if version >= 3:
            file.write(pack("<i", self.bone_id))
        if version >= 4:
            _write_node_text(file, self.file_name)
        if version == 5:
            file.write(pack("<i", self.uk_int))

    def size(self, version: int = 5) -> int:
        return (48 + (4 + len(_node_text(self.legacy_file_name)) if version == 1 else 0)
                + (4 if version >= 2 else 0) + (4 if version >= 3 else 0)
                + (4 + len(_node_text(self.file_name)) if version >= 4 else 0)
                + (4 if version == 5 else 0))


@dataclass(eq=False, repr=False)
class CDrwLocatorList:
    magic: int = 281702437
    version: int = 5
    length: int = 0
    slocators: List[SLocator] = field(default_factory=list)

    def read(self, file: BinaryIO) -> "CDrwLocatorList":
        self.magic, self.version, self.length = unpack("<iiI", file.read(12))
        if self.version not in (1, 2, 3, 4, 5):
            raise ValueError(f"Unsupported locator list magic/version: {self.magic:#x}/{self.version}")
        self.slocators = [
            SLocator().read(file, self.version) for _ in range(self.length)
        ]
        return self

    def write(self, file: BinaryIO) -> None:
        if self.version not in (1, 2, 3, 4, 5):
            raise ValueError(f"Unsupported locator list magic/version: {self.magic:#x}/{self.version}")
        self.length = len(self.slocators)
        file.write(pack("<iiI", self.magic, self.version, self.length))
        for locator in self.slocators:
            locator.write(file, self.version)

    def size(self) -> int:
        return 12 + sum(locator.size(self.version) for locator in self.slocators)
