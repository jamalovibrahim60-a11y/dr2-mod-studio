"""The game's .pak containers: u32 count, count * u32 offsets, then the data.

Entries have no names. Each one runs from its offset to the next offset (the
last one runs to the end), so rebuilding with nothing replaced gives back the
exact same bytes.
"""

import struct

MAX_ENTRIES = 20000


def spans(read, total):
    """Return [(start, end), ...] or None if the data does not look like a PAK.

    read(start, length) must return bytes from the container.
    """
    if total < 8:
        return None
    head = read(0, 4)
    if len(head) < 4:
        return None
    count = struct.unpack("<I", head)[0]
    table_end = 4 + 4 * count
    if not 1 <= count <= MAX_ENTRIES or table_end > total:
        return None
    raw = read(4, 4 * count)
    if len(raw) < 4 * count:
        return None
    offsets = struct.unpack("<%dI" % count, raw)
    # The first entry starts right after the table, give or take padding.
    if not table_end <= offsets[0] <= min(total, table_end + 64):
        return None
    ends = offsets[1:] + (total,)
    if any(e < s or e > total for s, e in zip(offsets, ends)):
        return None
    return list(zip(offsets, ends))


def parse(data):
    return spans(lambda s, n: data[s:s + n], len(data))


def entry(data, index):
    table = parse(data)
    if table is None or not 0 <= index < len(table):
        raise ValueError("Entry %d is not in this container." % index)
    start, end = table[index]
    return data[start:end]


def rebuild(data, replacements):
    """Return a new PAK with {index: bytes} swapped in."""
    table = parse(data)
    if table is None:
        raise ValueError("This file is not a PAK container.")
    if any(i < 0 or i >= len(table) for i in replacements):
        raise ValueError("Entry number out of range for this container.")

    starts = [s for s, _ in table]
    align = next((a for a in (16, 4) if all(s % a == 0 for s in starts)), 1)

    chunks = []
    for i, (start, end) in enumerate(table):
        if i in replacements:
            chunk = replacements[i]
            if i < len(table) - 1 and len(chunk) % align:
                chunk += bytes(align - len(chunk) % align)
        else:
            chunk = data[start:end]
        chunks.append(chunk)

    offsets, position = [], table[0][0]
    for chunk in chunks:
        offsets.append(position)
        position += len(chunk)

    count = len(table)
    header = struct.pack("<I%dI" % count, count, *offsets)
    padding = data[4 + 4 * count:table[0][0]]
    return header + padding + b"".join(chunks)
