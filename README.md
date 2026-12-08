# DR2 Mod Studio

A friendly, point-and-click tool for modding the PC version of **Danganronpa 2: Goodbye Despair**. Swap textures, music and models by dragging files onto a page in your browser. There is nothing to unpack, convert or hand-edit, and your original game files stay safe.

> **Unofficial fan project.** It is not made by, affiliated with, or endorsed by the game's developers or publisher. *Danganronpa* and *Goodbye Despair* are trademarks of their owners. This repository contains **no game files or artwork**. You need your own copy of the game, and the tool only reads and changes that copy on your computer.

## What it can do

- **Finds your game** automatically (Steam), or you can paste or click your way to the game folder.
- **Browse everything inside the game's archives.** Textures show thumbnails, and you can search by file name. Pictures hidden inside nested `.pak` files are found too.
- **Replace textures.** Drop a PNG, JPG or TGA. It is converted to the same TGA style as the original and, by default, resized to the original size so the game does not stretch it. Turn resizing off to keep your exact pixels.
- **Replace music and sound.** Drop an Ogg Vorbis file. With [ffmpeg](https://ffmpeg.org/) installed, MP3 and WAV are converted for you. The original and your track sit side by side with players, and the small `.loop` files that hold loop points can be edited with number boxes.
- **Replace models.** Drop a `.gmo` model. The tool checks the file really is a GMO before accepting it. *Experimental: see [Limitations](#limitations).*
- **Apply and undo with one click.** "Apply to game" installs your changes, and "Restore original game" puts the archives back exactly as they were.
- **Share mods.** Export your changes as one zip and import mods from other people. When you import, you choose whether to **add it to your current mod** or **open it in a new window**, so someone else's mod never mixes with yours.
- **Rule-based mods.** A mod can hold rules instead of pictures, for example "find every character sprite and flip it upside down". Rules run on your own copy of the game when you import, so such a mod contains none of the game's art.

## Your game stays safe

- Original data is **never overwritten**. Your replacements are added at the end of the archive, and only the small table that points to the files is changed.
- Before the first change, the tool saves a backup of that table. **Restore** writes it back and cuts the archive to its original length, which gives a byte-for-byte identical file.
- If the game is updated by Steam, or another tool changes the archive, the tool notices and tells you to use *Verify integrity of game files* in Steam instead of guessing.
- If an apply is interrupted (power cut, crash), the next start detects it and can restore.
- The tool runs only on your computer (`127.0.0.1`). Every request needs a random token created at each start, and requests with an unexpected host name are refused.

## Install and start

You need **Python 3.9 or newer** ([python.org](https://www.python.org/downloads/)). There is nothing else to install.

1. Download this repository (green **Code** button, then **Download ZIP**) and unzip it somewhere. Do not run it from inside the zip.
2. **Windows:** double-click `Start Windows.bat`.
   **macOS / Linux:** run `./start_mac_linux.sh` in a terminal.
3. Your browser opens the Studio. Keep the black window open while you use it. **Quit** in the Studio stops it.

Or run it yourself: `python run.py` (options: `--game <folder>`, `--port 8765`, `--data <folder>`, `--no-browser`).

## How to use it

1. If the game is not found automatically, paste its folder address (in Steam: right-click the game, **Manage**, **Browse local files**) or click through the folder list, then press **Open folder**.
2. Pick a file. Textures show thumbnails, and you can search by name.
3. Drag your file onto **Your version**.
4. Close the game, then press **Apply to game**.

**Restore original game** undoes everything. Your replacements stay in your list, so you can apply them again later.

Your own changes live in the `my_mod` folder next to the program. Imported mods opened in a new window are kept in `imported_mods`.

## Limitations

- Made for the **PC (Steam) version** only. The archive layout follows the community's published documentation, and it has been tested on a real install, but not on every version or region.
- It can only **replace files the game already has**. It cannot add new files, so it cannot add new characters or scenes from scratch.
- It **cannot edit scripts** (the `.lin` files that hold the story and dialogue). You can swap a script file for another one, but editing needs a separate script tool.
- **Models are experimental.** GMO files are recognised by their header, and that check has not been verified against the PC game's models. Test any model in the game, and use **Restore** if something looks wrong.
- Music replacements keep the old track's loop data until you edit its `.loop` file.
- The game can use only one mod at a time. With several windows open, the one you press **Apply to game** in last is the one in the game.

## Project layout

| Path | What it is |
| --- | --- |
| `run.py` | Starts the local server and opens the browser |
| `studio/wad.py` | Reads the game's `.wad` archives and installs and restores changes safely |
| `studio/pak.py` | Reads and rebuilds `.pak` containers (including nested ones) |
| `studio/formats.py` | Recognises file types and converts TGA, PNG and Ogg files |
| `studio/project.py` | Your mod: replacements, apply, restore, export and import |
| `studio/server.py` | The small local web server behind the page |
| `studio/web/` | The page itself (HTML, CSS and JavaScript, with no outside libraries) |

It uses only Python's standard library, and the page needs no internet connection.

## Contributing

Bug reports and ideas are welcome, especially from people with other versions of the game. If something does not work, please say which version of the game you have and include the message the tool showed.

## License

MIT. See `LICENSE`. This applies to the tool's code only, and does not cover the game or anything extracted from it.
