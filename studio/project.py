"""The game folder, the list of assets, and the user's replacements."""

import hashlib
import io
import json
import os
import re
import struct
import sys
import threading
import time
import uuid
import zipfile

from . import formats, pak
from .wad import Wad, WadError

GAME_FOLDER = "Danganronpa 2 Goodbye Despair"
MAX_MOD_BYTES = 1 << 30
MAX_RULE_BYTES = 700 << 20  # a rule stops adding pictures after about this much
MAX_DEPTH = 3  # how deep to look inside PAKs inside PAKs


# One lock for the whole program. Several windows can be open at once, but only
# one of them may write to the game archives at a time. Always take this lock
# BEFORE a Studio's own lock, never the other way round.
GAME_LOCK = threading.RLock()


class StudioError(Exception):
    pass


def find_game_folders():
    """Look for the game in the usual Steam locations."""
    home = os.path.expanduser("~")
    steam = []
    if sys.platform.startswith("win"):
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as k:
                steam.append(winreg.QueryValueEx(k, "SteamPath")[0])
        except OSError:
            pass
        steam += [r"C:\Program Files (x86)\Steam", r"C:\Program Files\Steam"]
    elif sys.platform == "darwin":
        steam.append(os.path.join(home, "Library/Application Support/Steam"))
    else:
        steam += [os.path.join(home, ".steam/steam"),
                  os.path.join(home, ".local/share/Steam")]

    libraries = list(steam)
    for root in steam:
        try:
            with open(os.path.join(root, "steamapps", "libraryfolders.vdf"),
                      encoding="utf-8", errors="replace") as f:
                libraries += [p.replace("\\\\", "\\")
                              for p in re.findall(r'"path"\s+"([^"]+)"', f.read())]
        except OSError:
            pass

    found = {}
    for library in libraries:
        folder = os.path.join(library, "steamapps", "common", GAME_FOLDER)
        if os.path.isdir(folder):
            found.setdefault(os.path.normcase(os.path.realpath(folder)),
                             os.path.normpath(folder))
    return list(found.values())


def find_wads(folder):
    """All .wad archives up to four folders deep."""
    base = os.path.abspath(folder)
    result = {}
    for root, dirs, files in os.walk(base):
        depth = 0 if root == base else os.path.relpath(root, base).count(os.sep) + 1
        if depth >= 4:
            dirs[:] = []
        for name in sorted(files):
            if name.lower().endswith(".wad") and name not in result:
                path = os.path.join(root, name)
                try:
                    with open(path, "rb") as f:
                        if f.read(4) == b"AGAR":
                            result[name] = path
                except OSError:
                    pass
    return [result[n] for n in sorted(result)]


def asset_key(wad, path, sub):
    return "|".join([wad, path, ".".join(map(str, sub))])


class Studio:
    def __init__(self, app_dir, data_dir=None):
        self.app_dir = app_dir
        self.data_dir = data_dir or os.path.join(app_dir, "my_mod")
        self.files_dir = os.path.join(self.data_dir, "files")
        os.makedirs(self.files_dir, exist_ok=True)
        self.lock = threading.RLock()
        self.game_dir = ""
        self.wads = {}
        self.assets = []
        self.asset_index = {}
        self.scan = {"done": 0, "total": 0, "running": False}
        self._generation = 0
        self.manifest = self._load_manifest()

    # ---- settings ----------------------------------------------------------

    def _load_manifest(self):
        data = {"game_dir": "", "changes": [], "applied": ""}
        path = os.path.join(self.data_dir, "manifest.json")
        try:
            with open(path, encoding="utf-8") as f:
                data.update(json.load(f))
        except FileNotFoundError:
            pass
        except ValueError:
            os.replace(path, path + ".damaged")
        return data

    def _save(self):
        path = os.path.join(self.data_dir, "manifest.json")
        with open(path + ".tmp", "w", encoding="utf-8") as f:
            json.dump(self.manifest, f, indent=1)
        os.replace(path + ".tmp", path)

    # ---- opening the game --------------------------------------------------

    def open_game(self, folder):
        folder = os.path.abspath(os.path.expanduser(folder.strip().strip('"')))
        if os.path.isfile(folder):
            folder = os.path.dirname(folder)
        if not os.path.isdir(folder):
            raise StudioError("That folder does not exist.")
        wads, problems = {}, []
        for path in find_wads(folder):
            try:
                wad = Wad(path)
                wads[wad.name] = wad
            except (WadError, OSError) as error:
                problems.append("%s: %s" % (os.path.basename(path), error))
        if not wads:
            raise StudioError(
                "No game archives (dr2_data.wad and friends) were found there. "
                "Pick the folder Steam opens with Manage > Browse local files."
                + (" " + problems[0] if problems else ""))
        with self.lock:
            self.wads = wads
            self.game_dir = folder
            self.manifest["game_dir"] = folder
            self._save()
            self._index()
        return problems

    def _index(self):
        self._generation += 1
        self.assets, self.asset_index = [], {}
        paks = []
        for wad in self.wads.values():
            for e in wad.entries:
                kind = formats.kind_from_name(e.name)
                self._add(wad.name, e.name, [], kind or "other", e.size)
                if kind == "pak":
                    paks.append((wad, e))
        self.scan = {"done": 0, "total": len(paks), "running": bool(paks)}
        if paks:
            threading.Thread(target=self._scan_paks,
                             args=(paks, self._generation), daemon=True).start()

    def _add(self, wad, path, sub, kind, size):
        item = {"wad": wad, "path": path, "sub": sub, "kind": kind, "size": size,
                "category": formats.CATEGORY.get(kind, "other")}
        self.asset_index[asset_key(wad, path, sub)] = item
        self.assets.append(item)

    def _scan_paks(self, paks, generation):
        """Find textures and models hidden inside .pak files (reads headers only).

        Disk reading happens outside the lock so the interface stays responsive.
        """
        for wad, e in paks:
            if generation != self._generation:
                return
            found = []
            try:
                with open(wad.path, "rb") as f:
                    self._scan_one(f, wad.header_len + e.offset, e.size, [], found)
            except (OSError, ValueError):
                pass
            with self.lock:
                if generation != self._generation:
                    return
                for chain, kind, size in found:
                    self._add(wad.name, e.name, chain, kind, size)
                self.scan["done"] += 1
        with self.lock:
            if generation == self._generation:
                self.scan["running"] = False

    def _scan_one(self, f, base, total, sub, found):
        def read(start, length):
            f.seek(base + start)
            return f.read(max(0, min(length, total - start)))

        table = pak.spans(read, total)
        if table is None:
            return False
        for index, (start, end) in enumerate(table):
            size = end - start
            if not size:
                continue
            kind = formats.sniff(read(start, min(32, size)), size)
            chain = sub + [index]
            nested = (kind is None and len(chain) < MAX_DEPTH and size > 64
                      and self._scan_one(f, base + start, size, chain, found))
            found.append((chain, kind or ("pak" if nested else "other"), size))
        return True

    @property
    def title(self):
        return self.manifest.get("title", "")

    def wait_for_scan(self, timeout=600):
        end = time.time() + timeout
        while self.scan["running"]:
            if time.time() > end:
                raise StudioError("Still reading the game files. Try again in a moment.")
            time.sleep(0.05)

    # ---- looking things up -------------------------------------------------

    def asset(self, wad, path, sub):
        item = self.asset_index.get(asset_key(wad, path, sub))
        if item is None:
            raise StudioError("That file is not in the game archives.")
        return item

    def search(self, category="all", text="", wad="", offset=0, limit=120):
        words = text.lower().split()
        changed = {asset_key(c["wad"], c["path"], c["sub"])
                   for c in self.manifest["changes"]}
        found = []
        for a in self.assets:
            if category != "all" and a["category"] != category:
                continue
            if wad and a["wad"] != wad:
                continue
            if words:
                label = a["path"].lower()
                if a["sub"]:
                    label += " #" + ".".join(map(str, a["sub"]))
                if not all(w in label for w in words):
                    continue
            found.append(a)
        found.sort(key=lambda a: (a["path"].lower(), a["sub"], a["wad"]))
        page = [dict(a, changed=asset_key(a["wad"], a["path"], a["sub"]) in changed)
                for a in found[offset:offset + limit]]
        return len(found), page

    def original(self, wad, path, sub):
        if wad not in self.wads:
            raise StudioError("Archive %s is not part of this game folder." % wad)
        data = self.wads[wad].read(path)
        for index in sub:
            data = pak.entry(data, index)
        return data

    def change(self, wad, path, sub):
        key = asset_key(wad, path, sub)
        for c in self.manifest["changes"]:
            if asset_key(c["wad"], c["path"], c["sub"]) == key:
                return c
        return None

    def replacement(self, change):
        with open(os.path.join(self.files_dir, change["file"]), "rb") as f:
            return f.read()

    def kind_of(self, wad, path, sub):
        """The contents decide; the extension is the fallback."""
        item = self.asset(wad, path, sub)
        if item["kind"] in ("loop", "script", "pak"):
            return item["kind"]
        data = self.original(wad, path, sub)
        return formats.sniff(data[:32], len(data)) or item["kind"]

    # ---- replacing ---------------------------------------------------------

    def replace(self, wad, path, sub, body, source_name, mode="file",
                width=0, height=0):
        """Turn what the user dropped into game-ready bytes and remember it."""
        with self.lock:
            kind = self.kind_of(wad, path, sub)
            original = self.original(wad, path, sub)
            data, warnings = self._convert(kind, original, body, source_name,
                                           mode, width, height, path)
            self._store(wad, path, sub, data, source_name, kind)
        return warnings

    def _convert(self, kind, original, body, source_name, mode, width, height, path):
        warnings = []
        extension = os.path.splitext(source_name)[1].lower()
        if not body:
            raise StudioError("That file is empty.")

        if kind == "tga":
            try:
                like = formats.tga_info(original)
            except ValueError:
                like = None
            if mode == "rgba":
                data, warnings = formats.tga_encode(width, height, body, like)
            elif extension == ".tga":
                # Rewrite it in the same TGA style as the file it replaces.
                data, warnings = formats.tga_encode(*formats.tga_decode(body), like)
            else:
                raise StudioError("Drop a PNG, JPG or TGA image here.")
            new = formats.tga_info(data)
            if like and (new["width"], new["height"]) != (like["width"], like["height"]):
                warnings.append(
                    "Size changed from %dx%d to %dx%d. It may be stretched or cut "
                    "off in the game." % (like["width"], like["height"],
                                          new["width"], new["height"]))
            return data, warnings

        if kind == "png":
            if mode == "rgba":
                return formats.png_encode(width, height, body), warnings
            if formats.sniff(body[:32], len(body)) != "png":
                raise StudioError("Drop a PNG image here.")
            return body, warnings

        if kind == "ogg":
            try:
                old = formats.ogg_info(original)
            except ValueError:
                old = {"rate": 0, "channels": 0}
            try:
                new = formats.ogg_info(body)
                data = body
            except ValueError as problem:
                ffmpeg = formats.find_ffmpeg(self.app_dir)
                if not ffmpeg:
                    raise StudioError(
                        "%s The game needs Ogg Vorbis. Save your track as .ogg "
                        "(Audacity can do it), or install ffmpeg so this tool can "
                        "convert it for you." % problem)
                data = formats.to_vorbis(body, source_name, old["rate"],
                                         old["channels"], ffmpeg)
                new = formats.ogg_info(data)
                warnings.append("Converted to Ogg Vorbis.")
            if old["rate"] and (old["rate"], old["channels"]) != (new["rate"], new["channels"]):
                warnings.append(
                    "The original is %d Hz with %d channel(s), yours is %d Hz with "
                    "%d. Match the original if it plays wrong." %
                    (old["rate"], old["channels"], new["rate"], new["channels"]))
            if "bgm" in path.lower():
                warnings.append(
                    "If this music loops, check its .loop file too (search for it "
                    "by name). It still holds the old track's loop points.")
            return data, warnings

        if kind == "gmo" and formats.sniff(body[:32], len(body)) != "gmo":
            raise StudioError(
                "Models must be in the game's own GMO format. This file is not a "
                "GMO. FBX and OBJ files cannot be converted by this tool.")
        if kind == "pak" and pak.parse(body) is None:
            raise StudioError("This file is not a PAK container.")
        if kind == "gmo":
            warnings.append(
                "A model from another character may have different bones and "
                "textures. Test it in the game.")
        return body, warnings

    def _store(self, wad, path, sub, data, source_name, kind):
        self._discard(wad, path, sub)
        name = uuid.uuid4().hex + ".bin"
        with open(os.path.join(self.files_dir, name), "wb") as f:
            f.write(data)
        self.manifest["changes"].append({
            "wad": wad, "path": path, "sub": list(sub), "file": name,
            "source": os.path.basename(source_name)[:120], "kind": kind,
            "size": len(data), "enabled": True})
        self._save()

    def _discard(self, wad, path, sub):
        old = self.change(wad, path, sub)
        if old:
            self.manifest["changes"].remove(old)
            try:
                os.remove(os.path.join(self.files_dir, old["file"]))
            except OSError:
                pass

    def remove(self, wad, path, sub):
        with self.lock:
            self._discard(wad, path, sub)
            self._save()

    def set_enabled(self, wad, path, sub, enabled):
        with self.lock:
            c = self.change(wad, path, sub)
            if c:
                c["enabled"] = bool(enabled)
                self._save()

    # ---- applying ----------------------------------------------------------

    def _signature(self):
        rows = sorted([c["wad"], c["path"], c["sub"], c["file"]]
                      for c in self.manifest["changes"] if c["enabled"])
        return hashlib.sha1(json.dumps(rows).encode()).hexdigest() if rows else ""

    def status(self):
        states = {name: wad.state() for name, wad in self.wads.items()}
        modded = any(s == "modded" for s in states.values())
        wanted = self._signature()
        # The archives know which mod was applied last, even if another window did it.
        tags = {w.applied_tag() for n, w in self.wads.items() if states[n] == "modded"}
        if len(tags) != 1:
            applied = ""
        else:
            tag = tags.pop()
            applied = self.manifest["applied"] if tag is None else tag  # None: older version
        return {"states": states, "modded": modded, "pending": wanted != applied}

    @staticmethod
    def _patch(data, edits):
        """edits: {tuple of entry numbers: bytes} applied inside a PAK."""
        groups = {}
        for chain, value in edits.items():
            groups.setdefault(chain[0], {})[chain[1:]] = value
        replacements = {}
        for index, inner in groups.items():
            chunk = inner.pop(()) if () in inner else pak.entry(data, index)
            replacements[index] = Studio._patch(chunk, inner) if inner else chunk
        return pak.rebuild(data, replacements)

    def build(self, wad_name):
        """Return {internal path: new bytes} for one archive."""
        wad = self.wads[wad_name]
        by_path = {}
        for c in self.manifest["changes"]:
            if c["enabled"] and c["wad"] == wad_name:
                by_path.setdefault(c["path"], {})[tuple(c["sub"])] = self.replacement(c)
        result = {}
        for path, edits in by_path.items():
            if path not in wad.by_name:
                raise StudioError("%s no longer contains %s." % (wad_name, path))
            data = edits.pop(()) if () in edits else wad.read(path)
            result[path] = self._patch(data, edits) if edits else data
        return result

    def apply(self):
        with GAME_LOCK, self.lock:
            if not self.wads:
                raise StudioError("Choose the game folder first.")
            missing = sorted({c["wad"] for c in self.manifest["changes"]
                              if c["enabled"] and c["wad"] not in self.wads})
            if missing:
                raise StudioError("This game folder has no %s." % ", ".join(missing))
            wanted = {c["wad"] for c in self.manifest["changes"] if c["enabled"]}
            plans = {}
            for name, wad in self.wads.items():
                wad.reload()
                if wad.state() == "changed":
                    if name in wanted:
                        wad.restore()  # raises with instructions
                    continue
                plans[name] = self.build(name)  # fails before anything is written
            self.manifest["applied"] = ""
            self._save()
            for name, plan in plans.items():
                self.wads[name].apply(plan, tag=self._signature())
            self.manifest["applied"] = self._signature()
            self._save()
            return sum(1 for c in self.manifest["changes"] if c["enabled"])

    def restore(self):
        with GAME_LOCK, self.lock:
            problems = []
            for wad in self.wads.values():
                try:
                    wad.restore()
                except WadError as error:
                    problems.append(str(error))
            self.manifest["applied"] = ""
            self._save()
            if problems:
                raise StudioError(" ".join(problems))

    def forget_backups(self):
        """Only for archives that something else has already changed."""
        with GAME_LOCK, self.lock:
            for wad in self.wads.values():
                if wad.state() == "changed":
                    wad.forget_backup()
            self._index()

    # ---- sharing -----------------------------------------------------------

    def export_mod(self):
        with self.lock:
            changes = [c for c in self.manifest["changes"] if c["enabled"]]
            if not changes:
                raise StudioError("There is nothing to export yet.")
            buffer = io.BytesIO()
            with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as z:
                listing = []
                for number, c in enumerate(changes):
                    name = "files/%05d.bin" % number
                    z.writestr(name, self.replacement(c))
                    listing.append({"wad": c["wad"], "path": c["path"],
                                    "sub": c["sub"], "file": name,
                                    "source": c["source"]})
                z.writestr("mod.json", json.dumps(
                    {"format": "dr2-mod-studio", "version": 1,
                     "changes": listing}, indent=1))
            return buffer.getvalue()

    def import_mod(self, blob):
        """Add the changes from a shared mod. Returns (added, skipped, replaced).

        replaced counts files you had already changed: the imported version wins.
        """
        try:
            archive = zipfile.ZipFile(io.BytesIO(blob))
            listing = json.loads(archive.read("mod.json"))
            if listing.get("format") != "dr2-mod-studio":
                raise ValueError
            if sum(i.file_size for i in archive.infolist()) > MAX_MOD_BYTES:
                raise StudioError("This mod is too large (over 1 GB).")
            rows = [(str(c["wad"]), str(c["path"]), [int(i) for i in c["sub"]],
                     str(c["file"]), str(c.get("source", "imported")))
                    for c in listing.get("changes", [])]
            rules = [(str(r.get("label") or "rule")[:100], str(r["find"]).strip(),
                      [str(x) for x in r["steps"]], int(r.get("limit", 500)))
                     for r in listing.get("rules", [])]
            if not all(find and steps for _, find, steps, _ in rules):
                raise ValueError
        except (zipfile.BadZipFile, KeyError, ValueError, TypeError, AttributeError):
            raise StudioError("This is not a mod made with DR2 Mod Studio.")
        for _, _, steps, _ in rules:
            if any(step not in formats.EFFECTS for step in steps):
                raise StudioError(
                    "This mod needs a newer DR2 Mod Studio than the one you are running.")
        # Rules look through every picture in the game, so wait until the
        # background scan has found the ones hidden inside .pak files.
        self.wait_for_scan()
        added, skipped, replaced = 0, 0, 0
        with self.lock:
            for wad, path, sub, name, source in rows:
                # Only files that really exist in the game can be replaced.
                if asset_key(wad, path, sub) not in self.asset_index:
                    skipped += 1
                    continue
                try:
                    data = archive.read(name)
                except (KeyError, zipfile.BadZipFile, RuntimeError):
                    skipped += 1
                    continue
                if self.change(wad, path, sub):
                    replaced += 1
                self._store(wad, path, sub, data, source,
                            self.kind_of(wad, path, sub))
                added += 1
            for label, find, steps, limit in rules:
                a, k, r = self._apply_rule(label, find, steps, limit)
                added, skipped, replaced = added + a, skipped + k, replaced + r
        return added, skipped, replaced

    def _apply_rule(self, label, find, steps, limit):
        """Change every matching picture of THIS game, e.g. turn all sprites upside down.

        The effect starts from the game's own original picture, so importing the
        same mod twice gives the same result. Returns (added, skipped, replaced).
        """
        words = find.lower().split()
        matches = []
        for a in self.assets:
            if a["kind"] != "tga":
                continue
            name = a["path"].lower() + (" #" + ".".join(map(str, a["sub"])) if a["sub"] else "")
            if all(w in name for w in words):
                matches.append(a)
        matches.sort(key=lambda a: (a["path"].lower(), a["sub"], a["wad"]))
        if not matches:
            return 0, 1, 0  # the mod is for files this game does not have
        added = skipped = replaced = spent = 0
        for a in matches[:max(1, min(limit, 5000))]:
            if spent > MAX_RULE_BYTES:
                skipped += 1
                continue
            wad, path, sub = a["wad"], a["path"], a["sub"]
            try:
                original = self.original(wad, path, sub)
                like = formats.tga_info(original)
                width, height, rgba = formats.tga_decode(original)
                data, _ = formats.tga_encode(
                    width, height, formats.tga_effect(width, height, rgba, steps), like)
            except (ValueError, struct.error, IndexError, OSError, StudioError, WadError):
                skipped += 1
                continue
            if self.change(wad, path, sub):
                replaced += 1
            self._store(wad, path, sub, data, label, "tga")
            spent += len(data)
            added += 1
        skipped += max(0, len(matches) - max(1, min(limit, 5000)))
        return added, skipped, replaced
