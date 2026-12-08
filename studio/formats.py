"""Recognise file types, and convert textures and audio."""

import array
import os
import shutil
import struct
import subprocess
import tempfile
import zlib

# ---- type detection ---------------------------------------------------------

EXTENSION_KINDS = {
    ".tga": "tga", ".ogg": "ogg", ".gmo": "gmo", ".pak": "pak", ".png": "png",
    ".gim": "gim", ".ivf": "video", ".loop": "loop", ".lin": "script",
}

CATEGORY = {
    "tga": "textures", "png": "textures", "gim": "textures",
    "ogg": "audio", "loop": "audio", "gmo": "models",
}


def looks_like_tga(head, total):
    if len(head) < 18:
        return False
    id_len, cmap_type, kind = head[0], head[1], head[2]
    cmap_len = struct.unpack_from("<H", head, 5)[0]
    cmap_bits = head[7]
    width, height = struct.unpack_from("<HH", head, 12)
    bpp, descriptor = head[16], head[17]
    if kind not in (1, 2, 3, 9, 10, 11) or descriptor & 0xC0:
        return False
    if not (1 <= width <= 8192 and 1 <= height <= 8192):
        return False
    if kind in (1, 9):
        if cmap_type != 1 or bpp != 8 or cmap_bits not in (15, 16, 24, 32):
            return False
    elif cmap_type != 0 or bpp not in ((8,) if kind in (3, 11) else (15, 16, 24, 32)):
        return False
    if kind < 8:
        need = 18 + id_len + cmap_len * ((cmap_bits + 7) // 8) * cmap_type
        need += width * height * ((bpp + 7) // 8)
        if total < need:
            return False
    return True


def sniff(head, total):
    """Guess a type from the first bytes. Returns None if unknown."""
    if head.startswith(b"OggS"):
        return "ogg"
    if head.startswith(b"\x89PNG\r\n"):
        return "png"
    if head.startswith(b"OMG.00.1PSP"):
        return "gmo"
    if head.startswith(b"MIG.00.1PSP"):
        return "gim"
    if head.startswith(b"DKIF"):
        return "video"
    if looks_like_tga(head, total):
        return "tga"
    return None


def kind_from_name(name):
    return EXTENSION_KINDS.get(os.path.splitext(name)[1].lower())


# ---- TGA --------------------------------------------------------------------

def tga_info(data):
    if not looks_like_tga(data[:18], len(data)):
        raise ValueError("This is not a TGA image the tool understands.")
    id_len, cmap_type, kind, cmap_first, cmap_len, cmap_bits = struct.unpack_from(
        "<BBBHHB", data, 0)
    width, height, bpp, descriptor = struct.unpack_from("<HHBB", data, 12)
    return {
        "id": data[18:18 + id_len], "cmap_type": cmap_type, "kind": kind,
        "cmap_first": cmap_first, "cmap_len": cmap_len, "cmap_bits": cmap_bits,
        "width": width, "height": height, "bpp": bpp, "descriptor": descriptor,
        "footer": data[-18:] == b"TRUEVISION-XFILE.\x00",
    }


def _to_rgba(pixels, bits, alpha_bits):
    """Convert a run of TGA pixels (BGR order) to RGBA."""
    size = (bits + 7) // 8
    count = len(pixels) // size
    out = bytearray(b"\xff") * (count * 4)
    if size == 4:
        out[0::4], out[1::4] = pixels[2::4], pixels[1::4]
        out[2::4], out[3::4] = pixels[0::4], pixels[3::4]
    elif size == 3:
        out[0::4], out[1::4], out[2::4] = pixels[2::3], pixels[1::3], pixels[0::3]
    elif size == 2:
        for i in range(count):
            v = pixels[2 * i] | (pixels[2 * i + 1] << 8)
            out[4 * i] = ((v >> 10) & 31) * 255 // 31
            out[4 * i + 1] = ((v >> 5) & 31) * 255 // 31
            out[4 * i + 2] = (v & 31) * 255 // 31
            if alpha_bits and not v & 0x8000:
                out[4 * i + 3] = 0
    else:
        out[0::4] = out[1::4] = out[2::4] = pixels
    return out


def _unrle(data, pos, count, size):
    out = bytearray()
    want = count * size
    while len(out) < want:
        if pos >= len(data):
            raise ValueError("The TGA image data is cut short.")
        header = data[pos]
        pos += 1
        n = (header & 0x7F) + 1
        if header & 0x80:
            out += data[pos:pos + size] * n
            pos += size
        else:
            out += data[pos:pos + size * n]
            pos += size * n
    return bytes(out[:want])


def tga_decode(data):
    """Return (width, height, rgba bytes with the top row first)."""
    info = tga_info(data)
    w, h, kind = info["width"], info["height"], info["kind"]
    pos = 18 + len(info["id"])
    palette = None
    if info["cmap_type"]:
        entry_size = (info["cmap_bits"] + 7) // 8
        raw = data[pos:pos + info["cmap_len"] * entry_size]
        pos += len(raw)
        palette = _to_rgba(raw, info["cmap_bits"], 0)
    size = (info["bpp"] + 7) // 8
    if kind >= 8:
        pixels = _unrle(data, pos, w * h, size)
    else:
        pixels = data[pos:pos + w * h * size]
    if len(pixels) != w * h * size:
        raise ValueError("The TGA image data is cut short.")

    if palette is not None:
        table = [bytes(palette[i:i + 4]) for i in range(0, len(palette), 4)]
        first = info["cmap_first"]
        table = [b"\0\0\0\0"] * first + table
        table += [b"\0\0\0\0"] * (256 - len(table))
        rgba = bytearray(b"".join(map(table.__getitem__, pixels)))
    else:
        rgba = _to_rgba(pixels, info["bpp"], info["descriptor"] & 15)

    row = w * 4
    if info["descriptor"] & 0x10:  # stored right-to-left
        for y in range(h):
            line = rgba[y * row:(y + 1) * row]
            rgba[y * row:(y + 1) * row] = b"".join(
                bytes(line[x:x + 4]) for x in range(row - 4, -1, -4))
    if not info["descriptor"] & 0x20:  # stored bottom row first
        rgba = bytearray(b"".join(
            bytes(rgba[y * row:(y + 1) * row]) for y in range(h - 1, -1, -1)))
    return w, h, bytes(rgba)


def _rle_row(row, size):
    out = bytearray()
    pixels = [row[i:i + size] for i in range(0, len(row), size)]
    i, n = 0, len(pixels)
    while i < n:
        run = 1
        while i + run < n and run < 128 and pixels[i + run] == pixels[i]:
            run += 1
        if run > 1:
            out.append(0x80 | (run - 1))
            out += pixels[i]
            i += run
            continue
        j = i + 1
        while j < n and j - i < 128 and (j + 1 >= n or pixels[j] != pixels[j + 1]):
            j += 1
        out.append(j - i - 1)
        out += b"".join(pixels[i:j])
        i = j
    return out


def tga_encode(width, height, rgba, original=None):
    """Build a TGA in the same style as `original` (tga_info dict).

    Returns (bytes, list of warnings).
    """
    if len(rgba) != width * height * 4:
        raise ValueError("Image size does not match its pixel data.")
    if not (1 <= width <= 8192 and 1 <= height <= 8192):
        raise ValueError("Images must be between 1 and 8192 pixels per side.")
    like = original or {"kind": 2, "bpp": 32, "descriptor": 0x28, "id": b"",
                        "footer": False, "cmap_bits": 0, "cmap_first": 0}
    warnings = []
    rle = like["kind"] >= 8
    base = like["kind"] & 3  # 1 palette, 2 true colour, 3 grey
    has_alpha = rgba[3::4].count(255) != width * height

    cmap = b""
    cmap_bits = 0
    cmap_len = 0
    indices = None
    if base == 1:
        colours = [rgba[i:i + 4] for i in range(0, len(rgba), 4)]
        unique = list(dict.fromkeys(colours))
        if len(unique) <= 256:
            cmap_bits = 32 if has_alpha or like["cmap_bits"] == 32 else 24
            cmap_len = len(unique)
            cmap = b"".join(
                bytes((c[2], c[1], c[0], c[3])[:cmap_bits // 8]) for c in unique)
            lookup = {c: i for i, c in enumerate(unique)}
            indices = bytes(lookup[c] for c in colours)
        else:
            warnings.append(
                "The original uses a 256-colour palette and your image has more "
                "colours, so it was saved as full colour. If it looks wrong in the "
                "game, reduce your image to 256 colours and drop it again.")
            base = 2

    if base == 1:
        bpp, pixels = 8, indices
    elif base == 3:
        bpp = 8
        pixels = bytes(
            (299 * rgba[i] + 587 * rgba[i + 1] + 114 * rgba[i + 2]) // 1000
            for i in range(0, len(rgba), 4))
        if has_alpha:
            warnings.append("The original is greyscale: transparency was removed.")
    else:
        bpp = 24 if like["bpp"] == 24 and like["kind"] & 3 == 2 else 32
        step = bpp // 8
        out = bytearray(width * height * step)
        out[0::step], out[1::step], out[2::step] = rgba[2::4], rgba[1::4], rgba[0::4]
        if step == 4:
            out[3::4] = rgba[3::4]
        elif has_alpha:
            warnings.append("The original has no transparency, so yours was removed.")
        pixels = bytes(out)

    top_first = bool(like["descriptor"] & 0x20)
    row = width * (bpp // 8)
    rows = [pixels[y * row:(y + 1) * row] for y in range(height)]
    if not top_first:
        rows.reverse()
    body = (b"".join(bytes(_rle_row(r, bpp // 8)) for r in rows)
            if rle else b"".join(rows))

    alpha_bits = 8 if bpp == 32 else 0
    descriptor = (0x20 if top_first else 0) | alpha_bits
    kind = base + (8 if rle else 0)
    image_id = like["id"]
    header = struct.pack("<BBBHHBHHHHBB", len(image_id), 1 if base == 1 else 0,
                         kind, 0, cmap_len, cmap_bits, 0, 0, width, height,
                         bpp, descriptor)
    footer = bytes(8) + b"TRUEVISION-XFILE.\x00" if like["footer"] else b""
    return header + image_id + cmap + body + footer, warnings


# ---- Picture effects (used by mod "rules"; the picture size never changes) ---

EFFECTS = ("flip", "mirror", "swap_rb", "invert")
_INVERT = bytes(255 - i for i in range(256))


def tga_effect(width, height, rgba, steps):
    """Apply effects to RGBA pixels, top row first. Transparency is kept as it is."""
    for step in steps:
        if step == "flip":  # upside down
            row = width * 4
            rgba = b"".join(rgba[y * row:(y + 1) * row] for y in range(height - 1, -1, -1))
        elif step == "mirror":  # left and right swapped
            pixels = array.array("I")
            if pixels.itemsize != 4:
                raise ValueError("Mirroring is not supported on this computer.")
            pixels.frombytes(rgba)
            for y in range(height):
                line = pixels[y * width:(y + 1) * width]
                line.reverse()
                pixels[y * width:(y + 1) * width] = line
            rgba = pixels.tobytes()
        elif step in ("swap_rb", "invert"):
            out = bytearray(rgba)
            if step == "swap_rb":  # red and blue trade places
                out[0::4], out[2::4] = rgba[2::4], rgba[0::4]
            else:  # colours turned into their opposites
                for channel in range(3):
                    out[channel::4] = rgba[channel::4].translate(_INVERT)
            rgba = bytes(out)
        else:
            raise ValueError("Unknown picture effect: %s" % step)
    return bytes(rgba)


# ---- PNG (preview and "save as PNG") ----------------------------------------

def png_encode(width, height, rgba):
    def chunk(tag, body):
        return (struct.pack(">I", len(body)) + tag + body
                + struct.pack(">I", zlib.crc32(tag + body)))

    row = width * 4
    raw = b"".join(b"\0" + rgba[y * row:(y + 1) * row] for y in range(height))
    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 3))
            + chunk(b"IEND", b""))


def shrink(width, height, rgba, limit):
    """Quick nearest-pixel downscale for thumbnails."""
    step = max(1, -(-max(width, height) // limit))
    if step == 1:
        return width, height, rgba
    view = memoryview(rgba).cast("I")
    out = b"".join(view[y * width:(y + 1) * width:step].tobytes()
                   for y in range(0, height, step))
    new_w = len(range(0, width, step))
    return new_w, len(out) // 4 // new_w, out


# ---- audio ------------------------------------------------------------------

def ogg_info(data):
    """Return channels, rate and length of an Ogg Vorbis file, or raise."""
    if not data.startswith(b"OggS"):
        raise ValueError("This is not an OGG file.")
    head = data[:4096]
    if b"OpusHead" in head:
        raise ValueError("This OGG uses Opus. The game's music is Ogg Vorbis.")
    at = head.find(b"\x01vorbis")
    if at < 0 or len(head) < at + 16:
        raise ValueError("This OGG file does not contain Vorbis audio.")
    channels = head[at + 11]
    rate = struct.unpack_from("<I", head, at + 12)[0]
    samples = 0
    last = data.rfind(b"OggS")
    if last >= 0 and len(data) >= last + 14:
        samples = struct.unpack_from("<q", data, last + 6)[0]
    return {"channels": channels, "rate": rate, "samples": max(0, samples),
            "seconds": round(samples / rate, 2) if rate and samples > 0 else 0}


def find_ffmpeg(app_dir):
    for name in ("ffmpeg.exe", "ffmpeg"):
        local = os.path.join(app_dir, name)
        if os.path.isfile(local):
            return local
    return shutil.which("ffmpeg")


def to_vorbis(data, source_name, rate, channels, ffmpeg):
    """Convert any audio file to Ogg Vorbis with ffmpeg."""
    suffix = os.path.splitext(source_name)[1].lower()
    if not (1 < len(suffix) <= 6 and suffix[1:].isalnum()):
        suffix = ".bin"
    with tempfile.TemporaryDirectory() as folder:
        source = os.path.join(folder, "in" + suffix)
        target = os.path.join(folder, "out.ogg")
        with open(source, "wb") as f:
            f.write(data)
        command = [ffmpeg, "-y", "-nostdin", "-loglevel", "error",
                   "-protocol_whitelist", "file", "-i", source, "-vn",
                   "-map_metadata", "-1", "-c:a", "libvorbis", "-q:a", "6"]
        if rate:
            command += ["-ar", str(rate)]
        if channels:
            command += ["-ac", str(channels)]
        done = subprocess.run(command + [target], capture_output=True, timeout=600)
        if done.returncode or not os.path.exists(target):
            raise ValueError("ffmpeg could not convert this file: "
                             + done.stderr.decode("utf-8", "replace")[-300:])
        with open(target, "rb") as f:
            return f.read()
