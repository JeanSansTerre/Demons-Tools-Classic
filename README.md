# Demon's Tools Classic

A cheat and training window for **Demon's Souls (US, BLUS30443)** running in **Soulbrandt** (the PC static
recompilation). It is meant for offline play, practice and speedrun preparation.

The app only reads and writes the game's data in memory. It never injects or calls game code, and it works with a
stock Soulbrandt (tested with 0.2.1).

> **Offline only.** The app refuses to change anything while the game is online. Back up your save before using
> anything that edits your character or inventory. Use it at your own risk.

## Use

1. Download the zip from the Releases page and unzip it anywhere.
2. Double-click `Demons_Tools_Classic.exe`.
3. Press **Start game** (it finds Soulbrandt.exe, or asks where it is), or start Soulbrandt yourself.
   The window attaches by itself and says so at the top.
4. Tick what you want. Things that need a loaded character take effect once you are in game.
5. Hotkeys are set on the **Hotkeys** tab (none are set by default) and work while the game has the focus.

You need Soulbrandt with the US version of the game (BLUS30443). Windows may warn about the exe because the program
reads and writes another program's memory; that is how it works.

**Updates:** the window shows its version at the bottom. **Check for updates** asks GitHub for the latest release, only
when you press it, and nothing else in the program goes online. If there is a newer version the button becomes
**Update to x.y.z**: it downloads the release, closes the window, swaps in the new exe and starts it again. Your
settings, saved spots and own pictures are kept. (Run from the `.pyw` instead of the exe, the button opens the
download page.)

Settings, hotkeys, your saved spots and a log are written next to the exe
(`soulbrandt_cheats_settings.json`, `demons_tools_keys.json`, `demons_tools_spots.json`, `soulbrandt_cheats.log`).

## What it does

**Player**: no damage, no death, infinite stamina, MP, consumables and arrows, no roll or backstep, one hit kills,
set your own HP (and CRR / full HP buttons), body form, save and load position, edit stats and souls.

**Enemies**: no damage and no death for everyone, AI off. For the locked-on enemy: kill, freeze, set HP (full, 75,
50, 25 %), and live bars for HP, bleed, poison and plague with status indicators (also in a small always-on-top
Target window).

**Travel**: warp to archstones, fog gates and your own saved spots.

**Items**: spawn weapons (with infusion and upgrade level), arrows, armor, rings, consumables, key items and upgrade
materials; learn spells and miracles. Search across all categories.

**Utility**: no clip (fly with the controller: left stick moves, right stick up and down), spell and miracle
memorization without the Nexus trainer, open the Phalanx door, kill the Fool's Idol dregling, world tendency per
archstone (and all Pure Black / Pure White).

**Game**: game speed with a ticked switch and faster / slower hotkeys, Quitout (back to the title without saving),
skip the tutorial, and start options for new characters: NG+5, a chosen starting weapon, all Pure Black or all Pure
White at the start. The start options begin unticked every time the app starts.

**Hotkeys**: every action with its key.

## Pictures and icon

The `images` folder holds three small pictures (`ball_red.png`, `ball_blue.png`, `ball_empty.png`) used for the slot
circles in the Spell Memorization window, and `Demons_Tools_Classic.ico` next to the program is the window icon. They are
fan-made, AI-assisted pictures; the slot circles echo the Demon's Souls magic menu and the icon loosely resembles the
Nexial Binding. They are **not** under the MIT license and are not original game assets. Demon's Souls and its artwork
belong to their respective owners, and this project is not affiliated with or endorsed by them. If a rights holder asks
for any of these to be removed, they will be removed.

The program works without them: delete the `images` folder and the icon, or replace the files with your own (transparent
PNGs of any square size, any .ico), and it draws plain circles and uses the default icon instead.

## Limits

- Only the US version (BLUS30443) in Soulbrandt is supported; addresses are those of that executable.
- Some things only work in a loaded level and do nothing in the menu.
- Infinite item and equip burden were looked into and not found.
- Written and tested by one person against one game version.

## Credits and notes

- Item and weapon id lists come from the community RPCS3 / Soulbrandt cheat tables (FearLess Cheat Engine),
  spell slot costs and stat thresholds from the Demon's Souls wiki.
- Inspired by SilkySouls and SilkySouls2 by borgCode. The debug-menu research owes a lot to gibbed's
  DemonsSoulsDebug.
- Not affiliated with FromSoftware, Sony, Bluepoint or the Soulbrandt authors. Demon's Souls is a trademark of its owners.

## For developers

To run from source instead of the exe, you need 64-bit Python 3 with tkinter (the python.org installer has it) and
no other packages: double-click `Demons_Tools_Classic.pyw`.

**Publishing a version:** upload the changed files, then on GitHub choose **Releases, Draft a new release**, type a tag
such as `v1.1.0` and publish. The workflow in `.github/workflows/release.yml` puts that version into the program, builds
the exe on a Windows machine, zips it with the icon, pictures, README and LICENSE, and attaches the zip to the release.
The in-app update button downloads that zip, so keep one `.zip` per release.

To build the exe yourself, double-click `build_exe.bat` on Windows. It installs PyInstaller and writes
`dist\Demons_Tools_Classic.exe`. Keep the exe next to `Demons_Tools_Classic.ico` and the `images` folder: the program
looks for them, and saves its settings, in the folder the exe is in.

## License

MIT, see `LICENSE`.
