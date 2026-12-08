"""A small web server that only this computer can reach.

Every /api request needs a random token that is created at start-up, so other
web pages open in your browser cannot control the tool.
"""

import hmac
import json
import os
import re
import secrets
import shutil
import threading
import urllib.parse
import uuid
import webbrowser
from collections import OrderedDict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import formats, pak
from .project import GAME_LOCK, Studio, StudioError, asset_key, find_game_folders
from .wad import WadError

MAX_BODY = 1 << 29  # 512 MB
WEB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")
STATIC = {"/": ("index.html", "text/html"),
          "/app.js": ("app.js", "text/javascript"),
          "/style.css": ("style.css", "text/css")}


class Handler(BaseHTTPRequestHandler):
    studio = None
    token = ""
    cache = OrderedDict()
    open_browser = True
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    # ---- plumbing ----------------------------------------------------------

    def send(self, body, content_type="application/json", status=200, extra=()):
        if isinstance(body, (dict, list)):
            body = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cache-Control", "no-store")
        for key, value in extra:
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)

    def download(self, data, filename):
        quoted = urllib.parse.quote(filename)
        self.send(data, "application/octet-stream", extra=[
            ("Content-Disposition", "attachment; filename*=UTF-8''" + quoted)])

    def host_ok(self):
        port = self.server.server_address[1]
        return self.headers.get("Host") in ("127.0.0.1:%d" % port,
                                            "localhost:%d" % port)

    def route(self, method):
        url = urllib.parse.urlsplit(self.path)
        query = dict(urllib.parse.parse_qsl(url.query))
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if not 0 <= length <= MAX_BODY:
            self.close_connection = True
            return self.send({"error": "That file is too large."}, status=413)
        body = self.rfile.read(length) if length else b""

        if not self.host_ok():
            return self.send({"error": "Wrong host."}, status=403)
        if method == "GET" and url.path in STATIC:
            name, content_type = STATIC[url.path]
            with open(os.path.join(WEB, name), "rb") as f:
                return self.send(f.read(), content_type + "; charset=utf-8")
        given = self.headers.get("X-Token") or query.get("t", "")
        if not hmac.compare_digest(given.encode(), self.token.encode()):
            return self.send({"error": "Open the tool from its own start link."},
                             status=403)
        handler = getattr(self, "%s_%s" % (method.lower(),
                                           url.path.removeprefix("/api/")), None)
        if not url.path.startswith("/api/") or handler is None:
            return self.send({"error": "Not found."}, status=404)
        try:
            handler(query, body)
        except (StudioError, WadError, ValueError) as error:
            self.send({"error": str(error)}, status=400)
        except PermissionError:
            self.send({"error": "Windows would not let the tool write that file. "
                       "Close the game (and any other mod tool) and try again."},
                      status=400)
        except OSError as error:
            self.send({"error": "File problem: %s" % error}, status=400)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as error:  # show it instead of a silent hang
            self.send({"error": "Unexpected problem: %r" % error}, status=500)

    def do_GET(self):
        self.route("GET")

    def do_POST(self):
        self.route("POST")

    @staticmethod
    def target(query):
        sub = [int(i) for i in query.get("sub", "").split(".") if i]
        return query.get("wad", ""), query.get("path", ""), sub

    # ---- reading -----------------------------------------------------------

    def get_state(self, query, body):
        s = self.studio
        with GAME_LOCK, s.lock:
            info = s.status() if s.wads else {"states": {}, "modded": False,
                                              "pending": False}
            changes = [dict(c, found=asset_key(c["wad"], c["path"], c["sub"])
                            in s.asset_index) for c in s.manifest["changes"]]
            counts = {}
            for a in s.assets:
                counts[a["category"]] = counts.get(a["category"], 0) + 1
            counts["all"] = len(s.assets)
            info.update(game_dir=s.game_dir, title=s.title, changes=changes, counts=counts,
                        scan=dict(s.scan), wads=sorted(s.wads),
                        last_dir=s.manifest.get("game_dir", ""),
                        ffmpeg=bool(formats.find_ffmpeg(s.app_dir)))
        self.send(info)

    def get_candidates(self, query, body):
        self.send(find_game_folders())

    def get_dirs(self, query, body):
        path = query.get("path") or os.path.expanduser("~")
        path = os.path.abspath(path)
        try:
            names = sorted((e.name for e in os.scandir(path)
                            if e.is_dir() and not e.name.startswith(".")),
                           key=str.lower)
            wads = any(n.lower().endswith(".wad") for n in os.listdir(path))
        except OSError:
            names, wads = [], False
        drives = []
        if os.name == "nt":
            drives = [d + ":\\" for d in "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
                      if os.path.exists(d + ":\\")]
        parent = os.path.dirname(path)
        self.send({"path": path, "parent": parent if parent != path else "",
                   "dirs": [{"name": n, "path": os.path.join(path, n)}
                            for n in names], "drives": drives, "has_wads": wads})

    def get_assets(self, query, body):
        with self.studio.lock:
            total, items = self.studio.search(
                query.get("category", "all"), query.get("q", ""),
                query.get("wad", ""), max(0, int(query.get("offset", 0))),
                min(300, int(query.get("limit", 120))))
        self.send({"total": total, "items": items})

    def _bytes(self, query):
        """The original bytes, or the user's replacement with which=mine."""
        wad, path, sub = self.target(query)
        with self.studio.lock:
            self.studio.asset(wad, path, sub)
            if query.get("which") == "mine":
                change = self.studio.change(wad, path, sub)
                if not change:
                    raise StudioError("There is no replacement for this file.")
                return self.studio.replacement(change), change["file"]
            return (self.studio.original(wad, path, sub),
                    "%s|%d" % (asset_key(wad, path, sub), self.studio._generation))

    def get_info(self, query, body):
        wad, path, sub = self.target(query)
        with self.studio.lock:
            kind = self.studio.kind_of(wad, path, sub)
            change = self.studio.change(wad, path, sub)
            original = self.studio.original(wad, path, sub)
            versions = {"original": original}
            if change:
                versions["mine"] = self.studio.replacement(change)
        result = {"kind": kind, "change": change}
        for which, data in versions.items():
            info = {"size": len(data)}
            try:
                if kind == "tga":
                    tga = formats.tga_info(data)
                    info.update(width=tga["width"], height=tga["height"],
                                bpp=tga["bpp"])
                elif kind == "ogg":
                    info.update(formats.ogg_info(data))
                elif kind == "pak":
                    info["entries"] = len(pak.parse(data) or [])
                elif kind == "loop" or (kind == "other" and len(data) <= 512):
                    text = data.decode("ascii", "replace")
                    if data and all(c.isprintable() or c in "\r\n\t" for c in text) \
                            and "�" not in text and len(data) <= 4096:
                        info["text"] = text
                    elif data and len(data) % 4 == 0 and len(data) <= 512:
                        info["numbers"] = [
                            int.from_bytes(data[i:i + 4], "little")
                            for i in range(0, len(data), 4)]
            except ValueError as error:
                info["problem"] = str(error)
            result[which] = info
        self.send(result)

    def get_preview(self, query, body):
        data, identity = self._bytes(query)
        size = int(query.get("size", 0))
        kind = formats.sniff(data[:32], len(data))
        if kind == "tga":
            key = (identity, len(data), size)
            png = self.cache.get(key) if size else None
            if png is None:
                width, height, rgba = formats.tga_decode(data)
                if size:
                    width, height, rgba = formats.shrink(width, height, rgba,
                                                         max(32, size))
                png = formats.png_encode(width, height, rgba)
                if size:
                    self.cache[key] = png
                    while len(self.cache) > 600:
                        self.cache.popitem(last=False)
            return self.send(png, "image/png")
        if kind == "png":
            return self.send(data, "image/png")
        if kind == "ogg":
            return self.send_audio(data)
        raise StudioError("No preview for this type of file.")

    def send_audio(self, data):
        """Audio players need byte ranges so you can skip around."""
        wanted = self.headers.get("Range", "")
        if wanted.startswith("bytes=") and "," not in wanted:
            first, _, last = wanted[6:].partition("-")
            try:
                start = int(first) if first else max(0, len(data) - int(last))
                end = int(last) if first and last else len(data) - 1
            except ValueError:
                start, end = 0, len(data) - 1
            end = min(end, len(data) - 1)
            if 0 <= start <= end:
                return self.send(data[start:end + 1], "audio/ogg", 206, [
                    ("Accept-Ranges", "bytes"),
                    ("Content-Range", "bytes %d-%d/%d" % (start, end, len(data)))])
        self.send(data, "audio/ogg", extra=[("Accept-Ranges", "bytes")])

    def get_download(self, query, body):
        data, _ = self._bytes(query)
        _, path, sub = self.target(query)
        name = path.rsplit("/", 1)[-1]
        kind = formats.sniff(data[:32], len(data))
        if sub:
            extension = {"video": "ivf", None: "bin"}.get(kind, kind)
            name = "%s_%s.%s" % (os.path.splitext(name)[0],
                                 "_".join(map(str, sub)), extension)
        if query.get("as") == "png" and kind == "tga":
            data = formats.png_encode(*formats.tga_decode(data))
            name = os.path.splitext(name)[0] + ".png"
        self.download(data, name)

    def get_export(self, query, body):
        self.download(self.studio.export_mod(), "my_dr2_mod.zip")

    # ---- changing ----------------------------------------------------------

    def post_open(self, query, body):
        problems = self.studio.open_game(json.loads(body)["path"])
        self.cache.clear()
        self.send({"problems": problems})

    def post_replace(self, query, body):
        wad, path, sub = self.target(query)
        warnings = self.studio.replace(
            wad, path, sub, body, query.get("name", "file"),
            query.get("mode", "file"), int(query.get("width", 0)),
            int(query.get("height", 0)))
        self.send({"warnings": warnings})

    def post_remove(self, query, body):
        self.studio.remove(*self.target(query))
        self.send({})

    def post_toggle(self, query, body):
        self.studio.set_enabled(*self.target(query),
                                query.get("enabled") == "1")
        self.send({})

    def post_apply(self, query, body):
        self.send({"count": self.studio.apply()})

    def post_restore(self, query, body):
        self.studio.restore()
        self.send({})

    def post_forget(self, query, body):
        self.studio.forget_backups()
        self.send({})

    def post_import(self, query, body):
        if query.get("into") == "new":
            url, added, skipped = open_window(self.studio, body, query.get("name", ""),
                                              self.open_browser)
            return self.send({"added": added, "skipped": skipped, "replaced": 0,
                              "url": url})
        added, skipped, replaced = self.studio.import_mod(body)
        self.send({"added": added, "skipped": skipped, "replaced": replaced, "url": ""})

    def post_quit(self, query, body):
        self.send({})
        # Wait for any write in progress before stopping.
        def stop():
            with GAME_LOCK, self.studio.lock:
                self.server.shutdown()
        threading.Thread(target=stop).start()


class LocalServer(ThreadingHTTPServer):
    # On Windows "reuse address" would let two copies share one port.
    allow_reuse_address = os.name != "nt"
    daemon_threads = True


def create(studio, port=8765, open_browser=True):
    token = secrets.token_urlsafe(24)
    handler = type("BoundHandler", (Handler,), {
        "studio": studio, "token": token, "cache": OrderedDict(),
        "open_browser": open_browser})
    try:
        server = LocalServer(("127.0.0.1", port), handler)
    except OSError:
        server = LocalServer(("127.0.0.1", 0), handler)
    url = "http://127.0.0.1:%d/#%s" % (server.server_address[1], token)
    return server, url


# ---- extra windows -------------------------------------------------------------

WINDOWS = []  # servers of the extra windows, so they can be closed together


def window_name(file_name):
    base = os.path.splitext(os.path.basename(file_name or ""))[0]
    return re.sub(r"[^\w .-]", "", base).strip(" .")[:40] or "mod"


def _serve(web):
    try:
        web.serve_forever()
    finally:
        web.server_close()


def open_window(parent, blob, file_name, open_browser=True):
    """Import a shared mod into a new, separate mod and open it in its own window.

    Returns (url, added, skipped). url is "" when nothing in the mod fits this game
    (then no window is opened and nothing is left on disk).
    """
    if not parent.game_dir:
        raise StudioError("Choose the game folder first.")
    name = window_name(file_name)
    folder = os.path.join(os.path.dirname(os.path.abspath(parent.data_dir)),
                          "imported_mods", "%s-%s" % (name, uuid.uuid4().hex[:6]))
    child = Studio(parent.app_dir, folder)
    try:
        child.open_game(parent.game_dir)
        child.wait_for_scan()
        added, skipped, _ = child.import_mod(blob)
        if added:
            child.manifest["title"] = "Imported mod: " + name
            child._save()
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    if not added:
        shutil.rmtree(folder, ignore_errors=True)
        return "", 0, skipped
    web, url = create(child, 0, open_browser)
    WINDOWS.append(web)
    threading.Thread(target=_serve, args=(web,), daemon=True).start()
    if open_browser:
        webbrowser.open(url)
    return url, added, skipped


def close_windows():
    while WINDOWS:
        WINDOWS.pop().shutdown()
