# Demon's Tools Classic

A cheat and training window for **Demon's Souls (US, BLUS30443)** running in **Soulbrandt** (the PC static
recompilation). It is meant for offline play, practice and speedrun preparation.

The app only reads and writes the game's data in memory, and it works with a stock Soulbrandt (tested with 0.2.1). It
never injects anything into the game. The one part that runs inside the game is the optional game mod, a Soulbrandt plugin
for the hidden views and for repeating enemy attacks: you install it with a button, then allow it in Soulbrandt yourself.

> **Offline only.** The app refuses to change anything while the game is online. Back up your save before using
> anything that edits your character or inventory. Use it at your own risk.
<img width="630" alt="The app's window, on the Cheats tab" src="docs/app-window-compact.png" />

## Use

1. Download `Demons_Tools_Classic.exe` from the Releases page and put it in a folder of its own (not Program Files).
2. Double-click it.
3. Press **Start game** (it finds Soulbrandt.exe, or asks where it is), or start Soulbrandt yourself.
   The window attaches by itself and says so at the top.
4. Tick what you want. Things that need a loaded character take effect once you are in game.
5. Hotkeys are set on the **Hotkeys** tab (none are set by default): click a key to change it. They work whatever window is
   in front, also before the game runs. Tick **Only in the game** there if you don't want that.

You need Soulbrandt with the US version of the game (BLUS30443). Windows may warn about the exe because the program
reads and writes another program's memory; that is how it works.

**Updates:** the window shows its version at the top right. The app asks GitHub for the latest release when it
starts (you can turn that off on the **Settings** tab) and when you press **Check for updates**. Nothing else in the program
goes online. If there is a newer version the button becomes
**Update to x.y.z**: it downloads the new exe, swaps it in, closes the window and starts the new one. Your
settings, hotkeys and saved spots are kept. (Run from the `.pyw` instead of the exe, the button opens the
download page.)

**Test builds:** tick **Get test builds** on the **Settings** tab to also be offered the newest test build,
made after every change and before it is released. It can also be
[downloaded here](https://github.com/JeanSansTerre/Demons-Tools-Classic/releases/download/latest-test/Demons_Tools_Classic.exe).

Settings, hotkeys, your saved spots and a log are written next to the exe
(`soulbrandt_cheats_settings.json`, `demons_tools_keys.json`, `demons_tools_spots.json`, `soulbrandt_cheats.log`).

## What it does

The tabs are named and ordered like those of Hunter's Practice Tool and Tools of P. What you tick stays ticked until
you close the app, also when the game closes (except **Freeze game**). **Disable all**, at the top right, turns
every cheat off, and **Quitout** goes back to the title without saving.

**Cheats**: for you, no death, no damage, one-shot kill, no roll or backstep, infinite stamina, MP, items, arrows, durability and
poise (hits hurt but don't stagger you), and immunity to poison, plague and bleed. For everyone, no death and no damage.
For enemies, **Disable AI**. No clip (fly with the controller: left stick moves, right trigger up,
left trigger down; switching it off puts you on the ground straight below, without fall damage).
Game speed from 0.01x to 5x, a separate speed for you and for the enemies (in fact everyone but you; it applies to steps,
attacks and rolls, not to falling), with faster / slower hotkeys, and freeze the game (it all but stops, loading screens
and Quitout included, until you untick it). Start options for new characters: a chosen starting weapon, NG+5, all Pure Black
or all Pure White (they begin unticked every time the app starts).

**Player**: set your own HP (and full HP / CRR buttons), souls and stats, body form, repair or break what is in either
hand, save and load position (kept when you close the app).

**Enemies**: for the locked-on enemy, live bars for HP, bleed, poison and plague with status indicators, and whether hits
stagger it (also in a small always-on-top Target window), set HP (full, 75, 50, 25 %), kill and freeze. With the game mod from the
**Settings** tab, also: repeat its last attack, or pick which attack it does (see below).

**World**: world tendency per archstone (and all Pure Black / Pure White), open the Phalanx
door, kill the Fool's Idol dregling, skip the tutorial.

**Warps**: archstones and fog gates, world by world, and your own saved spots.

**Items**: get weapons (with infusion and upgrade level), arrows, armor, rings, consumables, key items and upgrade
materials; learn spells and miracles. Search across all categories.

**Menus**: open any merchant's shop (with everything they ever sell), learn spells and miracles, take items out of
storage or put them in, repair, upgrade weapons with Boldwin or Ed, level up, and memorize spells and miracles, from
anywhere. These are the game's own menus: you pay as usual, and close them with the controller.

**Debug**: hitboxes, navmesh, event triggers and more, drawn in the game: see below.

**Hotkeys**: every action with its key.

**Settings**: where Soulbrandt is, the game mod, updates and test builds.

## Hidden views in the game

The game still has the code its developers used to draw hitboxes. A small plugin (`plugin/demons_tools_classic.c`) makes it run
again, and uses it to draw other things players never see. It needs Soulbrandt 0.2.2 or newer, on Windows.

1. On the **Settings** tab, under **Game mod**, press **Install** while the game is closed.
2. Start Soulbrandt, open **Mods** (F1), choose `demons_tools_classic.dll` under **Plugins**, then **I trust it** and
   **Restart now**. Soulbrandt asks this for every plugin, and the app never answers for you.
3. On the **Debug** tab, tick what you want to see. Each box has its own hotkey on the **Hotkeys** tab. Nothing shows until you tick it, and
   closing the app hides everything again.

| Box | What it shows |
|---|---|
| Hitboxes: characters, attacks | the body the game uses for collisions (not the parts of it that can be hit), and each attack |
| Hurtboxes | the parts of each body that attacks can hit, up to 20 m away |
| Map collision near you | the walls, floors and objects that stop you, which can differ from what you see, up to 12 m around you; less far where there are many |
| Navmesh near you | the floor that enemies can walk on, up to 12 m around you |
| Event triggers near you | the zones that the game's events watch, up to 40 m away |
| Enemy paths | the way an enemy has worked out |
| Enemy sight | where each enemy would see your feet, up to the first wall or obstacle, and the circle where it notices you from any side |
| Sound range | how far the noises heard by enemies carry, as a filled circle, while they last |
| Hide map, objects, characters, effects | stops drawing them |
| 3D sight and sound | enemy sight within 20 m, up and down too, and sounds as balls, instead of flat on the ground |
| Filled shapes | hitboxes, map collision and navmesh: filled, instead of lines only |
| Show through walls | walls no longer hide the shapes; characters still hide the lines behind them, but not filled shapes |

## Repeating an enemy's attack

The same plugin can make an enemy do one attack over and over, to practise against it. On the **Enemies** tab, with the
plugin running and the enemy locked on:

- **Repeat last action**: it keeps doing what it did last. If it hasn't attacked yet, it repeats its first one.
- **Pick next attack**: it chooses by itself again, and the next attack it does becomes the repeated one.
- **Attack**: a list of what this kind of enemy has done since you started the game. Pick one, or **Its own choice** to
  stop. The game has numbers for most attacks, not names; **Last attack** below the list tells you which one you just saw.

The enemy finishes what it is doing first, and walks up to you when the attack needs it. When it can't do the attack (it
is flying, for example), it does something else and tries again. The choice stays when you lock on to another enemy of
the same kind, and only the enemy you locked on to last is affected. There are hotkeys for all of it: **Repeat last
action**, **Pick next attack** and **Attack list: next one**. Attacks that belong to a boss's scripted scenes can't be
repeated.

## About the plugin

Soulbrandt keeps the game offline while a plugin is on.

When an update of the app brings a new version of the plugin, the app installs it by itself once the game is closed, and
Soulbrandt asks you to allow the changed file again. **Remove** takes everything away. In early test builds the file was
called `hitboxes.dll`: the app replaces it with the new one, so that the game never loads both.

The app adds the plugin to Soulbrandt's mod profile (`mods\soulbrandt.me3`) and leaves your own mods as they are. If you
had no profile, it makes one with the mods you have on: Soulbrandt's Mods window then shows them but can't change them
until you press **Remove**.

## Icon

`Demons_Tools_Classic.ico` is the window icon, packed inside the exe. It is a fan-made, AI-assisted picture that loosely
resembles the Nexial Binding. It is **not** under the MIT license and is not an original game asset. Demon's Souls and
its artwork belong to their respective owners, and this project is not affiliated with or endorsed by them. If a rights
holder asks for it to be removed, it will be removed.

To use your own, put an .ico file with the same name next to the exe.

## Limits

- Only the US version (BLUS30443) in Soulbrandt is supported; addresses are those of that executable.
- Some things only work in a loaded level and do nothing in the menu.
- Infinite item and equip burden were looked into and not found.
- Written and tested by one person against one game version.

## Credits and notes

- Item and weapon id lists come from the community RPCS3 / Soulbrandt cheat tables (FearLess Cheat Engine),
  spell slot thresholds from the Demon's Souls wiki.
- Inspired by SilkySouls and SilkySouls2 by borgCode. The debug-menu research owes a lot to gibbed's
  DemonsSoulsDebug.
- Not affiliated with FromSoftware, Sony, Bluepoint or the Soulbrandt authors. Demon's Souls is a trademark of its owners.

## For developers

To run from source instead of the exe, you need 64-bit Python 3 with tkinter (the python.org installer has it) and
no other packages: double-click `Demons_Tools_Classic.pyw`.

**Publishing a version:** write what is new in `RELEASE_NOTES.md` on `main`, then on GitHub choose **Actions, Release,
Run workflow**, tick **release** and run it. The workflow in `.github/workflows/release.yml` picks the next version number
(or the one you type, such as `1.1.0`), puts it into the program, builds the exe on a Windows machine with the icon and
the game mod packed inside, and publishes the release with those notes and the exe as its only file. The in-app update button
downloads that exe.

**Test builds:** every push to `main` replaces the `latest-test` pre-release with a new test build, numbered like
`1.0.1 test 12`. To try a branch before merging it, run the same workflow on that branch without **release** ticked.
Pull requests only check that the exe builds.

**The plugin for the hidden views:** `plugin/demons_tools_classic.dll` is built from `plugin/demons_tools_classic.c`, `plugin/collision.h` and `plugin/attacks.h` and kept in the repository, because
players have to allow the file again each time it changes. After changing the source, build it again with MinGW-w64, in
the `plugin` folder:

```
x86_64-w64-mingw32-gcc -std=gnu11 -Wall -Wextra -O2 -shared -static-libgcc -s -Wl,--dynamicbase,--nxcompat,--no-insert-timestamp -o demons_tools_classic.dll demons_tools_classic.c
```

To build the exe yourself, double-click `build_exe.bat` on Windows. It installs PyInstaller and writes
`dist\Demons_Tools_Classic.exe`, with the icon and the game mod inside. The program saves its settings in the folder the
exe is in.

## License

MIT, see `LICENSE`. `plugin/des_plugin.h` is Soulbrandt's plugin interface, under its own MIT license
(`plugin/des_plugin.LICENSE`).
