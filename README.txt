DR2 Mod Studio
Replace textures, music and models in Danganronpa 2: Goodbye Despair (PC).

IMPORTANT: this has only been tested with stand-in files that imitate the game's
formats, plus real use by one player. Try one small change first.

START
  1. Install Python 3.9 or newer from https://www.python.org/downloads/
     On Windows, tick "Add python.exe to PATH" during setup.
  2. Unzip this folder somewhere (do not run it from inside the zip).
  3. Windows: double-click "Start Windows.bat".
     Linux or macOS: run  ./start_mac_linux.sh
  4. The tool opens in your web browser. It runs only on your computer and
     needs no internet. Keep the black window open while you use it.

UPDATING FROM AN OLDER VERSION
  Copy the files from this zip over your old folder and say yes to replace.
  Your changes live in the "my_mod" folder, which is not in the zip, so they
  are kept. A mod already applied to the game is still recognised.

USE
  1. If the game is not found automatically, choose its folder. Either paste
     its address (in Steam: right-click the game > Manage > Browse local
     files), or click through the folder list (each click puts that folder's
     address in the box). Then press "Open folder".
  2. Pick a file. Textures show thumbnails; search by name.
  3. Drag your file onto "Your version".
  4. Close the game, then press "Apply to game".
  "Restore original game" undoes everything. Your replacements stay in the list.

SHARING MODS
  Export my mod   makes a zip with only your replacements.
  Import a mod    loads such a zip. If you already have changes, you choose:
    Add to my current mod   The imported files join your list. A file you had
                            already changed takes the imported version.
    Open in a new window    The imported mod stays separate from yours. It is
                            saved in the "imported_mods" folder. To open it
                            again later, import its zip again.
  The game can only use one mod at a time. If two windows are open, the one
  you press "Apply to game" in last is the one in the game. The other window
  then shows "Changes not in the game yet".
  Quit closes every window.
  Some mods are made of rules instead of pictures (for example "Funny Mod"
  turns every character sprite upside down). They look through YOUR copy of
  the game when you import them, and they never contain the game's art.
  The tool tells you if nothing in your game matched.

WHAT YOU CAN REPLACE
  Textures  Drop PNG, JPG or TGA. It is converted to the original's TGA style.
            Tip: "Save original as PNG", edit it, drop it back.
  Music     Drop Ogg Vorbis (.ogg). MP3, WAV and others work if ffmpeg is
            installed, or if ffmpeg.exe is placed in this folder.
  Loops     Each looping track may have a .loop file. Its numbers can be edited,
            but their exact meaning is not documented: experiment.
  Models    Only swap one .gmo file for another. There is no 3D preview and no
            FBX or OBJ import.

GOOD TO KNOW
  - If a change does not show up, the same picture may exist in another archive
    (for example dr2_data_us.wad). Search for the name and check each one.
  - The tool never overwrites original game data. It adds your files at the end
    of the .wad and notes the original state in a ".modstudio-backup" file next
    to it. Do not delete that file while the game is modded.
  - Do not use it together with another tool that rewrites the same .wad.
  - If anything goes wrong: Steam > right-click the game > Properties >
    Installed Files > Verify integrity of game files.
  - Only share work you may share.
