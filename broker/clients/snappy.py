"""Unpacking Snappy's raw block format, which GitHub stores its attestation bundles in (clients/attestations.py).

A block is the unpacked length as a varint, then elements: literals (bytes to copy from the block) and copies (bytes to
repeat from what is already unpacked, by offset). A few kilobytes at a time here, so plain Python is fast enough, and
whatever comes out is checked cryptographically by its reader: a wrong answer can only fail that.
"""

LITERAL, COPY_1, COPY_2 = 0, 1, 2
# A literal's length is in its tag up to 60; from there the tag says how many bytes after it hold the length.
LONGEST_SHORT_LITERAL = 60
VARINT_BITS = 32


def decompress(block: bytes, most: int) -> bytes:
    """Return a raw Snappy block unpacked. ValueError for one that is malformed, or unpacks to more than `most`."""
    length, at = _length(block)
    if length > most:
        msg = "the block unpacks to more than is allowed"
        raise ValueError(msg)
    out = bytearray()
    try:
        while at < len(block):
            tag = block[at]
            at += 1
            kind = tag & 3
            if kind == LITERAL:
                size = (tag >> 2) + 1
                if size > LONGEST_SHORT_LITERAL:
                    width = size - LONGEST_SHORT_LITERAL
                    size = int.from_bytes(_take(block, at, width), "little") + 1
                    at += width
                out += _take(block, at, size)
                at += size
            else:
                at = _copy(block, at, tag, out)
            if len(out) > length:
                break
    except IndexError:
        msg = "the block ends in the middle of an element"
        raise ValueError(msg) from None
    if len(out) != length:
        msg = "the block doesn't unpack to the length it says"
        raise ValueError(msg)
    return bytes(out)


def _copy(block: bytes, at: int, tag: int, out: bytearray) -> int:
    """Append what a copy element repeats from `out`; return where the next element begins."""
    if tag & 3 == COPY_1:
        size = ((tag >> 2) & 7) + 4
        offset = ((tag >> 5) << 8) | block[at]
        at += 1
    else:
        width = 2 if tag & 3 == COPY_2 else 4
        size = (tag >> 2) + 1
        offset = int.from_bytes(_take(block, at, width), "little")
        at += width
    if offset == 0 or offset > len(out):
        msg = "a copy in the block reaches before the start"
        raise ValueError(msg)
    # Byte by byte: a copy may overlap what it writes, which is how a run is packed.
    for _ in range(size):
        out.append(out[-offset])
    return at


def _length(block: bytes) -> tuple[int, int]:
    """Return the unpacked length a block starts with (a varint of at most 32 bits), and where its elements begin."""
    length = 0
    for at, byte in enumerate(block[: VARINT_BITS // 7 + 1]):
        length |= (byte & 0x7F) << (7 * at)
        if not byte & 0x80:
            return length, at + 1
    msg = "the block doesn't start with its length"
    raise ValueError(msg)


def _take(block: bytes, at: int, size: int) -> bytes:
    piece = block[at : at + size]
    if len(piece) != size:
        raise IndexError
    return piece
