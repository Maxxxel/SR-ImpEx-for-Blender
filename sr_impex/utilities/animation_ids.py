"""Animation file keys used by CSkAnimation::CreateKey (FoundationR).

This is the zero-initialized, uncomplemented CRC-32 accumulator. It is
neither a UI identifier nor Python's default CRC-32 initialization.
"""
import ntpath
import zlib
from struct import pack, unpack


def animation_file_crc(filename: str) -> int:
    """Hash the file base name without its path/extension; preserve case."""
    stem = ntpath.splitext(ntpath.basename(str(filename)))[0]
    return (zlib.crc32(stem.encode("utf-8"), 0xFFFFFFFF) ^ 0xFFFFFFFF) & 0xFFFFFFFF


def preserve_animation_crc(value, filename: str) -> int:
    """Preserve valid imported uint32s, regenerate absent/old UI SHA values.

    A few stock records do not match the filename-derived key. Never
    silently replace a valid source CRC just because it differs.
    """
    try:
        number = int(str(value).strip(), 0) if str(value).lower().startswith('0x') else int(value)
        if 0 <= number <= 0xFFFFFFFF:
            return number
    except (TypeError, ValueError):
        pass
    return animation_file_crc(filename)


def timing_hovering(words):
    """Timing attribute 0 is true only for a positive float32 value."""
    value = False
    for i in range(0, len(words), 2):
        if int(words[i]) == 0:
            value = unpack('<f', pack('<i', int(words[i+1])))[0] > 0
    return value


def with_timing_hovering(words, enabled):
    """Edit known attribute 0, preserving unknown IDs and unchanged raw values."""
    result = list(words)
    if timing_hovering(result) == bool(enabled):
        return result
    bits = unpack('<i', pack('<f', 1. if enabled else 0.))[0]
    found = False
    for i in range(0, len(result), 2):
        if int(result[i]) == 0:
            result[i+1] = bits
            found = True
    if not found:
        result.extend((0, bits))
    return result
