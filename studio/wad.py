"""Read and safely modify the PC version's .wad archives.

Layout (all integers little-endian):
    "AGAR", u32 major, u32 minor, u32 extra_len, extra bytes
    u32 file_count, then per file: u32 name_len, name, u64 size, u64 offset
    u32 dir_count,  then per dir:  u32 name_len, name, u32 n,
                                   n * (u32 name_len, name, u8 is_dir)
    file data (offsets are relative to the start of this section)

Safety rule: original file data is never overwritten. A replacement is added to
the END of the archive and only that file's size/offset fields are changed.
Restoring therefore means writing the saved header back and cutting the file to
its original length.
"""

import base64
import hashlib
import json
import os
import shutil
import struct
import zlib

BACKUP_SUFFIX = ".modstudio-backup"


class WadError(Exception):
    pass


class Entry:
    __slots__ = ("name", "size", "offset", "field_pos")

    def __init__(self, name, size, offset, field_pos):
        self.name = name
        self.size = size
        self.offset = offset
        self.field_pos = field_pos  # where the size field sits in the header


def parse_header(stream):
    """Return (entries, header_length) from a file-like object."""

    def take(n):
        if n > 1 << 20:
            raise WadError("Archive header is damaged (unreasonable length).")
        data = stream.read(n)
        if len(data) != n:
            raise WadError("Archive header is cut short.")
        return data

    def u32():
        return struct.unpack("<I", take(4))[0]

    stream.seek(0)
    if take(4) != b"AGAR":
        raise WadError("This is not a Danganronpa .wad archive.")
    u32()
    u32()
    take(u32())
    entries = []
    for _ in range(u32()):
        name = take(u32()).decode("utf-8", "surrogateescape")
        pos = stream.tell()
        size, offset = struct.unpack("<QQ", take(16))
        entries.append(Entry(name, size, offset, pos))
    for _ in range(u32()):
        take(u32())
        for _ in range(u32()):
            take(u32())
            take(1)
    return entries, stream.tell()


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _same_names(header_a, header_b, entries):
    """True if two headers differ only inside size/offset fields."""
    if len(header_a) != len(header_b):
        return False
    a, b = bytearray(header_a), bytearray(header_b)
    for e in entries:
        a[e.field_pos:e.field_pos + 16] = bytes(16)
        b[e.field_pos:e.field_pos + 16] = bytes(16)
    return a == b


class Wad:
    def __init__(self, path):
        self.path = str(path)
        self.name = os.path.basename(self.path)
        self.backup_path = self.path + BACKUP_SUFFIX
        self.reload()

    # ---- reading -----------------------------------------------------------

    def reload(self):
        """Load the ORIGINAL file table (from the backup if we have changed it)."""
        state = self.state()
        backup = self._read_backup()
        if backup and state in ("modded", "interrupted"):
            import io
            self.entries, self.header_len = parse_header(io.BytesIO(backup["header"]))
        else:
            with open(self.path, "rb") as f:
                self.entries, self.header_len = parse_header(f)
        self.by_name = {e.name: e for e in self.entries}

    def read(self, name, start=0, length=None):
        """Read original bytes of one file (or a slice of it)."""
        e = self.by_name.get(name)
        if e is None:
            raise WadError("File not found in %s: %s" % (self.name, name))
        start = max(0, min(start, e.size))
        left = e.size - start
        length = left if length is None else max(0, min(length, left))
        with open(self.path, "rb") as f:
            f.seek(self.header_len + e.offset + start)
            return f.read(length)

    # ---- state -------------------------------------------------------------

    def _read_backup(self):
        try:
            with open(self.backup_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            data["header"] = zlib.decompress(base64.b64decode(data["header"]))
            return data
        except FileNotFoundError:
            return None
        except (OSError, ValueError, KeyError, zlib.error):
            return {"broken": True, "header": b""}

    def _write_backup(self, data):
        out = dict(data)
        out["header"] = base64.b64encode(zlib.compress(data["header"])).decode()
        tmp = self.backup_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(out, f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, self.backup_path)

    def state(self):
        """'original', 'modded', 'interrupted' or 'changed' (by something else)."""
        b = self._read_backup()
        if b is None:
            return "original"
        if b.get("broken"):
            return "changed"
        orig = b["header"]
        size = os.path.getsize(self.path)
        with open(self.path, "rb") as f:
            current = f.read(len(orig))
        if (b["state"] == "applied" and size == b["applied_size"]
                and _sha(current) == b["applied_sha"]):
            return "modded"
        if current == orig:
            if size == b["original_size"]:
                return "original"
            if b["state"] != "applied" and size > b["original_size"]:
                return "interrupted"
            return "changed"
        if b["state"] in ("applying", "restoring") and size >= b["original_size"]:
            import io
            entries, _ = parse_header(io.BytesIO(orig))
            if _same_names(current, orig, entries):
                return "interrupted"
        return "changed"

    # ---- writing -----------------------------------------------------------

    def restore(self):
        """Put the archive back exactly as it was before the first change."""
        state = self.state()
        if state == "changed":
            raise WadError(
                "%s was changed by a game update or another tool, so the saved "
                "backup no longer fits it. In Steam, use 'Verify integrity of game "
                "files', then press 'Forget old backup'." % self.name)
        b = self._read_backup()
        if b is None:
            return
        if state != "original":
            b["state"] = "restoring"
            self._write_backup(b)
            with open(self.path, "r+b") as f:
                f.write(b["header"])
                f.truncate(b["original_size"])
                f.flush()
                os.fsync(f.fileno())
        os.remove(self.backup_path)
        self.reload()

    def forget_backup(self):
        if os.path.exists(self.backup_path):
            os.remove(self.backup_path)
        self.reload()

    def applied_tag(self):
        """Which mod is in this archive, or None if it was modded by an older version."""
        b = self._read_backup()
        return None if not b or b.get("broken") else b.get("tag")

    def apply(self, replacements, tag=""):
        """replacements: {internal name: new bytes}. Replaces any earlier mod.

        tag is stored in the backup record so every window can tell whose mod it is.
        """
        unknown = [n for n in replacements if n not in self.by_name]
        if unknown:
            raise WadError("Not in %s: %s" % (self.name, unknown[0]))
        self.restore()
        self.reload()
        if not replacements:
            return

        need = sum(len(v) for v in replacements.values()) + (1 << 20)
        folder = os.path.dirname(os.path.abspath(self.path))
        if shutil.disk_usage(folder).free < need:
            raise WadError("Not enough free disk space to apply the changes.")

        original_size = os.path.getsize(self.path)
        with open(self.path, "rb") as f:
            header = f.read(self.header_len)
        new_header = bytearray(header)

        # Open for writing first, so a locked file fails before anything changes.
        with open(self.path, "r+b") as f:
            backup = {"state": "applying", "original_size": original_size,
                      "header": header}
            self._write_backup(backup)
            f.seek(original_size)
            for name, data in replacements.items():
                e = self.by_name[name]
                offset = f.tell() - self.header_len
                f.write(data)
                struct.pack_into("<QQ", new_header, e.field_pos, len(data), offset)
            new_size = f.tell()
            f.flush()
            os.fsync(f.fileno())
            f.seek(0)
            f.write(new_header)
            f.flush()
            os.fsync(f.fileno())

        backup.update(state="applied", applied_size=new_size, tag=tag,
                      applied_sha=_sha(bytes(new_header)))
        self._write_backup(backup)
        self.reload()
