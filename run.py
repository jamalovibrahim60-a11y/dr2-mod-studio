"""Start DR2 Mod Studio and open it in your web browser."""

import argparse
import os
import sys
import threading
import webbrowser

if sys.version_info < (3, 9):
    sys.exit("DR2 Mod Studio needs Python 3.9 or newer: https://www.python.org/downloads/")

APP_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, APP_DIR)

from studio import server  # noqa: E402
from studio.project import Studio, StudioError, find_game_folders  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--game", help="game folder to open")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--data", help="where to keep your mod (default: my_mod)")
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()

    studio = Studio(APP_DIR, args.data)
    folders = [args.game, studio.manifest.get("game_dir")] + find_game_folders()
    for folder in folders:
        if folder and os.path.isdir(folder):
            try:
                studio.open_game(folder)
                break
            except (StudioError, OSError) as error:
                print("Could not open %s: %s" % (folder, error))

    web, url = server.create(studio, args.port, open_browser=not args.no_browser)
    print("DR2 Mod Studio is running.\n")
    print("If your browser does not open, paste this into it:\n  %s\n" % url)
    print("Keep this window open while you use the tool.", flush=True)
    if not args.no_browser:
        threading.Timer(0.5, webbrowser.open, [url]).start()
    try:
        web.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        web.server_close()


if __name__ == "__main__":
    main()
