#!/usr/bin/env python3
"""Demon's Tools Classic: cheat window for Demon's Souls (US, BLUS30443) running in Soulbrandt. Windows, 64-bit Python.

Double-click this file, then press "Start game" (it replaces start-soulbrandt-debug.bat).
The window attaches to the game by itself, whichever of the two is opened first. Offline only.
Cheats can be ticked at any time; they take effect once they can.
Hotkeys work whatever window is in front, and can be changed in the window.
"""
import json
import os
import queue
import threading
import re
import subprocess
import sys
import tempfile
import time
import struct
import math

CONSOLE_PATH = os.environ.get("PS3_DEBUG") or os.path.join(
    os.environ.get("PUBLIC", tempfile.gettempdir()), "soulbrandt-dbg.txt")

CHR_MAN = 0x01B3D6E0    # pointer to the character manager
LIST_ARRAY = 0x0C       # manager: array of the area's characters
LIST_COUNT = 0x14       # manager: how many
PLAYER = 0x1BC          # manager: your character
FLAGS_LOW = 0x314       # low half of the 64-bit flags at +0x310
HP = 0x3C4              # HP, max HP, MP, max MP, stamina, max stamina
NO_DAMAGE = 0x4
NO_DEAD = 0x10          # hits cannot take HP below 1
NO_STAGGER = 0x8000     # the game's "EventSuperArmor": hits hurt, but don't interrupt (run on its own code, 2026-12-27)
GAME_DATA = 0x01B4EF9C   # pointer to the game's data
NG_CYCLE = 0x34          # 0 = NG ... 5 = NG+5, the game's own maximum
NG_MAX = 5
LOW_HP_PERCENT = 29  # 29% of the current maximum, rounded down (30% was one point too high in game)
MP, STAMINA = 0x3CC, 0x3D4   # each is followed by its maximum
MOTION = 0x20            # pointer to the character's movement object
AI_AT, AI_BIT = 0xB0, 0x80      # in that object: set = the AI runs (script EnableLogic)
PROXY = 0x10                    # in the movement object: pointer to the physics body
POS, POS2, POS_SET = 0x10, 0xA0, (0x30, 0x31)   # what the game's LoadChrPos writes there
# Which way you face: a rotation about the vertical axis in the movement object (found 2026-12-04 by snapshots):
# forward = (word at +0x70, minus the word at +0x50) as (x, z) on the ground; y is up.
HEADING_SIN, HEADING_COS = 0x70, 0x50
# Where the camera looks, as the game turns the stick into a walking direction (found 2026-12-04 in the movement
# snapshots): a yaw angle in radians, at +0x904 of the object that the pointer at motion+4 points to (a copy at +0xB18).
# Same convention as the heading: the camera's forward is (-sin yaw, -cos yaw) as (x, z), its left is (cos yaw, -sin yaw).
CAMERA_PTR, CAMERA_YAW = 0x4, 0x904
VELOCITY = 0xC0     # body: the speed in m/s as three floats (x, y, z). Standing: y about -0.16; hovering with no clip: y -23..-26
GROUND_AT = 0xDC    # body: the top byte of this word is 1 on the ground and 0 in the air (01000185 -> 00000185 in the snapshots)
POS_COPIES = (0x10, 0x20, 0x90, 0xA0, 0xF0)   # the body keeps its position five times; the game's teleport writes two
FLAG_BASE = 0x01B3C7DC          # pointer to the event data
AREA = 0x3AD0                   # in it: the area you are in
FRAME_TIME = 0x018C8DB4         # float: seconds the game advances per frame (1/30)
# Game speed: the frame update reads the frame time through a pointer to a block of
# constants. We copy that block to unused memory, put a longer or shorter frame time
# in the copy and point the game at it. The original keeps the real frame time.
SPEED_SLOT = 0x019AD0BC         # the pointer
SPEED_BASE = 0x018D0D2C         # its normal value (0x8000 past the block)
SPEED_BLOCK = SPEED_BASE - 0x8000
SPEED_COPY = 0x01D2FE00         # unused memory
SPEED_WORDS = 70                # size of the block
SPEED_DT = (FRAME_TIME - SPEED_BLOCK) // 4      # which word is the frame time
SPEED_CHOICES = (0.01, 0.05, 0.1, 0.25, 0.5, 0.75, 1.0, 1.5, 2.0, 2.5, 3.0, 3.5, 4.0, 4.5, 5.0)
# Frozen: not quite zero, because game code that divides by the frame time would break. A thousandth: one second of
# the game takes about 17 minutes. (Much smaller, and rounding in the positions would look like real movement.)
SPEED_FROZEN = 0.001
# No roll: a Circle release picks a roll or the backstep from the stick, by comparing it
# with these two values. Changed like this, no comparison ever passes. The time Circle
# must be held to run (a third value, 0.4 s) is not touched.
ROLL_VALUES = (     # (address, the game's own value, the value that blocks)
    (0x01B3FCAC, 0.0, 1e30),    # stick push needed for a roll in a direction
    (0x019DA30C, 0.45, -1.0),   # stick push under which a release is a backstep
)
LONGEST_FRAME = 0.2             # seconds: never ask the game to jump further
SIGNATURE_AT = 0x016D6008   # the text "Player No Dead" in the US executable
SIGNATURE = "Player No Dead".encode("utf-16-be")

# the folder the program lives in: next to the .exe when it is a built program, else next to this file
APP_DIR = os.path.dirname(os.path.abspath(sys.executable if getattr(sys, "frozen", False) else __file__))

# the pictures packed inside the exe (when built); files next to the exe win, so you can use your own
BUNDLE_DIR = getattr(sys, "_MEIPASS", APP_DIR)
ICON_PATH = next((p for p in (os.path.join(APP_DIR, "Demons_Tools_Classic.ico"), os.path.join(BUNDLE_DIR, "Demons_Tools_Classic.ico"))
                  if os.path.isfile(p)), os.path.join(APP_DIR, "Demons_Tools_Classic.ico"))
KEYS_PATH = os.path.join(APP_DIR, "demons_tools_keys.json")
LOG_PATH = os.path.join(APP_DIR, "soulbrandt_cheats.log")
SETTINGS_PATH = os.path.join(APP_DIR, "soulbrandt_cheats_settings.json")
SPOTS_PATH = os.path.join(APP_DIR, "demons_tools_spots.json")
GAME_EXE = "Soulbrandt.exe"
TITLE_FONTS = ("Cormorant Garamond SemiBold", "Cormorant Garamond")      # the title's font, the same in the two other tools (header/OFL.txt)


def header_file(name):
    """A picture or font of the window's header, or None when it did not come along."""
    return next((p for p in (os.path.join(d, "header", name) for d in (APP_DIR, BUNDLE_DIR)) if os.path.isfile(p)), None)


LINKS = {   # what the top of the window says
    "closed": ("Game not running", "#e0584f"),
    "starting": ("Soulbrandt is open, waiting for the game to load", "#e0a040"),
    "attached": ("Attached to the game", "#6fcf6f"),
}



class CheatError(Exception):
    pass


def log(message):
    try:
        with open(LOG_PATH, "a") as f:
            f.write("%s %s\n" % (time.strftime("%H:%M:%S"), message))
    except OSError:
        pass


class Refused(CheatError):
    pass


class Console:
    def __init__(self, path, timeout=3.0):
        self.path, self.out, self.timeout = path, path + ".out", timeout

    def command(self, text):
        try:
            os.remove(self.out)
        except FileNotFoundError:
            pass
        except OSError:
            raise CheatError("the console's reply file is busy, try again")
        # Rename a finished file into place, so the game never reads half a command.
        tmp = self.path + ".tmp"
        with open(tmp, "w", newline="\n") as f:
            f.write(text + "\n")
        end = time.monotonic() + self.timeout
        while True:
            try:
                os.replace(tmp, self.path)
                break
            except PermissionError:
                if time.monotonic() > end:
                    raise CheatError("the console file is locked")
                time.sleep(0.01)
        while time.monotonic() < end:
            try:
                with open(self.out, "r", errors="replace") as f:
                    reply = f.read()
                # Only accept the answer to this command, not to someone else's.
                if "[dbg] > %s\n" % text in reply and "[dbg] done" in reply:
                    return reply
            except OSError:
                pass
            time.sleep(0.01)
        try:
            os.remove(self.path)   # never leave a write waiting for the next launch
        except OSError:
            pass
        try:
            with open(self.out, "r", errors="replace") as f:
                log("unmatched reply to '%s':\n%s" % (text, f.read()))
        except OSError:
            pass
        raise CheatError("no reply from the debug console: start the game with Start game")

    def require_offline(self):
        for knob in ("PS3_NET_ONLINE",):   # the console does not list PSNR_*
            if re.search(r"^\s*%s=." % knob, self.command("knobs " + knob), re.M):
                raise CheatError("the game is ONLINE. Turn online play off in "
                                 "Settings > Network and restart the game.")


class GameMemory:
    """The game's memory, read and written from outside (Windows)."""

    def __init__(self):
        self.handle = self.base = self.pid = None
        self.pids, self.last_failure = [], None

    def _api(self):
        import ctypes
        from ctypes import wintypes as w
        k = ctypes.WinDLL("kernel32", use_last_error=True)

        class Process(ctypes.Structure):
            _fields_ = [("size", w.DWORD), ("usage", w.DWORD), ("pid", w.DWORD),
                        ("heap", ctypes.c_size_t), ("module", w.DWORD), ("threads", w.DWORD),
                        ("parent", w.DWORD), ("priority", w.LONG), ("flags", w.DWORD),
                        ("name", w.WCHAR * 260)]

        class Region(ctypes.Structure):
            _fields_ = [("base", ctypes.c_void_p), ("allocation", ctypes.c_void_p),
                        ("allocation_protect", w.DWORD), ("partition", w.WORD),
                        ("size", ctypes.c_size_t), ("state", w.DWORD),
                        ("protect", w.DWORD), ("type", w.DWORD)]

        size_p = ctypes.POINTER(ctypes.c_size_t)
        for name, res, args in (
                ("CreateToolhelp32Snapshot", w.HANDLE, [w.DWORD, w.DWORD]),
                ("Process32FirstW", w.BOOL, [w.HANDLE, ctypes.POINTER(Process)]),
                ("Process32NextW", w.BOOL, [w.HANDLE, ctypes.POINTER(Process)]),
                ("OpenProcess", w.HANDLE, [w.DWORD, w.BOOL, w.DWORD]),
                ("CloseHandle", w.BOOL, [w.HANDLE]),
                ("GetProcessTimes", w.BOOL, [w.HANDLE] + [ctypes.POINTER(ctypes.c_ulonglong)] * 4),
                ("GetExitCodeProcess", w.BOOL, [w.HANDLE, ctypes.POINTER(w.DWORD)]),
                ("VirtualQueryEx", ctypes.c_size_t,
                 [w.HANDLE, ctypes.c_void_p, ctypes.POINTER(Region), ctypes.c_size_t]),
                ("ReadProcessMemory", w.BOOL,
                 [w.HANDLE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, size_p]),
                ("WriteProcessMemory", w.BOOL,
                 [w.HANDLE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, size_p])):
            f = getattr(k, name)
            f.restype, f.argtypes = res, args
        return ctypes, k, Process, Region

    def _read_host(self, handle, address, size):
        ctypes, k = self.ctypes, self.k
        buffer = ctypes.create_string_buffer(size)
        done = ctypes.c_size_t()
        if k.ReadProcessMemory(handle, address, buffer, size, ctypes.byref(done)) and done.value == size:
            return buffer.raw
        return None

    def _game_pids(self):
        ctypes, k, Process = self.ctypes, self.k, self.Process
        snapshot = k.CreateToolhelp32Snapshot(0x2, 0)
        entry = Process()
        entry.size = ctypes.sizeof(entry)
        pids = []
        more = k.Process32FirstW(snapshot, ctypes.byref(entry))
        while more:
            name = entry.name.lower()
            if name.startswith(("soulbrandt", "des_")) and entry.pid != os.getpid():
                pids.append(entry.pid)
            more = k.Process32NextW(snapshot, ctypes.byref(entry))
        k.CloseHandle(snapshot)
        return pids

    def attach(self):
        """Find the running game and where its memory starts."""
        self.ctypes, self.k, self.Process, Region = self._api()
        Process = self.Process
        ctypes, k = self.ctypes, self.k
        pids = self._newest_first(self._game_pids())
        self.pids = pids
        for pid in pids:
            # query information, read, write, operation
            handle = k.OpenProcess(0x0400 | 0x0010 | 0x0020 | 0x0008, False, pid)
            if not handle:
                log("cannot open process %d (error %d)" % (pid, ctypes.get_last_error()))
                continue
            code = ctypes.c_ulong()
            if k.GetExitCodeProcess(handle, ctypes.byref(code)) and code.value != 259:      # 259 = still active
                k.CloseHandle(handle)               # has exited (a crashed game that Windows still shows)
                continue
            address, region, seen = 0, Region(), set()
            while k.VirtualQueryEx(handle, address, ctypes.byref(region), ctypes.sizeof(region)):
                base = region.allocation
                if base and base not in seen:
                    seen.add(base)
                    if self._read_host(handle, base + SIGNATURE_AT, len(SIGNATURE)) == SIGNATURE:
                        self.handle, self.base, self.pid = handle, base, pid
                        log("attached to process %d, game memory at 0x%X" % (pid, base))
                        return
                address = (region.base or 0) + region.size
            k.CloseHandle(handle)
        if pids != self.last_failure:      # asked every few seconds: log changes only
            self.last_failure = pids
            log("not found; candidate processes: %s" % pids)
        raise CheatError("game not found (is the US version running?)")

    def _newest_first(self, pids):
        """The game processes, the most recently started first: a game that crashed can stay in memory for a while
        (Windows keeps it for the crash report) and must not be picked over the one that was started after it."""
        ctypes, k = self.ctypes, self.k
        born = []
        for pid in pids:
            handle = k.OpenProcess(0x1000, False, pid)         # query limited information
            started = 0
            if handle:
                times = [ctypes.c_ulonglong() for _ in range(4)]
                if k.GetProcessTimes(handle, *[ctypes.byref(t) for t in times]):
                    started = times[0].value
                k.CloseHandle(handle)
            born.append((started, pid))
        born.sort(reverse=True)
        if len(born) > 1:
            log("several game processes: %s (newest first)" % [pid for _, pid in born])
        return [pid for _, pid in born]

    def connection(self):
        """"closed", "starting" (the program runs, the game is not in memory yet) or "attached"."""
        if self.handle is not None:
            if self._read_host(self.handle, self.base + SIGNATURE_AT, len(SIGNATURE)) == SIGNATURE:
                now = time.monotonic()
                if now < getattr(self, "next_scan", 0.0):
                    return "attached"
                self.next_scan = now + 10.0
                try:
                    newest = self._newest_first(self._game_pids())
                except Exception:
                    return "attached"
                if not newest or newest[0] == self.pid:
                    return "attached"
                log("a newer game process %d appeared (attached to %s): looking again" % (newest[0], self.pid))
            self.k.CloseHandle(self.handle)
            self.handle = None
        try:
            self.attach()
            return "attached"
        except CheatError:
            return "starting" if self.pids else "closed"

    def read(self, address, size):
        for _ in range(2):   # the second try is after the game was restarted
            if self.handle is None:
                self.attach()
            data = self._read_host(self.handle, self.base + address, size)
            if data is not None:
                return data
            if self._read_host(self.handle, self.base + SIGNATURE_AT, len(SIGNATURE)) == SIGNATURE:
                break        # still the game, just a bad address
            self.k.CloseHandle(self.handle)
            self.handle = None
        raise CheatError("memory not readable at 0x%08X" % address)

    def words(self, address, count):
        data = self.read(address, count * 4)
        return [int.from_bytes(data[i:i + 4], "big") for i in range(0, count * 4, 4)]

    def poke(self, address, value):
        self.read(address, 4)   # attaches, and checks the address
        done = self.ctypes.c_size_t()
        if not self.k.WriteProcessMemory(self.handle, self.base + address,
                                         value.to_bytes(4, "big"), 4, self.ctypes.byref(done)):
            raise CheatError("could not write at 0x%08X" % address)

    def write(self, address, data):
        """Write bytes with a single system call (poke() reads first, to check the address: twice the calls).
        For jobs that run hundreds of times a second on an address that was just read."""
        if self.handle is None:
            self.attach()
        done = self.ctypes.c_size_t()
        if not self.k.WriteProcessMemory(self.handle, self.base + address, bytes(data), len(data),
                                         self.ctypes.byref(done)):
            raise CheatError("could not write at 0x%08X" % address)

    def poke_byte(self, address, value):
        self.read(address, 1)
        done = self.ctypes.c_size_t()
        if not self.k.WriteProcessMemory(self.handle, self.base + address,
                                         bytes([value]), 1, self.ctypes.byref(done)):
            raise CheatError("could not write at 0x%08X" % address)


def pointer_ok(a):
    return (0x00010000 <= a < 0x50000000 or 0xD0000000 <= a < 0xE0000000) and a % 4 == 0


def own_character(mem):
    """Your character, without going through everyone else in the area (one read for each of them)."""
    return manager_and_player(mem)[1]


def manager_and_player(mem):
    manager = mem.words(CHR_MAN, 1)[0]
    if not pointer_ok(manager):
        raise CheatError("no character found: load your save first")
    player = mem.words(manager + PLAYER, 1)[0]
    if not pointer_ok(player):
        raise CheatError("no character found: load your save first")
    return manager, player


WALK_AGE = 0.02     # seconds: the jobs of one pass share one look at the list of characters


def characters(mem):
    """Return (your character, every character in the area)."""
    manager, player = manager_and_player(mem)
    now = time.monotonic()
    at, whose, before = getattr(mem, "walk", (0.0, None, None))
    if whose == (manager, player) and now - at < WALK_AGE:
        return player, list(before)
    array = mem.words(manager + LIST_ARRAY, 1)[0]
    count = mem.words(manager + LIST_COUNT, 1)[0]
    found, seen = [player], {player}
    if pointer_ok(array) and 0 < count <= 4096:
        for c in mem.words(array, count):
            if not pointer_ok(c) or c in seen:
                continue
            seen.add(c)
            try:
                hp, max_hp = mem.words(c + HP, 2)
            except CheatError:
                continue
            if 0 < max_hp < 10000000 and hp <= max_hp:   # looks like a character
                found.append(c)
    mem.walk = (now, (manager, player), tuple(found))
    return player, found


class Cheats:
    def __init__(self, mem, require_offline):
        self.mem, self.require_offline = mem, require_offline
        self.you = {NO_DAMAGE: False, NO_DEAD: False, NO_STAGGER: False}
        self.all = {NO_DAMAGE: False, NO_DEAD: False}
        self.mine = set()   # (character, bit) pairs that we set

    def update(self):
        """Make the flags match what is switched on. Returns how many characters there are."""
        player, found = characters(self.mem)
        # Forget characters that are gone: their memory may now hold something else.
        self.mine = {(c, bit) for c, bit in self.mine if c in found}
        for c in found:
            flags = new = self.mem.words(c + FLAGS_LOW, 1)[0]
            for bit in self.you:
                if self.all.get(bit) or (c == player and self.you[bit]):
                    if not new & bit:
                        new |= bit
                        self.mine.add((c, bit))
                elif (c, bit) in self.mine:
                    new &= ~bit
                    self.mine.discard((c, bit))
            if new != flags:
                self.mem.poke(c + FLAGS_LOW, new)
        return len(found)

    def active(self):
        return any(self.you.values()) or any(self.all.values())

    def toggle(self, table, bit, name):
        """Only notes what is wanted: update() does it, once there is a character."""
        table[bit] = not table[bit]
        return "%s %s" % (name, "ON" if table[bit] else "OFF")

    def off(self):
        for table in (self.you, self.all):
            for bit in table:
                table[bit] = False
        self.update()

    def status(self):
        player, found = characters(self.mem)
        hp, max_hp, mp, max_mp, _, max_stamina = self.mem.words(player + HP, 6)
        on = [n for n, v in (("no death", self.you[NO_DEAD]), ("no damage", self.you[NO_DAMAGE]),
                             ("infinite poise", self.you[NO_STAGGER]),
                             ("all no death", self.all[NO_DEAD]), ("all no damage", self.all[NO_DAMAGE])) if v]
        return "HP %d/%d  MP %d/%d  max stamina %d | %d characters | on: %s" % (
            hp, max_hp, mp, max_mp, max_stamina, len(found), ", ".join(on) or "nothing")


def set_hp(mem, require_offline, percent):
    """Set your HP once, to a share of your current maximum."""
    require_offline()
    player = own_character(mem)
    hp, max_hp = mem.words(player + HP, 2)
    if not (0 < hp <= max_hp):
        raise CheatError("your character is dead or still loading")
    new = max(1, max_hp * percent // 100)
    mem.poke(player + HP, new)
    return "HP set to %d/%d" % (new, max_hp)


def crr_hp(max_hp):
    """The highest HP strictly below 30% of the maximum (the ring needs below 30%; exactly 30% did not work)."""
    return max(1, (max_hp * 30 - 1) // 100)


def set_hp_crr(mem, require_offline):
    """Set your HP once to the highest value that still counts as below 30%."""
    require_offline()
    player = own_character(mem)
    hp, max_hp = mem.words(player + HP, 2)
    if not (0 < hp <= max_hp):
        raise CheatError("your character is dead or still loading")
    new = crr_hp(max_hp)
    mem.poke(player + HP, new)
    return "HP set to %d/%d (just below 30%%)" % (new, max_hp)


def set_hp_value(mem, require_offline, value):
    """Set your HP once, to a number (kept between 1 and your current maximum)."""
    require_offline()
    player = own_character(mem)
    hp, max_hp = mem.words(player + HP, 2)
    if not (0 < hp <= max_hp):
        raise CheatError("your character is dead or still loading")
    new = max(1, min(int(value), max_hp))
    mem.poke(player + HP, new)
    return "HP set to %d/%d" % (new, max_hp) + (" (the maximum)" if int(value) > max_hp else "")


class Extras:
    """Experimental cheats: refills, and switches on the other characters."""

    def __init__(self, mem, require_offline):
        self.mem, self.require_offline = mem, require_offline
        self.refill = {STAMINA: False, MP: False}
        self.others = {"ai": False, "kill": False}
        self.seen = {}            # character -> (max HP, HP) for one-hit kill
        self.seen_area = None
        self.changed = set()      # (character, switch) pairs that we changed

    def toggle(self, table, key, name):
        table[key] = not table[key]
        return "%s %s" % (name, "ON" if table[key] else "OFF")

    def update_refill(self):
        if not any(self.refill.values()):
            return
        player = own_character(self.mem)
        if self.mem.words(player + HP, 1)[0] == 0:
            return
        for field, on in self.refill.items():
            if on:
                value, maximum = self.mem.words(player + field, 2)
                if value != maximum and 0 < maximum < 100000:
                    self.mem.poke(player + field, maximum)

    def update_others(self):
        if not self.others["ai"] and not self.changed:
            return
        player, found = characters(self.mem)
        self.changed = {c for c in self.changed if c in found}
        for c in found:
            if c == player:
                continue
            try:
                motion = self.mem.words(c + MOTION, 1)[0]
                if not pointer_ok(motion):
                    continue
                ai = self.mem.words(motion + AI_AT, 1)[0] >> 24
                if self.others["ai"]:
                    if ai & AI_BIT:
                        self.mem.poke_byte(motion + AI_AT, ai & ~AI_BIT)
                        self.changed.add(c)
                elif c in self.changed:
                    self.mem.poke_byte(motion + AI_AT, ai | AI_BIT)
                    self.changed.discard(c)
            except CheatError:
                continue

    def update_kill(self):
        """Set to 0 the HP of anyone else who has lost HP since the last look."""
        if not self.others["kill"]:
            self.seen = {}
            return
        try:
            player, found = characters(self.mem)
            area = current_area(self.mem)
        except CheatError:
            self.seen = {}        # loading: forget, the memory gets reused
            raise
        if area != self.seen_area:
            self.seen, self.seen_area = {}, area
        seen = {}
        for c in found:
            if c == player:
                continue
            try:
                hp, max_hp = self.mem.words(c + HP, 2)
                before = self.seen.get(c)
                if before and before[0] == max_hp and 0 < hp < before[1] <= max_hp:
                    self.mem.poke(c + HP, 0)
                    hp = 0
                seen[c] = (max_hp, hp)
            except CheatError:
                continue
        self.seen = seen

    def off(self):
        for table in (self.refill, self.others):
            for key in table:
                table[key] = False
        self.seen = {}
        self.update_others()

    def status(self):
        names = [n for n, on in (("stamina", self.refill[STAMINA]), ("MP", self.refill[MP]),
                                 ("others' AI off", self.others["ai"]),
                                 ("one-shot kill", self.others["kill"])) if on]
        return ", ".join(names) or "none"


def current_area(mem):
    base = mem.words(FLAG_BASE, 1)[0]
    if not pointer_ok(base):
        raise CheatError("game not ready")
    area = mem.words(base + AREA, 1)[0]
    if area == 0xFFFFFFFF:
        raise CheatError("the area is still loading")
    return area


def body(mem, chr_):
    motion = mem.words(chr_ + MOTION, 1)[0]
    if not pointer_ok(motion):
        raise CheatError("no position yet")
    proxy = mem.words(motion + PROXY, 1)[0]
    if not pointer_ok(proxy):
        raise CheatError("no position yet")
    return proxy


class Position:
    """Remember where you are and your HP, MP and stamina, and put them back."""

    def __init__(self, mem, require_offline):
        self.mem, self.require_offline = mem, require_offline
        self.saved = self.from_settings(load_settings().get("position"))

    @staticmethod
    def from_settings(value):
        """The position kept from the last run: (area, three words, HP, MP, stamina), or None."""
        try:
            area, pos, hp, mp, stamina = value
            words = [area, *pos, hp, mp, stamina]
            if len(pos) == 3 and all(type(w) is int and 0 <= w <= 0xFFFFFFFF for w in words) and all(
                    math.isfinite(as_float(w)) and abs(as_float(w)) < 1e6 for w in pos) and hp > 0:
                return area, list(pos), hp, mp, stamina
        except (TypeError, ValueError):
            pass
        return None

    def _player(self):
        self.require_offline()
        player = own_character(self.mem)
        hp, max_hp = self.mem.words(player + HP, 2)
        if not (0 < hp <= max_hp):
            raise CheatError("your character is dead or still loading")
        return player

    def save(self):
        player = self._player()
        pos = self.mem.words(body(self.mem, player) + POS, 3)
        values = [struct.unpack(">f", w.to_bytes(4, "big"))[0] for w in pos]
        if not all(math.isfinite(v) and abs(v) < 1e6 for v in values):
            raise CheatError("unexpected position, nothing saved")
        hp, _, mp, _, stamina = self.mem.words(player + HP, 5)
        self.saved = (current_area(self.mem), pos, hp, mp, stamina)
        return "Saved: position %.1f %.1f %.1f, HP %d, MP %d" % (tuple(values) + (hp, mp))

    def load(self):
        if self.saved is None:
            raise CheatError("nothing saved yet")
        player = self._player()
        area, pos, hp, mp, stamina = self.saved
        if current_area(self.mem) != area:
            raise CheatError("that position is in another area")
        proxy = body(self.mem, player)
        for start in (POS, POS2):
            for i, word in enumerate(list(pos) + [0]):
                self.mem.poke(proxy + start + 4 * i, word)
        for at in POS_SET:
            self.mem.poke_byte(proxy + at, 1)
        _, max_hp, _, max_mp, _, max_stamina = self.mem.words(player + HP, 6)
        self.mem.poke(player + HP, min(hp, max_hp))
        self.mem.poke(player + MP, min(mp, max_mp))
        if stamina <= max_stamina:
            self.mem.poke(player + STAMINA, stamina)
        return "Back at the saved position, HP %d" % min(hp, max_hp)


def as_float(word):
    return struct.unpack(">f", word.to_bytes(4, "big"))[0]


def as_word(value):
    return int.from_bytes(struct.pack(">f", value), "big")


def snap_speed(factor):
    """The nearest speed on offer (the faster one when it is halfway)."""
    return min(SPEED_CHOICES, key=lambda choice: (abs(choice - factor), -choice))


def saved_speed(action="speed"):
    value = load_settings().get(action)
    if isinstance(value, (int, float)) and math.isfinite(value):
        return snap_speed(value)
    return 2.0


class Speed:
    """Make the game advance more or less each frame, whatever its frame rate."""

    def __init__(self, mem, chosen=2.0):
        self.mem = mem
        self.chosen = chosen    # the number in the box (remembered between runs)
        self.on = False         # its tick
        self.frozen = False     # the Freeze tick, which wins over the speed
        self.applied = False    # the game is looking at our copy

    @property
    def wanted(self):
        if self.frozen:
            return SPEED_FROZEN
        return self.chosen if self.on else 1.0

    def _message(self):
        if self.frozen:
            return "Game frozen: %s once you untick Freeze game" % (
                "%.2fx" % self.chosen if self.on else "normal speed")
        if self.on:
            return "Game speed %.2fx" % self.chosen
        return "Game speed set to %.2fx: tick Game speed to use it" % self.chosen

    def set(self, factor):
        self.chosen = snap_speed(factor)
        return self._message()

    def toggle(self):
        self.on = not self.on
        return self._message() if self.on or self.frozen else "Game speed OFF (normal)"

    def freeze(self):
        self.frozen = not self.frozen
        return self._message() if self.on or self.frozen else "Game running again"

    def _step(self, by):
        self.on = True
        at = SPEED_CHOICES.index(self.chosen) + by
        return self.set(SPEED_CHOICES[min(max(at, 0), len(SPEED_CHOICES) - 1)])

    def faster(self):
        return self._step(1)

    def slower(self):
        return self._step(-1)

    def _refuse(self, why):
        self.on = self.frozen = False
        raise Refused("Game speed switched off: " + why)

    def restore(self):
        if self.mem.words(SPEED_SLOT, 1)[0] == SPEED_BASE + SPEED_COPY - SPEED_BLOCK:
            self.mem.poke(SPEED_SLOT, SPEED_BASE)
        self.applied = False

    def tick(self):
        if self.wanted == 1:
            if self.applied:
                self.restore()
            return
        ours = SPEED_BASE + SPEED_COPY - SPEED_BLOCK
        real = as_float(self.mem.words(FRAME_TIME, 1)[0])
        if not 0 < real < 0.5:
            return              # the game is still starting
        slot = self.mem.words(SPEED_SLOT, 1)[0]
        if slot not in (SPEED_BASE, ours):
            self._refuse("the game is not laid out as expected")
        block = self.mem.words(SPEED_BLOCK, SPEED_WORDS)
        copy = self.mem.words(SPEED_COPY, SPEED_WORDS)
        block[SPEED_DT] = as_word(min(real * self.wanted, LONGEST_FRAME))
        wrong = [i for i in range(SPEED_WORDS) if copy[i] != block[i]]
        others = [i for i in wrong if i != SPEED_DT]
        if slot == ours and others:
            self.restore()
            self._refuse("something else used the spare memory")
        if slot == SPEED_BASE and any(copy[i] for i in others):
            self._refuse("the spare memory is not free")
        for i in wrong:
            self.mem.poke(SPEED_COPY + 4 * i, block[i])
        if slot == SPEED_BASE:
            self.mem.poke(SPEED_SLOT, ours)     # last: the copy is complete
        self.applied = True

    def off(self):
        self.on = self.frozen = False
        if self.applied:
            self.restore()


# Each character's own speed. The developers left it in for their debug menu ("Debug Play Speed"): the part of the
# movement object that plays the animations multiplies the frame time by it. Steps, attacks and rolls all move the
# character through their animations, so all of them follow; falling and turning don't.
ANIMATIONS, PLAY_SPEED = 0x8, 0x44      # in the movement object: that part; in it: the speed (1.0 normally)


class CharacterSpeed:
    """The speed of you alone, or of everyone else, on top of the game speed."""
    EVERY = 0.2         # seconds: someone new gets the speed this soon

    def __init__(self, mem, name, yours, chosen=2.0):
        self.mem, self.name, self.yours = mem, name, yours
        self.chosen = chosen    # the number in the box (remembered between runs)
        self.on = False
        self.applied = False    # someone may have a speed of ours

    def _message(self):
        return "%s %.2fx%s" % (self.name, self.chosen, "" if self.on else ": tick it to use it")

    def set(self, factor):
        self.chosen = snap_speed(factor)
        return self._message()

    def toggle(self):
        self.on = not self.on
        return self._message() if self.on else "%s OFF (normal)" % self.name

    def step(self, by):
        self.on = True
        at = SPEED_CHOICES.index(self.chosen) + by
        return self.set(SPEED_CHOICES[min(max(at, 0), len(SPEED_CHOICES) - 1)])

    def active(self):
        return self.on or self.applied

    def update(self):
        self.put(self.chosen if self.on else 1.0)
        self.applied = self.on and self.chosen != 1

    def put(self, speed):
        player, found = characters(self.mem)
        wanted = as_word(speed)
        ours = [as_word(choice) for choice in SPEED_CHOICES]
        for c in [player] if self.yours else [c for c in found if c != player]:
            try:
                motion = self.mem.words(c + MOTION, 1)[0]
                part = self.mem.words(motion + ANIMATIONS, 1)[0] if pointer_ok(motion) else 0
                if not pointer_ok(part):
                    continue
                now = self.mem.words(part + PLAY_SPEED, 1)[0]
                if now != wanted and now in ours:       # anything else isn't a speed
                    self.mem.poke(part + PLAY_SPEED, wanted)
            except CheatError:
                continue

    def restore(self):
        self.put(1.0)
        self.applied = False

    def off(self):
        self.on = False
        if self.applied:
            self.restore()


class NoRoll:
    """Tapping Circle neither rolls nor steps back. Holding it to run works as always."""

    def __init__(self, mem):
        self.mem = mem
        self.want = {"roll": False}
        self.applied = False

    def toggle(self, table, key, name):
        table[key] = not table[key]
        return "%s %s" % (name, "ON" if table[key] else "OFF")

    def restore(self):
        for address, normal, blocked in ROLL_VALUES:
            if self.mem.words(address, 1)[0] == as_word(blocked):
                self.mem.poke(address, as_word(normal))
        self.applied = False

    def update(self):
        if not self.want["roll"]:
            if self.applied:
                self.restore()
            return
        now = [self.mem.words(address, 1)[0] for address, _, _ in ROLL_VALUES]
        for word, (_, normal, blocked) in zip(now, ROLL_VALUES):
            if word not in (as_word(normal), as_word(blocked)):
                self.want["roll"] = False
                self.restore()
                raise Refused("No roll switched off: the game is not laid out as expected")
        for word, (address, _, blocked) in zip(now, ROLL_VALUES):
            if word != as_word(blocked):
                self.mem.poke(address, as_word(blocked))
        self.applied = True

    def off(self):
        self.want["roll"] = False
        if self.applied:
            self.restore()


def ng_address(mem):
    data = mem.words(GAME_DATA, 1)[0]
    if not pointer_ok(data):
        raise CheatError("game data not ready: wait for the title screen")
    value = mem.words(data + NG_CYCLE, 1)[0]
    if value > NG_MAX:
        raise CheatError("unexpected NG value %d, nothing written" % value)
    return data + NG_CYCLE, value


def in_level(mem):
    try:
        manager = mem.words(CHR_MAN, 1)[0]
        return pointer_ok(manager) and pointer_ok(mem.words(manager + PLAYER, 1)[0])
    except CheatError:
        return False


class MaxNewGame:
    """A switch that stays on: every new character is put in NG+5 (the game's own maximum). It is set once the
    app has recognised a new game (a loaded save is never touched) and held for a few seconds, in case the
    game resets it while the first areas load."""
    SETTLE = 10.0   # seconds of holding after the new character is recognised

    def __init__(self, mem, watch=None):
        self.mem, self.watch = mem, watch
        self.armed = False
        self.entry, self.until, self.told = None, None, None

    def toggle(self):
        self.armed = not self.armed
        self.entry = self.until = self.told = None
        return "NG+5 on new game %s" % ("ON (a loaded save is left alone)" if self.armed else "OFF")

    def tick(self, now):
        """Returns a message when a new character was put in NG+5."""
        if not self.armed or self.watch is None:
            return None
        if not in_level(self.mem) or self.watch.kind != "new game":
            return None
        if self.watch.entries != self.entry:
            self.entry, self.until = self.watch.entries, now + self.SETTLE
        if self.until is None or now > self.until:
            return None
        try:
            address, value = ng_address(self.mem)
            if value == NG_MAX:
                return None
            self.mem.poke(address, NG_MAX)
        except CheatError:
            return None
        log("NG+5 at start: the cycle was %d, now %d" % (value, NG_MAX))
        if self.told == self.entry:
            return None
        self.told = self.entry
        return "New character: NG+5"


class InfiniteItems:
    """Infinite consumables, arrows and bolts. The game has no data flag for it (the debug 'No Arrow Consume'
    byte is never read), so the stacks are put back: whenever a stack of consumables or ammunition is smaller
    than it was, its quantity is written back. A stack is kept at 2 or more, so that using the last one never
    removes it from the inventory. Picking more up raises the amount to keep. Everything the player drops or
    sells comes back too, so switch it off for that."""
    EVERY = 0.05

    def __init__(self, mem, require_offline):
        self.mem, self.require_offline = mem, require_offline
        self.want, self.keep, self.restored = False, {}, 0

    def toggle(self):
        self.want = not self.want
        self.keep = {}
        return "Infinite items and arrows %s" % ("ON" if self.want else "OFF")

    def off(self):
        self.want, self.keep = False, {}

    @staticmethod
    def eligible(kind, ident):
        if kind == KIND_GOODS:
            return 100 <= ident < 2000          # the consumables (key items are below, upgrade materials above)
        return kind == KIND_WEAPON and AMMO_FROM <= ident < AMMO_TO

    def slots(self):
        """(array address, [(slot, type, id, quantity)] of the eligible slots in use). Light: one read, struct parsing."""
        data = self.mem.words(GAME_DATA, 1)[0]
        person = self.mem.words(data + PERSON, 1)[0] if pointer_ok(data) else 0
        if not pointer_ok(person):
            raise CheatError("game not ready")
        count, size, array = self.mem.words(person + INV_AT + INV_LIST + 8, 3)
        if not pointer_ok(array) or not 0 < size <= 4096:
            raise CheatError("inventory not found (slots %d, address %08X)" % (size, array))
        raw = self.mem.read(array, size * SLOT_SIZE)
        found = []
        for n, (kind, ident, quantity, _, _) in enumerate(struct.iter_unpack(">5I%dx" % (SLOT_SIZE - 20), raw)):
            if raw[n * SLOT_SIZE + 20] and self.eligible(kind, ident):
                found.append((n, kind, ident, quantity))
        return array, found

    def update(self):
        if not self.want:
            return
        if not in_level(self.mem):
            self.keep = {}              # another character, or a loading screen: start again from what is there
            return
        self.require_offline()
        array, rows = self.slots()
        here = set()
        for n, kind, ident, quantity in rows:
            key = (kind, ident)
            here.add(key)
            wanted = self.keep.get(key)
            if wanted is None or quantity > wanted:
                wanted = max(quantity, 2)
                self.keep[key] = wanted
            if quantity < wanted:
                self.mem.poke(array + n * SLOT_SIZE + 8, wanted)
                self.restored += 1
                if self.restored <= 20:
                    log("infinite items: item %d went %d -> %d, put back" % (ident, quantity, wanted))
        for key in [k for k in self.keep if k not in here]:     # the stack is gone: put it back whole
            kind, ident = key
            try:
                add_weapon(self.mem, self.require_offline, ident, self.keep[key], kind)
                log("infinite items: %d was gone, added %d again" % (ident, self.keep[key]))
            except (CheatError, OSError) as e:
                log("infinite items: could not add %d again: %s" % (ident, e))
                del self.keep[key]


class Pad:
    """The first connected Xbox-style controller, read with XInput (Windows). Reading does not take anything
    away from the game. read() gives (left stick x, left stick y, right stick x, right stick y, left trigger,
    right trigger), the sticks from -1 to 1 (up and right are positive) with a dead zone and the triggers from 0 to 1,
    or None when there is no controller."""
    DEAD = 0.2

    def __init__(self):
        self.get, self.index = None, 0

    def _load(self):
        import ctypes

        class Gamepad(ctypes.Structure):
            _fields_ = [("buttons", ctypes.c_ushort), ("left", ctypes.c_ubyte), ("right", ctypes.c_ubyte),
                        ("lx", ctypes.c_short), ("ly", ctypes.c_short), ("rx", ctypes.c_short), ("ry", ctypes.c_short)]

        class State(ctypes.Structure):
            _fields_ = [("packet", ctypes.c_uint), ("pad", Gamepad)]

        for name in ("xinput1_4", "xinput1_3", "xinput9_1_0"):
            try:
                dll = getattr(ctypes.windll, name)
                dll.XInputGetState.argtypes = [ctypes.c_uint, ctypes.POINTER(State)]
                self.State = State
                return dll.XInputGetState
            except (AttributeError, OSError):
                continue
        return None

    def read(self):
        try:
            import ctypes
            if self.get is None:
                self.get = self._load() or False
            if not self.get:
                return None
            state = self.State()
            for index in [self.index] + [i for i in range(4) if i != self.index]:
                if self.get(index, ctypes.byref(state)) == 0:
                    self.index = index
                    break
            else:
                return None
        except (AttributeError, OSError, ValueError):
            return None
        pad = state.pad
        x, y = self._stick(pad.lx, pad.ly)
        rx, ry = self._stick(pad.rx, pad.ry)
        return x, y, rx, ry, pad.left / 255.0, pad.right / 255.0

    def _stick(self, x, y):
        x, y = x / 32768.0, y / 32768.0
        return (0.0, 0.0) if math.hypot(x, y) < self.DEAD else (x, y)


class Pacer:
    """Waits a few milliseconds accurately. time.sleep() on Windows can only wait in steps of about 15 ms (the log
    showed 64 passes a second), and the game's gravity pulls you down between two writes. First choice: a
    high-resolution waitable timer; if that is missing or does not keep time, a short busy wait."""
    def __init__(self):
        self.timer, self.tried, self.spin, self.count, self.total = None, False, False, 0, 0.0

    def _open(self):
        self.tried = True
        try:
            import ctypes
            k = ctypes.windll.kernel32
            k.CreateWaitableTimerExW.restype = ctypes.c_void_p
            k.SetWaitableTimer.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_longlong), ctypes.c_long,
                                           ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int]
            k.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
            handle = k.CreateWaitableTimerExW(None, None, 0x2, 0x1F0003)     # CREATE_WAITABLE_TIMER_HIGH_RESOLUTION
            if handle:
                self.timer, self.k, self.ctypes = handle, k, ctypes
        except (AttributeError, OSError):
            pass
        if not self.timer:
            self.spin = True
        log("pacer: %s" % ("high-resolution timer" if self.timer else "busy waiting (no high-resolution timer)"))

    def wait(self, seconds):
        start = time.perf_counter()
        if not self.tried:
            self._open()
        if self.timer and not self.spin:
            due = self.ctypes.c_longlong(-int(seconds * 1e7))
            self.k.SetWaitableTimer(self.timer, self.ctypes.byref(due), 0, None, None, 0)
            self.k.WaitForSingleObject(self.timer, 100)
            self.count += 1
            self.total += time.perf_counter() - start
            if self.count == 30 and self.total / self.count > 0.006:
                self.spin = True
                log("pacer: the timer waits %.1f ms, not %.1f: busy waiting instead" % (self.total / self.count * 1000, seconds * 1000))
            return
        end = start + seconds
        while time.perf_counter() < end:
            time.sleep(0)


PACER = Pacer()


def saved_noclip_speed():
    value = load_settings().get("noclip_speed")
    return float(value) if isinstance(value, (int, float)) and 2 <= value <= 60 else 10.0


# The map's collision, as the physics keeps it: the same layout as in plugin/collision.h, which draws it. It is read here
# as well, so that No clip can find the ground without the plugin.
PHYSICS = 0x01B3BFE8            # pointer: +0x10 -> +4: the physics world
WORLD_FIXED, WORLD_MOVING = 0x20, (0x28, 0x34)      # the bodies that never move; lists of the others (moving, at rest)
ISLAND_BODIES = 0x48
SOLID_LAYERS = 0x00303000       # what stops a walking character: the map and objects, no characters
BODY_SHAPE, BODY_LAYER, BODY_MATRIX, BODY_BYTES = 0x10, 0x2C, 0xE0, 0x120
(SHAPE_SPHERE, SHAPE_CYLINDER, SHAPE_TRIANGLE, SHAPE_BOX, SHAPE_CAPSULE, SHAPE_HULL, SHAPE_LIST, SHAPE_TREE, SHAPE_MOVED,
 SHAPE_TURNED, SHAPE_MESH, SHAPE_PLACED) = 2, 3, 4, 5, 6, 7, 10, 11, 12, 13, 15, 28


def dot3(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


class Ground:
    """Looks for the first ground straight below a point, in the map's collision. steps() is a generator that stops
    often, so that you can be held in place meanwhile; then found is (height, how level it is from 0 to 1) or None."""
    ABOVE = 0.5         # metres: ground this much above the point still counts (your feet may be a little inside it)
    REACH = 300.0       # metres below
    CHUNK = 1000        # corners or triangles between two stops

    def __init__(self, mem, x, y, z):
        self.mem, self.x, self.y, self.z = mem, x, y, z
        self.found = None

    def floats(self, at, count):
        return floats_at(self.mem, at, count)

    def steps(self):
        holder = self.follow(self.follow(PHYSICS) + 0x10)
        world = self.follow(holder + 4)
        islands = [self.follow(world + WORLD_FIXED)]
        for at in WORLD_MOVING:
            first, count = self.mem.words(world + at, 2)
            if pointer_ok(first) and 0 < count <= 4096:
                islands += self.mem.words(first, count)
        for n, island in enumerate(islands):
            try:
                first, count = self.mem.words(island + ISLAND_BODIES, 2)
                bodies = self.mem.words(first, count) if pointer_ok(first) and 0 < count <= 65536 else []
            except CheatError:
                if n == 0:
                    raise           # the map itself
                continue
            for b in bodies:
                yield
                try:
                    yield from self.body(b)
                except (CheatError, struct.error, IndexError, OverflowError):
                    continue        # gone meanwhile, or not what it looks like

    def follow(self, at):
        pointer = self.mem.words(at, 1)[0]
        if not pointer_ok(pointer):
            raise CheatError("the map is not loaded")
        return pointer

    def body(self, b):
        if not pointer_ok(b):
            return
        raw = self.mem.read(b, BODY_BYTES)
        layer = struct.unpack_from(">I", raw, BODY_LAYER)[0] & 0x3F
        if layer > 31 or not SOLID_LAYERS >> layer & 1:
            return
        m = struct.unpack_from(">16f", raw, BODY_MATRIX)
        place = (m[0:3], m[4:7], m[8:11], m[12:15])
        if all(math.isfinite(v) and abs(v) < 1e5 for column in place for v in column):
            yield from self.shape(struct.unpack_from(">I", raw, BODY_SHAPE)[0], place, 0)

    @staticmethod
    def turned(place, v):
        x, y, z, _ = place
        return tuple(x[i] * v[0] + y[i] * v[1] + z[i] * v[2] for i in range(3))

    def placed(self, place, v):
        return tuple(a + b for a, b in zip(self.turned(place, v), place[3]))

    def inside(self, place, inner):
        return tuple(self.turned(place, v) for v in inner[:3]) + (self.placed(place, inner[3]),)

    def hit(self, height, level):
        if self.y - self.REACH <= height <= self.y + self.ABOVE and (self.found is None or height > self.found[0]):
            self.found = (height, level)

    def box_near(self, place, centre, half):
        """Whether the line goes through a box around a mesh."""
        half = [abs(v) for v in half]
        if not sum(half):
            return True             # not filled in
        x, y, z, _ = place
        c = self.placed(place, centre)
        reach = [abs(x[i]) * half[0] + abs(y[i]) * half[1] + abs(z[i]) * half[2] + 0.1 for i in range(3)]
        return (abs(c[0] - self.x) <= reach[0] and abs(c[2] - self.z) <= reach[2] and
                c[1] - reach[1] <= self.y + self.ABOVE)

    def shape(self, at, place, deep):
        if deep > 4 or not pointer_ok(at):
            return
        kind = self.mem.words(at + 0x0C, 1)[0]
        if kind == SHAPE_TREE:
            yield from self.shape(self.mem.words(at + 0x34, 1)[0], place, deep + 1)
        elif kind == SHAPE_MESH:
            box = self.floats(at + 0x30, 8)
            if self.box_near(place, box[4:7], box[0:3]):
                yield from self.mesh(at, place)
        elif kind == SHAPE_MOVED:
            inner = ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0), self.floats(at + 0x20, 3))
            yield from self.shape(self.mem.words(at + 0x18, 1)[0], self.inside(place, inner), deep + 1)
        elif kind in (SHAPE_TURNED, SHAPE_PLACED):
            m = self.floats(at + (0x20 if kind == SHAPE_TURNED else 0x30), 16)
            inner = (m[0:3], m[4:7], m[8:11], m[12:15])
            yield from self.shape(self.mem.words(at + (0x18 if kind == SHAPE_TURNED else 0x14), 1)[0],
                                  self.inside(place, inner), deep + 1)
        elif kind == SHAPE_LIST:
            first, count = self.mem.words(at + 0x18, 2)
            if 0 < count <= 256:
                for child in self.mem.words(first, count * 4)[::4]:
                    yield
                    yield from self.shape(child, place, deep + 1)
        elif kind == SHAPE_BOX:
            h = self.floats(at + 0x20, 3)
            self.solid(place, [tuple(s if i == k else 0.0 for i in range(3)) + (-abs(h[k]),)
                               for k in range(3) for s in (1.0, -1.0)])
        elif kind == SHAPE_HULL:
            first, count = self.mem.words(at + 0x50, 2)
            if 4 <= count <= 256:
                v = self.floats(first, count * 4)
                self.solid(place, [v[i:i + 4] for i in range(0, len(v), 4)])
        elif kind == SHAPE_TRIANGLE:
            v = self.floats(at + 0x20, 12)
            self.triangle(*[(c[0] - self.x, c[1], c[2] - self.z)
                            for c in (self.placed(place, v[i:i + 3]) for i in (0, 4, 8))])
        elif kind in (SHAPE_SPHERE, SHAPE_CYLINDER, SHAPE_CAPSULE):
            r = self.floats(at + (0x14 if kind == SHAPE_CYLINDER else 0x10), 1)[0]
            a = b = place[3]
            if kind != SHAPE_SPHERE:
                v = self.floats(at + 0x20, 8)
                a, b = self.placed(place, v[0:3]), self.placed(place, v[4:7])
            if 0 < r < 1000:
                self.round(a, b, r, kind == SHAPE_CYLINDER)

    def solid(self, place, planes):
        """A solid between planes (x, y, z, w: inside is where x*px + y*py + z*pz + w is below 0): its top."""
        d = [v - at for v, at in zip((self.x, self.y, self.z), place[3])]
        start, up = [dot3(column, d) for column in place[:3]], [column[1] for column in place[:3]]
        top, bottom, level = math.inf, -math.inf, 1.0
        for plane in planes:
            slope, out = dot3(plane, up), dot3(plane, start) + plane[3]
            if abs(slope) < 1e-6:
                if out > 0:
                    return
            elif slope > 0:
                if -out / slope < top:
                    top, level = -out / slope, slope
            else:
                bottom = max(bottom, -out / slope)
        if bottom <= top < math.inf:
            self.hit(self.y + top, min(level, 1.0))

    def round(self, a, b, r, flat):
        """The top of a ball, or of balls in a row from a to b."""
        best = None
        for i in range(9):
            c = [p + (q - p) * i / 8 for p, q in zip(a, b)]
            aside = r * r - (c[0] - self.x) ** 2 - (c[2] - self.z) ** 2
            if aside >= 0:
                height = c[1] + math.sqrt(aside)
                best = height if best is None else max(best, height)
        if best is not None:
            length = math.dist(a, b)
            if flat and length:         # a cylinder has no round ends
                best = min(best, max(a[1], b[1]) + r * math.hypot(a[0] - b[0], a[2] - b[2]) / length)
            self.hit(best, 1.0)

    def triangle(self, a, b, c):
        """Corners as (x, height, z), x and z counted from the line."""
        d = (b[0] - a[0]) * (c[2] - a[2]) - (c[0] - a[0]) * (b[2] - a[2])
        if abs(d) < 1e-9:
            return                      # upright
        u, v = (b[0] * c[2] - c[0] * b[2]) / d, (c[0] * a[2] - a[0] * c[2]) / d
        if min(u, v, 1.0 - u - v) < -1e-4:
            return
        nx = (b[1] - a[1]) * (c[2] - a[2]) - (b[2] - a[2]) * (c[1] - a[1])
        nz = (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
        self.hit(u * a[1] + v * b[1] + (1.0 - u - v) * c[1], abs(d) / math.sqrt(d * d + nx * nx + nz * nz))

    def mesh(self, at, place):
        parts_at, count = self.mem.words(at + 0x50, 2)
        if not 0 < count <= 4096:
            return
        scale = self.floats(at + 0x20, 3)
        parts = self.mem.words(at + 0x70 if count == 1 else parts_at, count * 0x10)
        known = {}                      # parts may share their corners
        for n in range(count):
            part = parts[n * 0x10:(n + 1) * 0x10]
            triangles, corners, step, most, indices, row, look = part[4], part[5], part[6], part[7], part[12], part[13], part[14]
            wide = {1: 2, 2: 4}.get(look >> 24, 0)
            if (not wide or not 0 < triangles <= 0x100000 or not 0 < most <= 0x100000 or not 12 <= step <= 256 or step & 3 or
                    not wide <= row <= 256 or row % wide):
                continue
            yield
            try:
                if (corners, step, most) not in known:
                    known[corners, step, most] = yield from self.corners(corners, step, most, scale, place)
                points, sides = known[corners, step, most]
                raw = self.mem.read(indices, (triangles - 1) * row + wide * 3)
            except CheatError:
                continue
            size, each = len(raw) // wide, row // wide
            index = struct.unpack(">%d%s" % (size, "H" if wide == 2 else "I"), raw)
            for start in range(0, triangles, self.CHUNK):
                yield
                for i in range(start * each, min(start + self.CHUNK, triangles) * each, each):
                    a, b, c = index[i], index[i + 1], index[i + 2]
                    if a < most and b < most and c < most and not sides[a] & sides[b] & sides[c]:
                        self.triangle(points[a], points[b], points[c])

    def corners(self, at, step, most, scale, place):
        """A mesh's corners as triangle() wants them, and on which sides of the line each is."""
        raw = self.mem.read(at, (most - 1) * step + 12)
        (xx, xy, xz), (yx, yy, yz), (zx, zy, zz), (px, py, pz) = [[v * s for v in column] for column, s in
                                                                 zip(place, tuple(scale) + (1.0,))]
        px, pz = px - self.x, pz - self.z
        read = struct.Struct(">3f").unpack_from
        points, sides = [], bytearray(most)
        for i in range(most):
            if i % self.CHUNK == 0:
                yield
            x, y, z = read(raw, i * step)
            wx, wz = x * xx + y * yx + z * zx + px, x * xz + y * yz + z * zz + pz
            points.append((wx, x * xy + y * yy + z * zy + py, wz))
            sides[i] = (wx < 0) | (wx > 0) << 1 | (wz < 0) << 2 | (wz > 0) << 3
        return points, sides


class NoClip:
    """Free fly through everything, steered with the controller. The left stick moves you the way the camera looks
    (as the stick does when you walk: forward goes where the camera points, left goes to its left); the right trigger
    rises and the left one sinks, as in Hunter's Practice Tool and Tools of P. The game still reads the triggers too, so
    your character may attack on the way.
    Your position and your speed are written many times a second, so walls and floors do not stop you and gravity
    is off while it is on. Switching it off puts you on the ground straight below, as in the two other tools. Where none is
    found you sink slowly until the game says you stand on something. Either way no fall can hurt you: you take no damage
    until you have stood for a moment, and HP lost anyway comes back."""
    SPEED_RANGE = (2.0, 60.0)
    VERTICAL = 0.8      # of the speed: up and down are a little slower
    RESYNC = 3.0        # the game moved you somewhere else (a warp, a loading screen): start again from there
    PAUSE = 0.002       # seconds between two passes while it is on
    REPORT = 2.0        # seconds between two lines in the log (the first minute only)
    REPORTS = 30
    OFFLINE_EVERY = 5.0     # the offline check asks the debug console (about 100 ms): not on every pass
    RESOLVE = 0.1       # who and where you are is looked up this often; between two lookups the addresses are reused
    SEARCH_MAX = 3.0    # seconds: give up looking for the ground below (you hang in the air meanwhile)
    SEARCH_PASS = 0.003     # seconds of looking in one pass
    SAFE = NO_DAMAGE | NO_DEAD      # what protects you while landing...
    SAFE_AFTER = 0.5    # ...and this many seconds after: the game may count the fall a little later
    LAND_SPEED = 5.0    # m/s while landing
    LAND_MIN, LAND_STILL, LAND_MAX = 0.3, 0.15, 90.0     # seconds: earliest end, how long "ground" must hold, give up

    def __init__(self, mem, require_offline, pad=None, clock=time.monotonic, speed=10.0):
        self.mem, self.require_offline = mem, require_offline
        self.pad, self.clock = pad or Pad(), clock
        self.speed = min(max(float(speed), self.SPEED_RANGE[0]), self.SPEED_RANGE[1])
        self.want = False
        self.landing = None         # when landing began, else None
        self.timer = False
        self.safe = None            # (character, the protection we switched on for it)
        self.land = None
        self.forget()

    def forget(self):
        self.pos = self.last = self.checked = self.resolved = None
        self.player = self.proxy = self.motion = self.camera = None
        self.reported = 0
        self.reset_stats()

    @property
    def active(self):
        return self.want or self.landing is not None

    def reset_stats(self):
        self.passes, self.moved, self.next_report = 0, [[0.0, 0.0, 0.0] for _ in range(3)], None   # per axis: min, max, sum

    def fine_timer(self, on):
        """Windows sleeps in steps of 15 ms unless a program asks for 1 ms."""
        if on == self.timer:
            return
        try:
            import ctypes
            (ctypes.windll.winmm.timeBeginPeriod if on else ctypes.windll.winmm.timeEndPeriod)(1)
            self.timer = on
        except (AttributeError, OSError):
            pass

    def set_speed(self, value):
        self.speed = min(max(float(value), self.SPEED_RANGE[0]), self.SPEED_RANGE[1])
        return "No clip speed %g m/s" % self.speed

    def toggle(self):
        if self.want:                       # off: land first
            self.begin_landing()
            return "No clip OFF: back to the ground"
        self.unprotect()
        self.want, self.landing, self.land = True, None, None
        self.forget()
        self.fine_timer(True)
        return ("No clip ON (%g m/s): left stick moves where the camera looks, right trigger rises, left trigger sinks"
                % self.speed)

    def begin_landing(self):
        if self.player is None:             # not flying yet
            self.stop()
        else:
            self.want, self.landing, self.land = False, self.clock(), None

    def stop(self):
        """At once, where you are."""
        self.unprotect()
        self.want, self.landing, self.land = False, None, None
        self.forget()
        self.fine_timer(False)

    def off(self):
        """Everything off: if you are flying, you land first. (With the game closed, that ends by itself.)"""
        if self.want:
            self.begin_landing()

    def land_now(self, wait=time.sleep):
        """The app closes: land before it does."""
        end = self.clock() + self.SEARCH_MAX + 2.0
        try:
            while self.active and self.clock() < end:
                self.update()
                wait(self.PAUSE)
        except (CheatError, OSError):
            pass
        self.unprotect()

    def protect(self):
        """No damage and No death for you, where they are not on already."""
        flags = self.mem.words(self.player + FLAGS_LOW, 1)[0]
        ours = self.safe[1] if self.safe and self.safe[0] == self.player else 0
        missing = self.SAFE & ~flags
        if missing:
            self.mem.poke(self.player + FLAGS_LOW, flags | missing)
        self.safe = (self.player, ours | missing)

    def unprotect(self):
        """Takes back what protect() switched on. (If you ticked one of them meanwhile, it is set again at once.)"""
        if self.safe is None:
            return
        (player, ours), self.safe = self.safe, None
        try:
            if ours and own_character(self.mem) == player:
                flags = self.mem.words(player + FLAGS_LOW, 1)[0]
                self.mem.poke(player + FLAGS_LOW, flags & ~ours)
        except (CheatError, OSError):
            pass

    def camera_yaw(self, motion=None):
        try:
            if self.camera is None:
                pointer = self.mem.words(motion + CAMERA_PTR, 1)[0]
                if not pointer_ok(pointer):
                    return None
                self.camera = pointer
            yaw = as_float(self.mem.words(self.camera + CAMERA_YAW, 1)[0])
        except (CheatError, OSError):
            self.camera = None
            return None
        return yaw if math.isfinite(yaw) and abs(yaw) < 20.0 else None

    def direction(self, motion, lx, ly):
        """The way the stick points in the world, as (x, z), length up to 1; falls back to your facing."""
        yaw = self.camera_yaw(motion)
        if yaw is not None:
            s, c = math.sin(yaw), math.cos(yaw)
            x, z = -s * ly - c * lx, -c * ly + s * lx          # forward * ly + right * lx
            size = math.hypot(x, z)
            return (x / size, z / size) if size > 1.0 else (x, z)
        fx = as_float(self.mem.words(motion + HEADING_SIN, 1)[0])
        fz = -as_float(self.mem.words(motion + HEADING_COS, 1)[0])
        length = math.hypot(fx, fz)
        strength = min(1.0, math.hypot(lx, ly)) if 0.5 < length < 1.5 else 0.0
        return (fx / length * strength, fz / length * strength) if strength else (0.0, 0.0)

    def note(self, here, now):
        """What the game did to the position since we wrote it (for the log)."""
        self.passes += 1
        for stat, got, put in zip(self.moved, here, self.pos):
            d = got - put
            stat[0], stat[1], stat[2] = min(stat[0], d), max(stat[1], d), stat[2] + d
        if self.next_report is None:
            self.next_report = now + self.REPORT
        if now >= self.next_report and self.reported < self.REPORTS:
            self.reported += 1
            self.next_report = now + self.REPORT
            n = max(self.passes, 1)
            log("no clip: %d passes, game changed x %+.3f..%+.3f, y %+.3f..%+.3f (mean %+.3f), z %+.3f..%+.3f" % (
                self.passes, self.moved[0][0], self.moved[0][1], self.moved[1][0], self.moved[1][1],
                self.moved[1][2] / n, self.moved[2][0], self.moved[2][1]))
            self.reset_stats()

    def look_up(self, now):
        """Who and where you are. False when there is nothing to move (menu, loading, dead)."""
        if not in_level(self.mem):
            self.forget()
            return False
        if self.checked is None or now - self.checked >= self.OFFLINE_EVERY:
            self.require_offline()
            self.checked = now
        player = own_character(self.mem)
        hp, max_hp = self.mem.words(player + HP, 2)
        if not 0 < hp <= max_hp:
            self.pos = self.last = None
            self.resolved = None
            return False
        self.player = player
        self.proxy = body(self.mem, player)
        self.motion = self.mem.words(player + MOTION, 1)[0]
        self.camera = None
        self.resolved = now
        self.hp = hp
        return True

    def update(self):
        if not self.active:
            return
        now = self.clock()
        if self.landing is not None and now - self.landing > self.LAND_MAX + 10.0:
            self.stop()                     # left from before the game closed
            return
        if self.resolved is None or now - self.resolved >= self.RESOLVE:
            if not self.look_up(now):
                if self.landing is not None:
                    self.finish_landing(now, "you are not in the game")
                return
        proxy = self.proxy
        if self.landing is not None:
            self.land_step(now, proxy)
            return
        reading = self.pad.read()
        if reading is None:
            self.begin_landing()
            raise Refused("No clip switched off: no Xbox-style controller found")
        lx, ly, _, _, down, up = reading
        here = floats_at(self.mem, proxy + POS, 3)
        if not all(math.isfinite(v) and abs(v) < 1e6 for v in here):
            self.pos = None
            self.resolved = None
            return
        dt = 0.0 if self.last is None else min(max(now - self.last, 0.0), 0.05)
        self.last = now
        if self.pos is None:
            self.pos = list(here)
            yaw = self.camera_yaw(self.motion)
            if self.reported == 0:
                log("no clip: starting at %.2f %.2f %.2f, camera yaw %s, speed %g" % (
                    here + ("%.3f" % yaw if yaw is not None else "not readable", self.speed)))
        elif math.dist(here, self.pos) > self.RESYNC:
            self.pos = None                 # the game moved you (or the addresses are stale): look everything up again
            self.resolved = None
            return
        else:
            self.note(here, now)
        dx, dz = self.direction(self.motion, lx, ly)
        self.pos[0] += dx * self.speed * dt
        self.pos[2] += dz * self.speed * dt
        self.pos[1] += (up - down) * self.speed * self.VERTICAL * dt
        self.put(proxy, self.pos)

    def put(self, proxy, pos):
        """Hold you at a place."""
        packed = struct.pack(">3f", *pos)
        for start in POS_COPIES:
            self.mem.write(proxy + start, packed)
        self.mem.write(proxy + VELOCITY, bytes(12))             # no speed either: the game keeps adding gravity to it
        self.mem.write(proxy + POS_SET[0], bytes([1, 1]))

    def land_step(self, now, proxy):
        """Look for the ground below while you hang in the air, put you there, and wait until the game says you stand."""
        here = floats_at(self.mem, proxy + POS, 3)
        if self.land is None:
            # a dictionary: HP before, where you hang, the search, since when you are going down, stand, are down
            at = self.pos if self.pos and math.dist(here, self.pos) <= self.RESYNC else here
            search = Ground(self.mem, *at)
            self.land = {"hp": self.hp, "player": self.player, "at": list(at), "ground": search, "search": search.steps(),
                         "start": now, "down": None, "stand": None, "done": None}
        land = self.land
        if self.player != land["player"]:
            self.finish_landing(now, "you are someone else now")
            return
        self.protect()
        self.mend()
        if land["done"] is not None:
            if now - land["done"] >= self.SAFE_AFTER:
                self.finish_landing(now, "down")
            return
        if land["down"] is None:
            if math.dist(here, land["at"]) > self.RESYNC:
                land["done"] = now          # the game moved you (a warp)
                return
            if not self.look_for_ground(now):
                self.put(proxy, land["at"])
                return
            self.place_on_ground(proxy)
            now = land["down"] = self.clock()
        self.mem.write(proxy + VELOCITY, struct.pack(">3f", 0.0, -self.LAND_SPEED, 0.0))
        grounded = self.mem.words(proxy + GROUND_AT, 1)[0] >> 24 == 1
        if not grounded or now - land["down"] < self.LAND_MIN:
            land["stand"] = None
        elif land["stand"] is None:
            land["stand"] = now
        elif now - land["stand"] >= self.LAND_STILL:
            land["done"] = now
        if land["done"] is None and now - land["down"] > self.LAND_MAX:
            self.finish_landing(now, "gave up")

    def look_for_ground(self, now):
        """Go on looking for a few milliseconds. True when the search is over."""
        land = self.land
        if now - land["start"] > self.SEARCH_MAX:
            log("no clip: still looking for the ground after %.1f s, sinking instead" % self.SEARCH_MAX)
            land["ground"].found = None
            return True
        end = time.perf_counter() + self.SEARCH_PASS
        try:
            while time.perf_counter() < end:
                next(land["search"])
            return False
        except StopIteration:
            return True
        except (CheatError, OSError, struct.error) as e:
            log("no clip: looking for the ground: %s" % e)
            land["ground"].found = None
            return True

    def place_on_ground(self, proxy):
        """On the ground that was found. On a slope a little higher, as your body is round and not a point."""
        land = self.land
        x, y, z = land["at"]
        found = land["ground"].found
        if found is None:
            log("no clip: no ground found below %.2f %.2f %.2f, sinking" % (x, y, z))
            return
        height, level = found
        self.put(proxy, (x, height + 0.05 + min(0.4 * (1.0 / max(level, 0.1) - 1.0), 0.5), z))
        log("no clip: ground at y %.2f, %.2f below (looked for %.2f s)" % (height, y - height, self.clock() - land["start"]))

    def mend(self):
        """A fall that hurt you all the same: HP back to what it was."""
        hp, max_hp = self.mem.words(self.player + HP, 2)
        if 0 < hp < self.land["hp"] <= max_hp:
            log("no clip: HP %d -> %d while landing, put back" % (self.land["hp"], hp))
            self.mem.poke(self.player + HP, self.land["hp"])

    def finish_landing(self, now, why):
        if self.land is not None:
            log("no clip: landing %s after %.1f s" % (why, now - self.land["start"]))
        self.stop()


class StartWatch:
    """Tells a new game from a loaded save, a few seconds after the character appears in a level.
    Read only. A new character is in the tutorial, or has never levelled up and still carries only its
    starting kit; a save that has been played has level-ups and a bigger inventory. (The inventory's
    'last added' slot was tried first and is not reliable: a loaded save can have it set.)"""
    SETTLE = 3.0
    KIT_MAX = 20            # a starting kit is about 12 items

    def __init__(self, mem):
        self.mem = mem
        self.kind, self.since, self.detail = None, None, ""
        self.tutorial, self.entries = False, 0      # entries: how many characters were recognised so far

    def facts(self):
        area = current_area(self.mem)
        data = self.mem.words(GAME_DATA, 1)[0]
        person = self.mem.words(data + PERSON, 1)[0]
        count, slots, array, free, last = self.mem.words(person + INV_AT + INV_LIST + 8, 5)
        return {"area": area, "items": count, "last": last, "level_ups": self.mem.words(person + 0x88, 1)[0],
                "ng": self.mem.words(data + NG_CYCLE, 1)[0]}

    def tick(self, now):
        """Returns a message once per character."""
        if not in_level(self.mem):
            self.kind, self.since, self.detail = None, None, ""
            return None
        if self.kind is not None:
            return None
        if self.since is None:
            self.since = now
        if now - self.since < self.SETTLE:
            return None
        try:
            f = self.facts()
        except (CheatError, OSError):
            return None
        self.tutorial = f["area"] >> 24 == TUTORIAL_WORLD
        new = self.tutorial or (f["level_ups"] == 0 and f["items"] <= self.KIT_MAX)
        self.kind = "new game" if new else "loaded save"
        self.entries += 1
        self.detail = ("area %08X, last added %d, %d items, level-ups %d, NG cycle %d"
                       % (f["area"], f["last"] & 0xFFFFFFFF, f["items"], f["level_ups"], f["ng"]))
        log("character entered: %s (%s)" % (self.kind, self.detail))
        return "A new game was started" if new else "A saved game was loaded"


class NewGameItems:
    """Keeps the chosen weapon in the inventory of every new character (a switch that stays on). A loaded
    save gets nothing. Checked again each time an area loads, so a weapon the game dropped comes back."""
    SETTLE = 6.0        # seconds in the level before the first try (the starting kit has to be there)
    GIVE_UP = 90.0      # seconds of trying after that

    def __init__(self, mem, require_offline, kind=lambda: "new game", entries=lambda: 0):
        self.mem, self.require_offline, self.kind, self.entries = mem, require_offline, kind, entries
        self.armed, self.since, self.items, self.checked = False, None, [], None

    def toggle(self):
        self.armed = not self.armed
        self.checked = None
        return "Spawn weapon at start %s" % ("ON" if self.armed else "OFF")

    def has(self, ident, kind):
        return any(r[6] == 1 and r[1] == kind and r[2] == ident for r in inventory_slots(self.mem)[1])

    def tick(self, now):
        """Returns a message when something was added (or went wrong)."""
        if not self.armed:
            return None
        if not in_level(self.mem):
            self.since = None
            return None
        if self.since is None:
            self.since = now
        if now - self.since < self.SETTLE:
            return None
        kind = self.kind()
        if kind is None or self.checked == self.entries():
            return None
        if kind != "new game":
            self.checked = self.entries()
            log("spawn weapon at start: this is a loaded save, nothing added")
            return None
        try:
            ready_character(self.mem, self.require_offline)
            added = []
            for ident, amount, item_kind, label in self.items:
                if not self.has(ident, item_kind):
                    add_weapon(self.mem, self.require_offline, ident, amount, item_kind)
                    added.append(label)
        except (CheatError, OSError) as e:
            if now - self.since > self.SETTLE + self.GIVE_UP:
                self.checked = self.entries()
                log("spawn weapon at start: gave up: %s" % e)
                return "Error: could not add the start weapon (%s)" % e
            return None
        self.checked = self.entries()
        if not added:
            return None
        log("spawn weapon at start: added %s" % ", ".join(added))
        return "New character: added %s" % ", ".join(added)


class NewGameTendency:
    """Sets every world to Pure Black or Pure White for a new character (a switch that stays on). Done once
    per new run: again only after a tutorial or a loaded save."""
    SETTLE = 6.0
    GIVE_UP = 90.0

    def __init__(self, mem, apply_all, watch):
        self.mem, self.apply_all, self.watch = mem, apply_all, watch
        self.level, self.since, self.applied, self.seen, self.was_tutorial = "", None, False, 0, False

    def toggle(self, level):
        self.level = "" if self.level == level else level
        self.applied = False
        return "%s at start %s" % (level, "ON" if self.level else "OFF")

    def tick(self, now):
        if not in_level(self.mem):
            self.since = None
            return None
        if self.watch.entries != self.seen and self.watch.kind is not None:
            self.seen = self.watch.entries
            if self.watch.kind == "loaded save" or (self.watch.tutorial and not self.was_tutorial):
                self.applied = False            # a tutorial has several areas: only its first one starts a run
            self.was_tutorial = self.watch.tutorial and self.watch.kind != "loaded save"
        if not self.level or self.applied or self.watch.kind != "new game":
            return None
        if self.since is None:
            self.since = now
        if now - self.since < self.SETTLE:
            return None
        try:
            message = self.apply_all(self.level)
        except (CheatError, OSError) as e:
            if now - self.since > self.SETTLE + self.GIVE_UP:
                self.applied = True
                log("change at start: gave up: %s" % e)
                return "Error: could not change the worlds at start (%s)" % e
            return None
        self.applied = True
        log("change at start: %s" % message)
        return "New character: %s" % message


GAME_MAN = 0x019AD4FC           # pointer chain to the game manager
NEXT_AREA = 0x08                # in it: the area being loaded, -1 when none
NO_SAVING = 0xA95               # byte: the game is not saving
SAVE_FLAGS = (0xA97, 0xA98)     # bytes: save the character / the save list
MENU = 0x01B4B114               # pointer to the menu system
MENU_VAR = 0x14                 # in it: the menu's variables, 4 bytes each
EXIT_CHOICE, EXIT_TO_TITLE = 135, 3   # what confirming Quit Game writes
SAVE_NOTICE, MENU_BUSY = 138, 20


def game_manager(mem):
    first = mem.words(GAME_MAN, 1)[0]
    if pointer_ok(first):
        second = mem.words(first - 0x7FFC, 1)[0]
        if pointer_ok(second):
            manager = mem.words(second, 1)[0]
            if pointer_ok(manager):
                return manager
    raise CheatError("game not ready")


def return_to_title(mem, require_offline):
    """Quitout. Alive: save things as they are, then leave to the title, as confirming
    Quit Game does. Dying: leave without asking for a save; you come back at your last
    one (the game itself refills HP and MP on death). In the tutorial: never ask for a
    save."""
    require_offline()
    player = own_character(mem)
    area = current_area(mem)
    manager = game_manager(mem)
    if mem.words(manager + NEXT_AREA, 1)[0] != 0xFFFFFFFF:
        raise CheatError("the game is loading: try again in a moment")
    menu = mem.words(MENU, 1)[0]
    if not pointer_ok(menu):
        raise CheatError("game not ready")
    var = lambda n: menu + MENU_VAR + 4 * n
    if not mem.words(player + HP, 1)[0] or area >> 24 == TUTORIAL_WORLD:
        mem.poke(var(EXIT_CHOICE), EXIT_TO_TITLE)
        return "Quitting to the main menu"
    if mem.read(manager + NO_SAVING, 1)[0] or mem.words(var(MENU_BUSY), 1)[0]:
        raise CheatError("the game cannot save right now: nothing was changed")
    mem.poke(var(SAVE_NOTICE), 1)
    for flag in SAVE_FLAGS:
        mem.poke_byte(manager + flag, 1)
    mem.poke(var(EXIT_CHOICE), EXIT_TO_TITLE)
    return "Saving and quitting to the main menu"


# ---------------------------------------------------------------- stats

# (key, label, where in the saved character; each is stored twice, 4 bytes apart)
STATS = (("vit", "Vitality", 0x38), ("int", "Intelligence", 0x40), ("end", "Endurance", 0x48),
         ("str", "Strength", 0x50), ("dex", "Dexterity", 0x58), ("mag", "Magic", 0x60),
         ("fai", "Faith", 0x68), ("lck", "Luck", 0x70))
PERSON = 0x08                     # GAME_DATA object: pointer to the saved character
SOULS, SOULS_MAX = 0x78, 999999999
SPELL_SLOTS_AT, MIRACLE_SLOTS_AT = 0x244, 0x270     # in the saved character: found by comparing a level-up
CHR_PERSON = 0x49C              # the character's pointer to its saved data
PARAM_ROOT = 0x01B482AC         # pointer to the game's parameter tables
CURVES_AT = 1020                # in it: the growth curves (CalcCorrectGraph)
# (name, the stat, saved: current/max/base, live: current/max)
BARS = (("HP", "vit", 0x0C, 0x10, 0x14, HP, HP + 4),
        ("MP", "int", 0x18, 0x1C, 0x20, MP, MP + 4),
        ("stamina", "end", 0x28, 0x2C, 0x30, STAMINA, STAMINA + 4))


def curve_row(mem, wanted):
    """One growth curve: 5 stat values, 5 results and 5 exponents."""
    root = mem.words(PARAM_ROOT, 1)[0]
    resource = mem.words(root + CURVES_AT, 1)[0] if pointer_ok(root) else 0
    table = mem.words(resource + 32, 1)[0] if pointer_ok(resource) else 0
    if pointer_ok(table):
        for i in range(mem.words(table + 8, 1)[0] & 0xFFFF):
            number, offset = mem.words(table + 48 + 12 * i, 2)
            if number == wanted:
                return [[as_float(w) for w in mem.words(table + offset + at, 5)] for at in (0, 24, 48)]
    raise CheatError("growth curve %d not found" % wanted)


def curve(row, x):
    xs, ys, exponents = row
    x = min(max(x, xs[0]), xs[4])
    i = next(i for i in range(1, 5) if x <= xs[i])
    t = (x - xs[i - 1]) / (xs[i] - xs[i - 1]) if xs[i] > xs[i - 1] else 1.0
    e = exponents[i - 1]
    share = t ** e if e >= 0 else 1 - (1 - t) ** -e
    return ys[i - 1] + (ys[i] - ys[i - 1]) * share


def base_value(mem, stat, value):
    """HP, MP or stamina before rings and soul form, as the game works it out."""
    if stat == "vit":
        return int(curve(curve_row(mem, 100), value))
    if stat == "int":
        return int(curve(curve_row(mem, 101), value))
    return max(80, min(160, int(80 + 80 * (value / 40.0) ** 1.4 + 0.5)))


def signed(word):
    return word - 0x100000000 if word & 0x80000000 else word


class Stats:
    def __init__(self, mem, require_offline):
        self.mem, self.require_offline = mem, require_offline
        self.share = {}     # bar: (the maximum we wrote, its exact value before rounding)

    def _person(self):
        player = own_character(self.mem)
        data = self.mem.words(GAME_DATA, 1)[0]
        person = self.mem.words(data + PERSON, 1)[0] if pointer_ok(data) else 0
        if not pointer_ok(person) or self.mem.words(player + CHR_PERSON, 1)[0] != person:
            raise CheatError("your character's data was not found")
        return player, person

    def read(self):
        _, person = self._person()
        values = {key: self.mem.words(person + at + 4, 1)[0] for key, _, at in STATS}
        if not all(1 <= v <= 99 for v in values.values()):
            raise CheatError("unexpected stats, nothing shown")
        values["souls"] = signed(self.mem.words(person + SOULS, 1)[0])
        return values

    def apply(self, changes):
        """Write the changed stats and souls, and bring HP, MP and stamina along."""
        self.require_offline()
        player, person = self._person()
        before = self.read()
        if not self.mem.words(player + HP, 1)[0]:
            raise CheatError("your character is dead: wait until you are back")
        for key, value in changes.items():
            low, high = (0, SOULS_MAX) if key == "souls" else (1, 99)
            if key not in before or not low <= value <= high:
                raise CheatError("stats go from 1 to 99, souls from 0 to %d" % SOULS_MAX)
        changes = {k: v for k, v in changes.items() if v != before[k]}
        if not changes:
            return "Nothing to change"
        for key, _, at in STATS:
            if key in changes:
                for copy in (at, at + 4):
                    self.mem.poke(person + copy, changes[key])
        if "souls" in changes:
            self.mem.poke(person + SOULS, changes["souls"])
        left = []
        for name, stat, cur_at, max_at, base_at, live_cur, live_max in BARS:
            if stat not in changes:
                continue
            try:
                old_base = self.mem.words(person + base_at, 1)[0]
                if not old_base or base_value(self.mem, stat, before[stat]) != old_base:
                    raise CheatError("our formula does not match the game's %d" % old_base)
                new_base = base_value(self.mem, stat, changes[stat])
            except (CheatError, ArithmeticError, StopIteration) as e:
                log("stats: %s not recalculated: %s" % (name, e))
                left.append(name)
                continue
            old_max = self.mem.words(player + live_max, 1)[0]
            wrote, exact = self.share.get(name, (None, 0.0))
            if wrote != old_max:
                exact = float(old_max)
            exact = exact * new_base / old_base            # keeps rings, soul form
            new_max = max(1, int(exact + 0.5))
            self.share[name] = (new_max, exact)
            now = signed(self.mem.words(player + live_cur, 1)[0])
            new = min(new_max, max(1 if name == "HP" else 0, now + new_max - old_max))
            for at, value in ((base_at, new_base), (max_at, new_max), (cur_at, new)):
                self.mem.poke(person + at, value)
            self.mem.poke(player + live_max, new_max)
            self.mem.poke(player + live_cur, new)
        for stat, at, table, what in (("int", SPELL_SLOTS_AT, SPELL_SLOTS, "spell"),
                                      ("fai", MIRACLE_SLOTS_AT, MIRACLE_SLOTS, "miracle")):
            if stat in changes:
                old = self.mem.words(person + at, 1)[0]
                if old > 8:
                    log("stats: %s slots not recalculated: unexpected value %d" % (what, old))
                    left.append(what + " slots")
                    continue
                new = slots_for(changes[stat], table)
                self.mem.poke(person + at, new)
                log("stats: %s slots %d -> %d" % (what, old, new))
        done = "Changed: " + ", ".join(
            "%s %d" % (label, changes[key]) for key, label, _ in STATS if key in changes)
        if "souls" in changes:
            done += ("" if done.endswith(": ") else ", ") + "souls %d" % changes["souls"]
        if left:
            done += ". %s maximum not recalculated: level up once to refresh it" % " and ".join(left)
        return done


# ---------------------------------------------------------------- soul/body form, tutorial

CHR_TYPE = 0x68                 # character: 0 body form, 8 soul form
PGD_TYPE = 0x8C                 # saved character: the same
BODY_FORM, SOUL_FORM = 0, 8
RELOAD_NOW = 0x04               # game manager: byte, load the area in NEXT_AREA
ARRIVAL = 0x0C                  # game manager: where you arrive, -1 for the area's start
TUTORIAL = 0xA95                # game manager: byte the tutorial's end clears
TUTORIAL_WORLD, NEXUS = 8, 0x01000000


def ready_character(mem, require_offline):
    """(player, saved character, game manager) of a living character in a level that is not loading."""
    require_offline()
    player, person = Stats(mem, require_offline)._person()
    current_area(mem)
    manager = game_manager(mem)
    if mem.words(manager + NEXT_AREA, 1)[0] != 0xFFFFFFFF:
        raise CheatError("the game is loading: try again in a moment")
    if not mem.words(player + HP, 1)[0]:
        raise CheatError("your character is dead: wait until you are back")
    return player, person, manager


EFFECTS = 0x304                 # character: object holding its special effects, list head at +4


# What being a soul puts on the character, from the game's own tables (soul form rows): the half-HP
# effect (8), the world tendency one (231, 232, 236, 237) and the character tendency one (331, 332,
# 336, 337). Body form gets none of the tendency ones.
SOUL_EFFECTS = (8, 231, 232, 236, 237, 331, 332, 336, 337)
EFFECT_STATE, EFFECT_END, EFFECT_ID, EFFECT_PARAM, EFFECT_NEXT = 0x10, 0x16, 0x18, 0x1C, 0x20


def effects(mem, player, limit=64):
    """The character's special effects: [(address, its first ten words)]."""
    found = []
    holder = mem.words(player + EFFECTS, 1)[0]
    node = mem.words(holder + 4, 1)[0] if pointer_ok(holder) else 0
    while pointer_ok(node) and len(found) < limit:
        words = mem.words(node, 10)
        found.append((node, words))
        node = words[EFFECT_NEXT // 4]
    return found


def log_effects(mem, player, person):
    """Read only. Notes in the log what the character carries, for when Body form misbehaves."""
    try:
        log("body form report: type %d, HP %d/%d, saved max %d base %d" % (
            mem.words(player + CHR_TYPE, 1)[0], mem.words(player + HP, 1)[0], mem.words(player + HP + 4, 1)[0],
            mem.words(person + 0x10, 1)[0], mem.words(person + 0x14, 1)[0]))
        for node, words in effects(mem, player):
            param = words[EFFECT_PARAM // 4]
            values = mem.words(param, 12) if pointer_ok(param) else []
            log("  effect %08X: %s | param: %s" % (node, " ".join("%08X" % w for w in words),
                                                   " ".join("%08X" % w for w in values)))
        log("  end of effects")
    except (CheatError, OSError) as e:
        log("  report stopped: %s" % e)


def soul_effects(mem, player):
    """The soul form effects the game can be told to end (it only ends those in state 2 or 3)."""
    try:
        return [node for node, words in effects(mem, player)
                if words[EFFECT_ID // 4] in SOUL_EFFECTS and words[EFFECT_STATE // 4] in (2, 3)]
    except (CheatError, OSError) as e:
        log("effects not read: %s" % e)
        return []


def body_form(mem, require_offline):
    """Back to body form: the character type, and the soul effects ended by the game itself."""
    player, person, _ = ready_character(mem, require_offline)
    live = mem.words(player + CHR_TYPE, 1)[0]
    saved = mem.words(person + PGD_TYPE, 1)[0]
    if live not in (BODY_FORM, SOUL_FORM) or saved not in (BODY_FORM, SOUL_FORM):
        raise CheatError("unexpected character type (%d, %d): nothing changed" % (live, saved))
    ending = soul_effects(mem, player)
    if live == saved == BODY_FORM and not ending:
        return "You are already in body form"
    log_effects(mem, player, person)
    before = mem.words(player + HP + 4, 1)[0]
    mem.poke(person + PGD_TYPE, BODY_FORM)
    mem.poke(player + CHR_TYPE, BODY_FORM)
    # Each effect has an "end me" byte: on its next update the game takes it off and frees it
    # (0x0037D0B8), and then works out max HP again by itself.
    for node in ending:
        mem.poke_byte(node + EFFECT_END, 1)
    for _ in range(15 if ending else 0):
        time.sleep(0.1)
        after = mem.words(player + HP + 4, 1)[0]
        if after > before and not soul_effects(mem, player):
            log("body form: max HP %d -> %d" % (before, after))
            return "Body form: max HP is back to %d" % after
    log_effects(mem, player, person)
    return "Body form set: quit out and load your save to finish"


def skip_tutorial(mem, require_offline):
    """What the tutorial's own end does: full HP, soul form, tutorial over, go to the Nexus."""
    player, person, manager = ready_character(mem, require_offline)
    if current_area(mem) >> 24 != TUTORIAL_WORLD:
        raise CheatError("Skip tutorial only works inside the tutorial")
    mem.poke(player + HP, mem.words(player + HP + 4, 1)[0])
    mem.poke(person + 0x0C, mem.words(person + 0x10, 1)[0])
    mem.poke(person + PGD_TYPE, SOUL_FORM)
    mem.poke(player + CHR_TYPE, SOUL_FORM)
    mem.poke_byte(manager + TUTORIAL, 0)
    mem.poke(manager + ARRIVAL, 0xFFFFFFFF)
    mem.poke(manager + NEXT_AREA, NEXUS)
    mem.poke_byte(manager + RELOAD_NOW, 1)     # last: this starts the load
    return "Skipping the tutorial: loading the Nexus"


# ---------------------------------------------------------------- warps
# What the level scripts' WarpNextStage (0x00451430) writes: where to arrive, the map, then go.

# (area in the map name, first block, world, the boss archstones in order). The Shrine's maps start at
# block 1 (4-1 is m03_01).
STAGES = ((2, 0, "Boletarian Palace", ("Phalanx", "Tower Knight", "Penetrator", "False King")),
          (6, 0, "Stonefang Tunnel", ("Armor Spider", "Flamelurker", "Dragon God")),
          (4, 0, "Tower of Latria", ("Fool's Idol", "Maneater", "Old Monk")),
          (3, 1, "Shrine of Storms", ("Adjudicator", "Old Hero", "Storm King")),
          (5, 0, "Valley of Defilement", ("Leechmonger", "Dirty Colossus", "Maiden Astraea")))


# In front of each boss's fog gate: (map, position, facing), as saved in the game by the user (2026-12-01).
GATES = {
    "Phalanx": (0x02000000, (0x418CFCE4, 0x41F26660, 0xC22903C2), 0x404804D4),
    "Tower Knight": (0x02010000, (0x4180670C, 0x424014C0, 0x43D36000), 0xC048E661),
    "Penetrator": (0x02020000, (0xC2FB89AE, 0x42B3B5DF, 0x442F99A4), 0xC02ECA1F),
    "False King": (0x02030000, (0xC12F4E1F, 0x43098DBF, 0x4479C206), 0xC0467326),
    "Armor Spider": (0x06000000, (0x4330B536, 0xB5F80000, 0x432AA4AB), 0x3DCFBE00),
    "Flamelurker": (0x06010000, (0x430AA2EF, 0xC2A69972, 0xC23BA2D1), 0x3D348A40),
    "Dragon God": (0x06020000, (0x430B4704, 0xC2B4E167, 0xC33003CD), 0x3C163600),
    "Fool's Idol": (0x04000000, (0x433BBDD2, 0xC10F452E, 0xC2B55028), 0xBFC4A22C),
    "Maneater": (0x04010000, (0x43E53AAE, 0x431A31B1, 0xC31FD764), 0xBFBF52F8),
    "Old Monk": (0x04020000, (0x440EDA6E, 0x434D5547, 0xC320064E), 0xBFBEB2DC),
    "Adjudicator": (0x03010000, (0xC0B1577D, 0x42B3DE8B, 0xC3DED666), 0x3DA51D00),
    "Old Hero": (0x03020000, (0xC09BE9A7, 0x40AC2198, 0xC3C2BC28), 0xBCAA5A00),
    "Storm King": (0x03030000, (0xC0A2D864, 0x40D8ED98, 0xC3E3EC00), 0x3BE80800),
    "Leechmonger": (0x05000000, (0x3FA1ABD1, 0x416E7867, 0x4009AE1D), 0xBD8B9340),
    "Dirty Colossus": (0x05010000, (0x42C41DDC, 0xC1B19D22, 0xC3C6A73B), 0x3E3929B0),
    "Maiden Astraea": (0x05020000, (0x42FA6148, 0xC251FF29, 0xC3EE0BE0), 0xBFE06C4E),
    "Vanguard": (0x08010000, (0x3CCEFC2A, 0x41A0A4D0, 0xC2A1C18A), 0x3D845080),
}


def warp_list():
    """((name, map id, arrival point), ...). A world's start is point 999 - block; the archstone of the
    boss in a block is 998 - block. A fog gate has no point: you are placed there (see GATES)."""
    found = [("Nexus", NEXUS, -1)]
    for world, (area, first, place, bosses) in enumerate(STAGES, 1):
        found.append(("%d-1  %s" % (world, place), area << 24 | first << 16, 999 - first))
        for i, boss in enumerate(bosses):
            block = first + i
            found.append(("%d-%d  %s fog gate" % (world, i + 1, boss), GATES[boss][0], None))
            found.append(("%d-%d  %s Archstone" % (world, i + 2, boss), area << 24 | block << 16, 998 - block))
    found.append(("Tutorial  Vanguard fog gate", GATES["Vanguard"][0], None))
    return tuple(found)


WARPS = warp_list()
WARP = {name: (area, point) for name, area, point in WARPS}
OWN_SPOTS = "Your own spots"
WARP_GROUPS = (("Nexus and tutorial", ("Nexus", "Tutorial")),) + tuple(     # the list on the left, and how its places begin
    ("%d. %s" % (world, place), ("%d-" % world,)) for world, (_, _, place, _) in enumerate(STAGES, 1))
FOG_SPOTS = {name: {"area": GATES[boss][0], "pos": list(GATES[boss][1]), "yaw": GATES[boss][2]}
             for name, _, point in WARPS if point is None
             for boss in GATES if name.endswith("  %s fog gate" % boss)}


def saved_destination(spots=()):
    name = load_settings().get("warp")
    return name if name in [w[0] for w in WARPS] or name in [SPOT + n for n in spots] else WARPS[0][0]


def warp(mem, require_offline, name):
    """Load the chosen place, as touching an archstone does."""
    area, point = WARP[name]
    _, _, manager = ready_character(mem, require_offline)
    if current_area(mem) >> 24 == TUTORIAL_WORLD:
        raise CheatError("in the tutorial, use Skip tutorial first")
    mem.poke_byte(manager + AT_PLACE, 0)
    mem.poke(manager + ARRIVAL, point & 0xFFFFFFFF)
    mem.poke(manager + NEXT_AREA, area)
    mem.poke_byte(manager + RELOAD_NOW, 1)     # last: this starts the load
    return "Warping to %s" % name


# ---- your own spots (fog gates and so on): a map, where you stood and which way you faced

SPOT = "Spot: "
YAW = 0x04              # in the physics body: the facing
REMO_MAN = 0x01B3A28C   # cutscenes: any of these words set = one is playing
REMO_SLOTS = (0x28, 0x40, 0x58, 0x70)
# Game manager: "load me at a place", as the game's SetSummonedPos does (0x0043EDE0; it also brings a
# player back to a bloodstain). A switch, then the position (and facing beside it) in several copies.
AT_PLACE = 0x1C
PLACE_COPIES = (0x20, 0xA40, 0xAE0, 0xB20)
FACING_COPIES = (0x30, 0xA50, 0xAF0)
SPOT_SETTLE = 5.0       # seconds after arriving before the switch is put back
SPOT_NO_LOAD = 30.0     # ... or this long, if the loading itself was never noticed
def load_spots():
    try:
        with open(SPOTS_PATH, encoding="utf-8") as f:
            saved = json.load(f)
        return {str(name): {"area": int(v["area"]), "pos": [int(w) for w in v["pos"]], "yaw": int(v["yaw"])}
                for name, v in saved.items() if len(v["pos"]) == 3}
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return {}


def save_spots(spots):
    try:
        with open(SPOTS_PATH, "w", encoding="utf-8") as f:
            json.dump(spots, f, indent=1)
    except OSError as e:
        raise CheatError("could not save the spots: %s" % e)


def here(mem, require_offline):
    """Where you stand, as a spot."""
    player, _, _ = ready_character(mem, require_offline)
    proxy = body(mem, player)
    pos = mem.words(proxy + POS, 3)
    yaw = mem.words(proxy + YAW, 1)[0]
    if not all(math.isfinite(v) and abs(v) < 1e6 for v in map(as_float, pos)) or not math.isfinite(as_float(yaw)):
        raise CheatError("unexpected position, nothing saved")
    return {"area": current_area(mem), "pos": pos, "yaw": yaw}


def warp_to_spot(mem, require_offline, spot):
    """Load the spot's map with you already there, so the game loads what is around you."""
    player, _, manager = ready_character(mem, require_offline)
    area = spot["area"]
    if current_area(mem) >> 24 == TUTORIAL_WORLD and area >> 24 != TUTORIAL_WORLD:
        raise CheatError("in the tutorial, use Skip tutorial first")
    if area not in [w[1] for w in WARPS]:
        raise CheatError("that map is not in the warp list yet")
    if not all(math.isfinite(v) and abs(v) < 1e6 for v in map(as_float, spot["pos"] + [spot["yaw"]])):
        raise CheatError("that spot's numbers are damaged: save it again")
    for copy in PLACE_COPIES:
        for i, word in enumerate(spot["pos"]):
            mem.poke(manager + copy + 4 * i, word)
    for copy in FACING_COPIES:
        mem.poke(manager + copy + 4, spot["yaw"])
    mem.poke(manager + ARRIVAL, 0xFFFFFFFF)
    mem.poke_byte(manager + AT_PLACE, 1)
    mem.poke(manager + NEXT_AREA, area)
    mem.poke_byte(manager + RELOAD_NOW, 1)     # last: this starts the load
    return player


def playing_cutscene(mem):
    remo = mem.words(REMO_MAN, 1)[0]
    return pointer_ok(remo) and any(mem.words(remo + at, 1)[0] for at in REMO_SLOTS)


def arrived(mem, area):
    """In that map, nothing loading, no cutscene."""
    try:
        if not in_level(mem) or current_area(mem) != area:
            return False
        if mem.words(game_manager(mem) + NEXT_AREA, 1)[0] != 0xFFFFFFFF:
            return False
        return not playing_cutscene(mem)
    except (CheatError, OSError):
        return False


# ---------------------------------------------------------------- shops, storage and the blacksmith
# Every menu page of the game waits for its variable in the menu system to become 1, and puts it back to 0 when it
# closes. The people you talk to only set that variable (and what the page should show), so the app can do the same
# from anywhere. The values are what the game's own functions leave behind: 0x00870408 (buy), 0x00876908 (repair),
# 0x0087FCD0 (upgrade), 0x008BC790 / 0x008BC750 (spells / miracles), 0x00837410 / 0x00833330 (storage),
# 0x007DC7A0 (level up), 0x008B0A08 / 0x008B09D8 (memorize spells / miracles).

MENU_STOCK = 0xB94              # in the menu system: first and last line of the shop's stock (ShopLineupParam)
MENU_TITLE = 0xDF4              # ... three words for the page's title bar
MENU_TITLED = 0xE00             # ... byte: show that title bar
MENU_CLOSE = 0x88               # variable: "close the open page now"
SMITH_LEVEL = 0xB4              # saved character, 2 bytes: which upgrades the smith does (set at each talk)
# What the game itself looks at to know that some page is open (0x00720F80): any of these variables set.
# CHOICE_PAGE only counts when it is 1 or 2.
OPEN_PAGES = (2, 3, 5, 8, 11, 12, 13, 17, 18, 23, 24, 25, 26, 27, 31, 32, 33, 35, 36, 40, 45, 46, 47, 49, 51, 53, 56,
              125, 170)
CHOICE_PAGE = 9

# kind of page: (its variable, other variables to set, title words)
PAGES = {
    "buy": (11, (), (5006, 20001, 77)),
    "repair": (12, (), (5005, 20002, 77)),
    "upgrade": (13, (), (5005, 20003, 77)),
    "spell": (24, (58, 62), (5007, 20006, 77)),
    "miracle": (46, (), (5009, 20005, 77)),
    "take": (26, (), None),
    "store": (49, (), None),
    "level": (23, (), (5010, 14000, 77)),
    "memorize_spell": (25, (), None),
    "memorize_miracle": (45, (), None),
}
# (name, kind of page, stock lines or smith level). The stock is all that the person ever sells: the game adds the
# later parts as you progress.
SHOPS = (
    ("Dregling Merchant (Boletaria)", "buy", (1000, 1199)),
    ("Filthy Man (Stonefang)", "buy", (5000, 5099)),
    ("Once Royal Mistress (Latria)", "buy", (2000, 2099)),
    ("Graverobber Blige (Shrine of Storms)", "buy", (3000, 3049)),
    ("Filthy Woman (Valley of Defilement)", "buy", (4000, 4099)),
    ("Patches, the Hyena", "buy", (6000, 6299)),
    ("Blacksmith Boldwin", "buy", (9000, 9099)),
    ("Spells: Freke's Apprentice", "spell", (7000, 7049)),
    ("Spells: Sage Freke", "spell", (7050, 7099)),
    ("Spells: Yuria, the Witch", "spell", (7100, 7149)),
    ("Miracles: Disciple of God", "miracle", (8000, 8049)),
    ("Miracles: Saint Urbain", "miracle", (8050, 8099)),
)
SERVICES = {                    # action: (name, kind of page, smith level)
    "take_items": ("Storage: take items", "take", None),
    "store_items": ("Storage: put items in", "store", None),
    "repair_menu": ("Repair", "repair", None),
    "upgrade_boldwin": ("Upgrade weapons: Boldwin", "upgrade", 1),
    "upgrade_ed": ("Upgrade weapons: Ed", "upgrade", 2),       # 2: boss soul weapons too, 0: before he has the soul
    "level_up": ("Level up", "level", None),
    "memorize_spells": ("Memorize spells", "memorize_spell", None),
    "memorize_miracles": ("Memorize miracles", "memorize_miracle", None),
}


def saved_shop():
    name = load_settings().get("shop")
    return name if name in [s[0] for s in SHOPS] else SHOPS[0][0]


def open_page(mem, require_offline, name, kind, what):
    """Open one of the game's menu pages, as talking to the person who has it does."""
    _, person, _ = ready_character(mem, require_offline)
    if playing_cutscene(mem):
        raise CheatError("a cutscene is playing: try again after it")
    menu = mem.words(MENU, 1)[0]
    if not pointer_ok(menu):
        raise CheatError("game not ready")
    var = lambda n: menu + MENU_VAR + 4 * n
    values = mem.words(var(0), max(OPEN_PAGES) + 1)
    if any(values[n] for n in OPEN_PAGES) or values[CHOICE_PAGE] in (1, 2):
        raise CheatError("a menu or message is already open in the game: close it first")
    page, others, title = PAGES[kind]
    if kind == "upgrade":
        level = mem.words(person + SMITH_LEVEL, 1)[0]
        mem.poke(person + SMITH_LEVEL, what << 16 | level & 0xFFFF)
    elif what:
        mem.poke(menu + MENU_STOCK, what[0])
        mem.poke(menu + MENU_STOCK + 4, what[1])
    if title:
        for i, word in enumerate(title):
            mem.poke(menu + MENU_TITLE + 4 * i, word)
        mem.poke_byte(menu + MENU_TITLED, 1)
    mem.poke(var(MENU_CLOSE), 0)            # a request left over would close the page at once
    for n in others:
        mem.poke(var(n), 1)
    mem.poke(var(page), 1)                  # last: this opens it
    return "%s: open in the game" % name


# ---------------------------------------------------------------- event flags (read only)

# ---------------------------------------------------------------- level events
# Event flags recorded in game by the user (2026-12-01): pulling 1-1's lever to Phalanx set flags 0 and 1;
# killing the dregling above the Fool's Idol set 390 and 391 (583, also seen, turned on without the kill
# too, so it is left alone). They are flags of the world you are in: set elsewhere, they would mean
# something else.

# action: (area number of the world, byte in the flag block, bits, what it is, where to go)
LEVEL_EVENTS = {
    "phalanx_door": (2, 0, 0x03, "Phalanx door", "in the Boletarian Palace: warp to 1-1 first"),
    "idol_priest": (4, 390 >> 3, 0xC0, "Idol's dregling", "in the Tower of Latria: warp to 3-1 first"),
}


def set_level_event(mem, require_offline, name):
    """Set the event's flags, then load where you stand, so that the level starts with it done."""
    world, byte, bits, what, where = LEVEL_EVENTS[name]
    require_offline()
    if current_area(mem) >> 24 != world:
        raise CheatError("only " + where)
    spot = here(mem, require_offline)     # also: alive and not already loading
    base = mem.words(FLAG_BASE, 1)[0]
    if not pointer_ok(base):
        raise CheatError("game not ready")
    flags = mem.read(base + byte, 1)[0]
    if flags & bits == bits:
        raise CheatError("%s: its flags are already set" % what)
    mem.poke_byte(base + byte, flags | bits)
    log("%s: flag byte %d %02X -> %02X" % (what, byte, flags, flags | bits))
    return spot, warp_to_spot(mem, require_offline, spot)


def report_level_event(mem, name):
    """After the reload: are the flags still there?"""
    _, byte, bits, what, _ = LEVEL_EVENTS[name]
    try:
        flags = mem.read(mem.words(FLAG_BASE, 1)[0] + byte, 1)[0]
        log("%s: after the reload, flag byte %d is %02X (%s)"
            % (what, byte, flags, "kept" if flags & bits == bits else "NOT kept"))
    except (CheatError, OSError) as e:
        log("%s: could not look after the reload: %s" % (what, e))


# ---------------------------------------------------------------- inventory (read only for now)
# Found by reading BOOT.elf (static, not yet seen in game): GAME_DATA -> +8 (the saved character) -> +296 is
# the inventory object. At +204 of it sits the item list: +8 number of items, +12 slots, +16 address of the
# slots, +20 lowest free slot, +24 slot of the last item added. A slot is 32 bytes: +0 type, +4 item id,
# +8 quantity, +12 variation index (-1 when free), +16 sort word, +20 byte "in use".

INV_AT, INV_LIST, SLOT_SIZE, VAR_TABLE = 296, 204, 32, 252

# Weapon, shield, bow and ammunition ids (item id = weapon number, +1 for each upgrade level) from the
# community lists of the RPCS3 cheat tables (FearLess Cheat Engine, "Demons Souls [RPCS3]").
WEAPON_LIST = (
    (10000, "Dagger"),
    (10001, "Dagger+1"),
    (10002, "Dagger+2"),
    (10003, "Dagger+3"),
    (10004, "Dagger+4"),
    (10005, "Dagger+5"),
    (10006, "Dagger+6"),
    (10007, "Dagger+7"),
    (10008, "Dagger+8"),
    (10009, "Dagger+9"),
    (10010, "Dagger+10"),
    (10011, "Quality Dagger+1"),
    (10012, "Quality Dagger+2"),
    (10013, "Quality Dagger+3"),
    (10014, "Quality Dagger+4"),
    (10015, "Quality Dagger+5"),
    (10021, "Mercury Dagger+1"),
    (10022, "Mercury Dagger+2"),
    (10023, "Mercury Dagger+3"),
    (10024, "Mercury Dagger+4"),
    (10025, "Mercury Dagger+5"),
    (10031, "Sharp Dagger+1"),
    (10032, "Sharp Dagger+2"),
    (10033, "Sharp Dagger+3"),
    (10034, "Sharp Dagger+4"),
    (10035, "Sharp Dagger+5"),
    (10041, "Fatal Dagger+1"),
    (10042, "Fatal Dagger+2"),
    (10043, "Fatal Dagger+3"),
    (10044, "Fatal Dagger+4"),
    (10045, "Fatal Dagger+5"),
    (10051, "Crescent Dagger+1"),
    (10052, "Crescent Dagger+2"),
    (10053, "Crescent Dagger+3"),
    (10054, "Crescent Dagger+4"),
    (10055, "Crescent Dagger+5"),
    (10100, "Parrying Dagger"),
    (10101, "Parrying Dagger+1"),
    (10102, "Parrying Dagger+2"),
    (10103, "Parrying Dagger+3"),
    (10104, "Parrying Dagger+4"),
    (10105, "Parrying Dagger+5"),
    (10106, "Parrying Dagger+6"),
    (10107, "Parrying Dagger+7"),
    (10108, "Parrying Dagger+8"),
    (10109, "Parrying Dagger+9"),
    (10110, "Parrying Dagger+10"),
    (10111, "Quality Parrying Dagger+1"),
    (10112, "Quality Parrying Dagger+2"),
    (10113, "Quality Parrying Dagger+3"),
    (10114, "Quality Parrying Dagger+4"),
    (10115, "Quality Parrying Dagger+5"),
    (10121, "Mercury Parrying Dagger+1"),
    (10122, "Mercury Parrying Dagger+2"),
    (10123, "Mercury Parrying Dagger+3"),
    (10124, "Mercury Parrying Dagger+4"),
    (10125, "Mercury Parrying Dagger+5"),
    (10131, "Fatal Parrying Dagger+1"),
    (10132, "Fatal Parrying Dagger+2"),
    (10133, "Fatal Parrying Dagger+3"),
    (10134, "Fatal Parrying Dagger+4"),
    (10135, "Fatal Parrying Dagger+5"),
    (10141, "Sharp Parrying Dagger+1"),
    (10142, "Sharp Parrying Dagger+2"),
    (10143, "Sharp Parrying Dagger+3"),
    (10144, "Sharp Parrying Dagger+4"),
    (10145, "Sharp Parrying Dagger+5"),
    (10151, "Crescent Parrying Dagger+1"),
    (10152, "Crescent Parrying Dagger+2"),
    (10153, "Crescent Parrying Dagger+3"),
    (10154, "Crescent Parrying Dagger+4"),
    (10155, "Crescent Parrying Dagger+5"),
    (10200, "Mail Breaker"),
    (10201, "Mail Breaker+1"),
    (10202, "Mail Breaker+2"),
    (10203, "Mail Breaker+3"),
    (10204, "Mail Breaker+4"),
    (10205, "Mail Breaker+5"),
    (10206, "Mail Breaker+6"),
    (10207, "Mail Breaker+7"),
    (10208, "Mail Breaker+8"),
    (10209, "Mail Breaker+9"),
    (10210, "Mail Breaker+10"),
    (10211, "Quality Mail Breaker+1"),
    (10212, "Quality Mail Breaker+2"),
    (10213, "Quality Mail Breaker+3"),
    (10214, "Quality Mail Breaker+4"),
    (10215, "Quality Mail Breaker+5"),
    (10221, "Mercury Mail Breaker+1"),
    (10222, "Mercury Mail Breaker+2"),
    (10223, "Mercury Mail Breaker+3"),
    (10224, "Mercury Mail Breaker+4"),
    (10225, "Mercury Mail Breaker+5"),
    (10231, "Fatal Mail Breaker+1"),
    (10232, "Fatal Mail Breaker+2"),
    (10233, "Fatal Mail Breaker+3"),
    (10234, "Fatal Mail Breaker+4"),
    (10235, "Fatal Mail Breaker+5"),
    (10241, "Sharp Mail Breaker+1"),
    (10242, "Sharp Mail Breaker+2"),
    (10243, "Sharp Mail Breaker+3"),
    (10244, "Sharp Mail Breaker+4"),
    (10245, "Sharp Mail Breaker+5"),
    (10251, "Crescent Mail Breaker+1"),
    (10252, "Crescent Mail Breaker+2"),
    (10253, "Crescent Mail Breaker+3"),
    (10254, "Crescent Mail Breaker+4"),
    (10255, "Crescent Mail Breaker+5"),
    (10400, "Baby's Nail"),
    (10401, "Baby's Nail+1"),
    (10402, "Baby's Nail+2"),
    (10403, "Baby's Nail+3"),
    (10404, "Baby's Nail+4"),
    (10405, "Baby's Nail+5"),
    (10500, "Geri's Stiletto"),
    (10501, "Geri's Stiletto+1"),
    (10502, "Geri's Stiletto+2"),
    (10503, "Geri's Stiletto+3"),
    (10504, "Geri's Stiletto+4"),
    (10505, "Geri's Stiletto+5"),
    (10600, "Kris Blade"),
    (10601, "Kris Blade+1"),
    (10602, "Kris Blade+2"),
    (10603, "Kris Blade+3"),
    (10604, "Kris Blade+4"),
    (10605, "Kris Blade+5"),
    (10700, "Secret Dagger"),
    (10701, "Secret Dagger+1"),
    (10702, "Secret Dagger+2"),
    (10703, "Secret Dagger+3"),
    (10704, "Secret Dagger+4"),
    (10705, "Secret Dagger+5"),
    (10706, "Secret Dagger+6"),
    (10707, "Secret Dagger+7"),
    (10708, "Secret Dagger+8"),
    (10709, "Secret Dagger+9"),
    (10710, "Secret Dagger+10"),
    (10711, "Sharp Secret Dagger+1"),
    (10712, "Sharp Secret Dagger+2"),
    (10713, "Sharp Secret Dagger+3"),
    (10714, "Sharp Secret Dagger+4"),
    (10715, "Sharp Secret Dagger+5"),
    (10721, "Tearing Dagger+1"),
    (10722, "Tearing Dagger+2"),
    (10723, "Tearing Dagger+3"),
    (10731, "Crescent Secret Dagger+1"),
    (10732, "Crescent Secret Dagger+2"),
    (10733, "Crescent Secret Dagger+3"),
    (10734, "Crescent Secret Dagger+4"),
    (10735, "Crescent Secret Dagger+5"),
    (10741, "Quality Secret Dagger+1"),
    (10742, "Quality Secret Dagger+2"),
    (10743, "Quality Secret Dagger+3"),
    (10744, "Quality Secret Dagger+4"),
    (10745, "Quality Secret Dagger+5"),
    (10751, "Mercury Secret Dagger+1"),
    (10752, "Mercury Secret Dagger+2"),
    (10753, "Mercury Secret Dagger+3"),
    (10754, "Mercury Secret Dagger+4"),
    (10755, "Mercury Secret Dagger+5"),
    (10761, "Fatal Secret Dagger+1"),
    (10762, "Fatal Secret Dagger+2"),
    (10763, "Fatal Secret Dagger+3"),
    (10764, "Fatal Secret Dagger+4"),
    (10765, "Fatal Secret Dagger+5"),
    (20000, "Short Sword"),
    (20001, "Short Sword+1"),
    (20002, "Short Sword+2"),
    (20003, "Short Sword+3"),
    (20004, "Short Sword+4"),
    (20005, "Short Sword+5"),
    (20006, "Short Sword+6"),
    (20007, "Short Sword+7"),
    (20008, "Short Sword+8"),
    (20009, "Short Sword+9"),
    (20010, "Short Sword+10"),
    (20011, "Quality Short Sword+1"),
    (20012, "Quality Short Sword+2"),
    (20013, "Quality Short Sword+3"),
    (20014, "Quality Short Sword+4"),
    (20015, "Quality Short Sword+5"),
    (20021, "Dragon Short Sword+1"),
    (20022, "Dragon Short Sword+2"),
    (20023, "Dragon Short Sword+3"),
    (20024, "Dragon Short Sword+4"),
    (20025, "Dragon Short Sword+5"),
    (20031, "Moon Short Sword+1"),
    (20032, "Moon Short Sword+2"),
    (20033, "Moon Short Sword+3"),
    (20034, "Moon Short Sword+4"),
    (20035, "Moon Short Sword+5"),
    (20041, "Crushing Short Sword+1"),
    (20042, "Crushing Short Sword+2"),
    (20043, "Crushing Short Sword+3"),
    (20044, "Crushing Short Sword+4"),
    (20045, "Crushing Short Sword+5"),
    (20051, "Blessed Short Sword+1"),
    (20052, "Blessed Short Sword+2"),
    (20053, "Blessed Short Sword+3"),
    (20054, "Blessed Short Sword+4"),
    (20055, "Blessed Short Sword+5"),
    (20100, "Broadsword"),
    (20101, "Broadsword+1"),
    (20102, "Broadsword+2"),
    (20103, "Broadsword+3"),
    (20104, "Broadsword+4"),
    (20105, "Broadsword+5"),
    (20106, "Broadsword+6"),
    (20107, "Broadsword+7"),
    (20108, "Broadsword+8"),
    (20109, "Broadsword+9"),
    (20110, "Broadsword+10"),
    (20111, "Sharp Broadsword+1"),
    (20112, "Sharp Broadsword+2"),
    (20113, "Sharp Broadsword+3"),
    (20114, "Sharp Broadsword+4"),
    (20115, "Sharp Broadsword+5"),
    (20121, "Tearing Broadsword+1"),
    (20122, "Tearing Broadsword+2"),
    (20123, "Tearing Broadsword+3"),
    (20124, "Tearing Broadsword+4"),
    (20125, "Tearing Broadsword+5"),
    (20131, "Crescent Broadsword+1"),
    (20132, "Crescent Broadsword+2"),
    (20133, "Crescent Broadsword+3"),
    (20134, "Crescent Broadsword+4"),
    (20135, "Crescent Broadsword+5"),
    (20141, "Quality Broadsword+1"),
    (20142, "Quality Broadsword+2"),
    (20143, "Quality Broadsword+3"),
    (20144, "Quality Broadsword+4"),
    (20145, "Quality Broadsword+5"),
    (20151, "Mercury Broadsword+1"),
    (20152, "Mercury Broadsword+2"),
    (20153, "Mercury Broadsword+3"),
    (20154, "Mercury Broadsword+4"),
    (20155, "Mercury Broadsword+5"),
    (20161, "Moon Broadsword+1"),
    (20162, "Moon Broadsword+2"),
    (20163, "Moon Broadsword+3"),
    (20164, "Moon Broadsword+4"),
    (20165, "Moon Broadsword+5"),
    (20200, "Long Sword"),
    (20201, "Long Sword+1"),
    (20202, "Long Sword+2"),
    (20203, "Long Sword+3"),
    (20204, "Long Sword+4"),
    (20205, "Long Sword+5"),
    (20206, "Long Sword+6"),
    (20207, "Long Sword+7"),
    (20208, "Long Sword+8"),
    (20209, "Long Sword+9"),
    (20210, "Long Sword+10"),
    (20211, "Quality Long Sword+1"),
    (20212, "Quality Long Sword+2"),
    (20213, "Quality Long Sword+3"),
    (20214, "Quality Long Sword+4"),
    (20215, "Quality Long Sword+5"),
    (20221, "Dragon Long Sword+1"),
    (20222, "Dragon Long Sword+2"),
    (20223, "Dragon Long Sword+3"),
    (20224, "Dragon Long Sword+4"),
    (20225, "Dragon Long Sword+5"),
    (20231, "Moon Long Sword+1"),
    (20232, "Moon Long Sword+2"),
    (20233, "Moon Long Sword+3"),
    (20234, "Moon Long Sword+4"),
    (20235, "Moon Long Sword+5"),
    (20241, "Crushing Long Sword+1"),
    (20242, "Crushing Long Sword+2"),
    (20243, "Crushing Long Sword+3"),
    (20244, "Crushing Long Sword+4"),
    (20245, "Crushing Long Sword+5"),
    (20251, "Blessed Long Sword+1"),
    (20252, "Blessed Long Sword+2"),
    (20253, "Blessed Long Sword+3"),
    (20254, "Blessed Long Sword+4"),
    (20255, "Blessed Long Sword+5"),
    (20300, "Flamberge"),
    (20301, "Flamberge+1"),
    (20302, "Flamberge+2"),
    (20303, "Flamberge+3"),
    (20304, "Flamberge+4"),
    (20305, "Flamberge+5"),
    (20306, "Flamberge+6"),
    (20307, "Flamberge+7"),
    (20308, "Flamberge+8"),
    (20309, "Flamberge+9"),
    (20310, "Flamberge+10"),
    (20311, "Sharp Flamberge+1"),
    (20312, "Sharp Flamberge+2"),
    (20313, "Sharp Flamberge+3"),
    (20314, "Sharp Flamberge+4"),
    (20315, "Sharp Flamberge+5"),
    (20321, "Tearing Flamberge+1"),
    (20322, "Tearing Flamberge+2"),
    (20323, "Tearing Flamberge+3"),
    (20324, "Tearing Flamberge+4"),
    (20325, "Tearing Flamberge+5"),
    (20331, "Crescent Flamberge+1"),
    (20332, "Crescent Flamberge+2"),
    (20333, "Crescent Flamberge+3"),
    (20334, "Crescent Flamberge+4"),
    (20335, "Crescent Flamberge+5"),
    (20341, "Quality Flamberge+1"),
    (20342, "Quality Flamberge+2"),
    (20343, "Quality Flamberge+3"),
    (20344, "Quality Flamberge+4"),
    (20345, "Quality Flamberge+5"),
    (20351, "Mercury Flamberge+1"),
    (20352, "Mercury Flamberge+2"),
    (20353, "Mercury Flamberge+3"),
    (20354, "Mercury Flamberge+4"),
    (20355, "Mercury Flamberge+5"),
    (20361, "Moon Flamberge+1"),
    (20362, "Moon Flamberge+2"),
    (20363, "Moon Flamberge+3"),
    (20364, "Moon Flamberge+4"),
    (20365, "Moon Flamberge+5"),
    (20400, "Bastard Sword"),
    (20401, "Bastard Sword+1"),
    (20402, "Bastard Sword+2"),
    (20403, "Bastard Sword+3"),
    (20404, "Bastard Sword+4"),
    (20405, "Bastard Sword+5"),
    (20406, "Bastard Sword+6"),
    (20407, "Bastard Sword+7"),
    (20408, "Bastard Sword+8"),
    (20409, "Bastard Sword+9"),
    (20410, "Bastard Sword+10"),
    (20411, "Quality Bastard Sword+1"),
    (20412, "Quality Bastard Sword+2"),
    (20413, "Quality Bastard Sword+3"),
    (20414, "Quality Bastard Sword+4"),
    (20415, "Quality Bastard Sword+5"),
    (20421, "Dragon Bastard Sword+1"),
    (20422, "Dragon Bastard Sword+2"),
    (20423, "Dragon Bastard Sword+3"),
    (20424, "Dragon Bastard Sword+4"),
    (20425, "Dragon Bastard Sword+5"),
    (20431, "Moon Bastard Sword+1"),
    (20432, "Moon Bastard Sword+2"),
    (20433, "Moon Bastard Sword+3"),
    (20434, "Moon Bastard Sword+4"),
    (20435, "Moon Bastard Sword+5"),
    (20441, "Crushing Bastard Sword+1"),
    (20442, "Crushing Bastard Sword+2"),
    (20443, "Crushing Bastard Sword+3"),
    (20444, "Crushing Bastard Sword+4"),
    (20445, "Crushing Bastard Sword+5"),
    (20451, "Blessed Bastard Sword+1"),
    (20452, "Blessed Bastard Sword+2"),
    (20453, "Blessed Bastard Sword+3"),
    (20454, "Blessed Bastard Sword+4"),
    (20455, "Blessed Bastard Sword+5"),
    (20500, "Claymore"),
    (20501, "Claymore+1"),
    (20502, "Claymore+2"),
    (20503, "Claymore+3"),
    (20504, "Claymore+4"),
    (20505, "Claymore+5"),
    (20506, "Claymore+6"),
    (20507, "Claymore+7"),
    (20508, "Claymore+8"),
    (20509, "Claymore+9"),
    (20510, "Claymore+10"),
    (20511, "Quality Claymore+1"),
    (20512, "Quality Claymore+2"),
    (20513, "Quality Claymore+3"),
    (20514, "Quality Claymore+4"),
    (20515, "Quality Claymore+5"),
    (20521, "Dragon Claymore+1"),
    (20522, "Dragon Claymore+2"),
    (20523, "Dragon Claymore+3"),
    (20524, "Dragon Claymore+4"),
    (20525, "Dragon Claymore+5"),
    (20531, "Moon Claymore+1"),
    (20532, "Moon Claymore+2"),
    (20533, "Moon Claymore+3"),
    (20534, "Moon Claymore+4"),
    (20535, "Moon Claymore+5"),
    (20541, "Crushing Claymore+1"),
    (20542, "Crushing Claymore+2"),
    (20543, "Crushing Claymore+3"),
    (20544, "Crushing Claymore+4"),
    (20545, "Crushing Claymore+5"),
    (20551, "Blessed Claymore+1"),
    (20552, "Blessed Claymore+2"),
    (20553, "Blessed Claymore+3"),
    (20554, "Blessed Claymore+4"),
    (20555, "Blessed Claymore+5"),
    (20600, "Great Sword"),
    (20601, "Great Sword+1"),
    (20602, "Great Sword+2"),
    (20603, "Great Sword+3"),
    (20604, "Great Sword+4"),
    (20605, "Great Sword+5"),
    (20606, "Great Sword+6"),
    (20607, "Great Sword+7"),
    (20608, "Great Sword+8"),
    (20609, "Great Sword+9"),
    (20610, "Great Sword+10"),
    (20611, "Quality Great Sword+1"),
    (20612, "Quality Great Sword+2"),
    (20613, "Quality Great Sword+3"),
    (20614, "Quality Great Sword+4"),
    (20615, "Quality Great Sword+5"),
    (20621, "Dragon Great Sword+1"),
    (20622, "Dragon Great Sword+2"),
    (20623, "Dragon Great Sword+3"),
    (20624, "Dragon Great Sword+4"),
    (20625, "Dragon Great Sword+5"),
    (20631, "Moon Great Sword+1"),
    (20632, "Moon Great Sword+2"),
    (20633, "Moon Great Sword+3"),
    (20634, "Moon Great Sword+4"),
    (20635, "Moon Great Sword+5"),
    (20641, "Crushing Great Sword+1"),
    (20642, "Crushing Great Sword+2"),
    (20643, "Crushing Great Sword+3"),
    (20644, "Crushing Great Sword+4"),
    (20645, "Crushing Great Sword+5"),
    (20651, "Blessed Great Sword+1"),
    (20652, "Blessed Great Sword+2"),
    (20653, "Blessed Great Sword+3"),
    (20654, "Blessed Great Sword+4"),
    (20655, "Blessed Great Sword+5"),
    (20700, "Dragon Bone Smasher"),
    (20701, "Dragon Bone Smasher+1"),
    (20702, "Dragon Bone Smasher+2"),
    (20703, "Dragon Bone Smasher+3"),
    (20704, "Dragon Bone Smasher+4"),
    (20705, "Dragon Bone Smasher+5"),
    (20800, "Rune Sword"),
    (20801, "Rune Sword+1"),
    (20802, "Rune Sword+2"),
    (20803, "Rune Sword+3"),
    (20804, "Rune Sword+4"),
    (20805, "Rune Sword+5"),
    (20900, "Soulbrandt"),
    (21000, "Demonbrandt"),
    (21100, "Storm Ruler"),
    (21300, "Knight Sword"),
    (21301, "Knight Sword+1"),
    (21302, "Knight Sword+2"),
    (21303, "Knight Sword+3"),
    (21304, "Knight Sword+4"),
    (21305, "Knight Sword+5"),
    (21306, "Knight Sword+6"),
    (21307, "Knight Sword+7"),
    (21308, "Knight Sword+8"),
    (21309, "Knight Sword+9"),
    (21310, "Knight Sword+10"),
    (21311, "Quality Knight Sword+1"),
    (21312, "Quality Knight Sword+2"),
    (21313, "Quality Knight Sword+3"),
    (21314, "Quality Knight Sword+4"),
    (21315, "Quality Knight Sword+5"),
    (21321, "Dragon Knight Sword+1"),
    (21322, "Dragon Knight Sword+2"),
    (21323, "Dragon Knight Sword+3"),
    (21324, "Dragon Knight Sword+4"),
    (21325, "Dragon Knight Sword+5"),
    (21331, "Moon Knight Sword+1"),
    (21332, "Moon Knight Sword+2"),
    (21333, "Moon Knight Sword+3"),
    (21334, "Moon Knight Sword+4"),
    (21335, "Moon Knight Sword+5"),
    (21341, "Crushing Knight Sword+1"),
    (21342, "Crushing Knight Sword+2"),
    (21343, "Crushing Knight Sword+3"),
    (21344, "Crushing Knight Sword+4"),
    (21345, "Crushing Knight Sword+5"),
    (21351, "Blessed Knight Sword+1"),
    (21352, "Blessed Knight Sword+2"),
    (21353, "Blessed Knight Sword+3"),
    (21354, "Blessed Knight Sword+4"),
    (21355, "Blessed Knight Sword+5"),
    (21400, "Broken Sword"),
    (21500, "Northern Regalia"),
    (21600, "Large Sword of Moonlight"),
    (21601, "Large Sword of Moonlight+1"),
    (21602, "Large Sword of Moonlight+2"),
    (21603, "Large Sword of Moonlight+3"),
    (21604, "Large Sword of Moonlight+4"),
    (21605, "Large Sword of Moonlight+5"),
    (21700, "Blueblood Sword"),
    (21800, "Penetrating Sword"),
    (21801, "Penetrating Sword+1"),
    (21802, "Penetrating Sword+2"),
    (21803, "Penetrating Sword+3"),
    (21804, "Penetrating Sword+4"),
    (21805, "Penetrating Sword+5"),
    (21900, "Morion Blade"),
    (30000, "Rapier"),
    (30001, "Rapier+1"),
    (30002, "Rapier+2"),
    (30003, "Rapier+3"),
    (30004, "Rapier+4"),
    (30005, "Rapier+5"),
    (30006, "Rapier+6"),
    (30007, "Rapier+7"),
    (30008, "Rapier+8"),
    (30009, "Rapier+9"),
    (30010, "Rapier+10"),
    (30011, "Quality Rapier+1"),
    (30012, "Quality Rapier+2"),
    (30013, "Quality Rapier+3"),
    (30014, "Quality Rapier+4"),
    (30015, "Quality Rapier+5"),
    (30021, "Mercury Rapier+1"),
    (30022, "Mercury Rapier+2"),
    (30023, "Mercury Rapier+3"),
    (30024, "Mercury Rapier+4"),
    (30025, "Mercury Rapier+5"),
    (30031, "Fatal Rapier+1"),
    (30032, "Fatal Rapier+2"),
    (30033, "Fatal Rapier+3"),
    (30034, "Fatal Rapier+4"),
    (30035, "Fatal Rapier+5"),
    (30041, "Sharp Rapier+1"),
    (30042, "Sharp Rapier+2"),
    (30043, "Sharp Rapier+3"),
    (30044, "Sharp Rapier+4"),
    (30045, "Sharp Rapier+5"),
    (30051, "Crescent Rapier+1"),
    (30052, "Crescent Rapier+2"),
    (30053, "Crescent Rapier+3"),
    (30054, "Crescent Rapier+4"),
    (30055, "Crescent Rapier+5"),
    (30100, "Estoc"),
    (30101, "Estoc+1"),
    (30102, "Estoc+2"),
    (30103, "Estoc+3"),
    (30104, "Estoc+4"),
    (30105, "Estoc+5"),
    (30106, "Estoc+6"),
    (30107, "Estoc+7"),
    (30108, "Estoc+8"),
    (30109, "Estoc+9"),
    (30110, "Estoc+10"),
    (30111, "Quality Estoc+1"),
    (30112, "Quality Estoc+2"),
    (30113, "Quality Estoc+3"),
    (30114, "Quality Estoc+4"),
    (30115, "Quality Estoc+5"),
    (30121, "Mercury Estoc+1"),
    (30122, "Mercury Estoc+2"),
    (30123, "Mercury Estoc+3"),
    (30124, "Mercury Estoc+4"),
    (30125, "Mercury Estoc+5"),
    (30131, "Fatal Estoc+1"),
    (30132, "Fatal Estoc+2"),
    (30133, "Fatal Estoc+3"),
    (30134, "Fatal Estoc+4"),
    (30135, "Fatal Estoc+5"),
    (30141, "Sharp Estoc+1"),
    (30142, "Sharp Estoc+2"),
    (30143, "Sharp Estoc+3"),
    (30144, "Sharp Estoc+4"),
    (30145, "Sharp Estoc+5"),
    (30151, "Crescent Estoc+1"),
    (30152, "Crescent Estoc+2"),
    (30153, "Crescent Estoc+3"),
    (30154, "Crescent Estoc+4"),
    (30155, "Crescent Estoc+5"),
    (30200, "Epee Rapier"),
    (30201, "Epee Rapier+1"),
    (30202, "Epee Rapier+2"),
    (30203, "Epee Rapier+3"),
    (30204, "Epee Rapier+4"),
    (30205, "Epee Rapier+5"),
    (30300, "Spiral Rapier"),
    (30301, "Spiral Rapier+1"),
    (30302, "Spiral Rapier+2"),
    (30303, "Spiral Rapier+3"),
    (30304, "Spiral Rapier+4"),
    (30305, "Spiral Rapier+5"),
    (30306, "Spiral Rapier+6"),
    (30307, "Spiral Rapier+7"),
    (30308, "Spiral Rapier+8"),
    (30309, "Spiral Rapier+9"),
    (30310, "Spiral Rapier+10"),
    (30311, "Quality Spiral Rapier+1"),
    (30312, "Quality Spiral Rapier+2"),
    (30313, "Quality Spiral Rapier+3"),
    (30314, "Quality Spiral Rapier+4"),
    (30315, "Quality Spiral Rapier+5"),
    (30321, "Mercury Spiral Rapier+1"),
    (30322, "Mercury Spiral Rapier+2"),
    (30323, "Mercury Spiral Rapier+3"),
    (30324, "Mercury Spiral Rapier+4"),
    (30325, "Mercury Spiral Rapier+5"),
    (30331, "Fatal Spiral Rapier+1"),
    (30332, "Fatal Spiral Rapier+2"),
    (30333, "Fatal Spiral Rapier+3"),
    (30334, "Fatal Spiral Rapier+4"),
    (30335, "Fatal Spiral Rapier+5"),
    (30341, "Sharp Spiral Rapier+1"),
    (30342, "Sharp Spiral Rapier+2"),
    (30343, "Sharp Spiral Rapier+3"),
    (30344, "Sharp Spiral Rapier+4"),
    (30345, "Sharp Spiral Rapier+5"),
    (30351, "Crescent Spiral Rapier+1"),
    (30352, "Crescent Spiral Rapier+2"),
    (30353, "Crescent Spiral Rapier+3"),
    (30354, "Crescent Spiral Rapier+4"),
    (30355, "Crescent Spiral Rapier+5"),
    (30400, "Needle of Eternal Agony"),
    (40000, "Scimitar"),
    (40001, "Scimitar+1"),
    (40002, "Scimitar+2"),
    (40003, "Scimitar+3"),
    (40004, "Scimitar+4"),
    (40005, "Scimitar+5"),
    (40006, "Scimitar+6"),
    (40007, "Scimitar+7"),
    (40008, "Scimitar+8"),
    (40009, "Scimitar+9"),
    (40010, "Scimitar+10"),
    (40011, "Sharp Scimitar+1"),
    (40012, "Sharp Scimitar+2"),
    (40013, "Sharp Scimitar+3"),
    (40014, "Sharp Scimitar+4"),
    (40015, "Sharp Scimitar+5"),
    (40021, "Tearing Scimitar+1"),
    (40022, "Tearing Scimitar+2"),
    (40023, "Tearing Scimitar+3"),
    (40024, "Tearing Scimitar+4"),
    (40025, "Tearing Scimitar+5"),
    (40031, "Crescent Scimitar+1"),
    (40032, "Crescent Scimitar+2"),
    (40033, "Crescent Scimitar+3"),
    (40034, "Crescent Scimitar+4"),
    (40035, "Crescent Scimitar+5"),
    (40041, "Quality Scimitar+1"),
    (40042, "Quality Scimitar+2"),
    (40043, "Quality Scimitar+3"),
    (40044, "Quality Scimitar+4"),
    (40045, "Quality Scimitar+5"),
    (40051, "Mercury Scimitar+1"),
    (40052, "Mercury Scimitar+2"),
    (40053, "Mercury Scimitar+3"),
    (40054, "Mercury Scimitar+4"),
    (40055, "Mercury Scimitar+5"),
    (40061, "Moon Scimitar+1"),
    (40062, "Moon Scimitar+2"),
    (40063, "Moon Scimitar+3"),
    (40064, "Moon Scimitar+4"),
    (40065, "Moon Scimitar+5"),
    (40100, "Kilij"),
    (40101, "Kilij+1"),
    (40102, "Kilij+2"),
    (40103, "Kilij+3"),
    (40104, "Kilij+4"),
    (40105, "Kilij+5"),
    (40106, "Kilij+6"),
    (40107, "Kilij+7"),
    (40108, "Kilij+8"),
    (40109, "Kilij+9"),
    (40110, "Kilij+10"),
    (40111, "Sharp Kilij+1"),
    (40112, "Sharp Kilij+2"),
    (40113, "Sharp Kilij+3"),
    (40114, "Sharp Kilij+4"),
    (40115, "Sharp Kilij+5"),
    (40121, "Tearing Kilij+1"),
    (40122, "Tearing Kilij+2"),
    (40123, "Tearing Kilij+3"),
    (40124, "Tearing Kilij+4"),
    (40125, "Tearing Kilij+5"),
    (40131, "Crescent Kilij+1"),
    (40132, "Crescent Kilij+2"),
    (40133, "Crescent Kilij+3"),
    (40134, "Crescent Kilij+4"),
    (40135, "Crescent Kilij+5"),
    (40141, "Quality Kilij+1"),
    (40142, "Quality Kilij+2"),
    (40143, "Quality Kilij+3"),
    (40144, "Quality Kilij+4"),
    (40145, "Quality Kilij+5"),
    (40151, "Mercury Kilij+1"),
    (40152, "Mercury Kilij+2"),
    (40153, "Mercury Kilij+3"),
    (40154, "Mercury Kilij+4"),
    (40155, "Mercury Kilij+5"),
    (40161, "Moon Kilij+1"),
    (40162, "Moon Kilij+2"),
    (40163, "Moon Kilij+3"),
    (40164, "Moon Kilij+4"),
    (40165, "Moon Kilij+5"),
    (40200, "Shotel"),
    (40201, "Shotel+1"),
    (40202, "Shotel+2"),
    (40203, "Shotel+3"),
    (40204, "Shotel+4"),
    (40205, "Shotel+5"),
    (40206, "Shotel+6"),
    (40207, "Shotel+7"),
    (40208, "Shotel+8"),
    (40209, "Shotel+9"),
    (40210, "Shotel+10"),
    (40211, "Sharp Shotel+1"),
    (40212, "Sharp Shotel+2"),
    (40213, "Sharp Shotel+3"),
    (40214, "Sharp Shotel+4"),
    (40215, "Sharp Shotel+5"),
    (40221, "Tearing Shotel+1"),
    (40222, "Tearing Shotel+2"),
    (40223, "Tearing Shotel+3"),
    (40224, "Tearing Shotel+4"),
    (40225, "Tearing Shotel+5"),
    (40231, "Quality Shotel+1"),
    (40232, "Quality Shotel+2"),
    (40233, "Quality Shotel+3"),
    (40234, "Quality Shotel+4"),
    (40235, "Quality Shotel+5"),
    (40241, "Mercury Shotel+1"),
    (40242, "Mercury Shotel+2"),
    (40243, "Mercury Shotel+3"),
    (40244, "Mercury Shotel+4"),
    (40245, "Mercury Shotel+5"),
    (40251, "Moon Shotel+1"),
    (40252, "Moon Shotel+2"),
    (40253, "Moon Shotel+3"),
    (40254, "Moon Shotel+4"),
    (40255, "Moon Shotel+5"),
    (40261, "Crescent Shotel+1"),
    (40262, "Crescent Shotel+2"),
    (40263, "Crescent Shotel+3"),
    (40264, "Crescent Shotel+4"),
    (40265, "Crescent Shotel+5"),
    (40300, "Falchion"),
    (40301, "Falchion+1"),
    (40302, "Falchion+2"),
    (40303, "Falchion+3"),
    (40304, "Falchion+4"),
    (40305, "Falchion+5"),
    (40306, "Falchion+6"),
    (40307, "Falchion+7"),
    (40308, "Falchion+8"),
    (40309, "Falchion+9"),
    (40310, "Falchion+10"),
    (40311, "Sharp Falchion+1"),
    (40312, "Sharp Falchion+2"),
    (40313, "Sharp Falchion+3"),
    (40314, "Sharp Falchion+4"),
    (40315, "Sharp Falchion+5"),
    (40321, "Tearing Falchion+1"),
    (40322, "Tearing Falchion+2"),
    (40323, "Tearing Falchion+3"),
    (40324, "Tearing Falchion+4"),
    (40325, "Tearing Falchion+5"),
    (40331, "Crescent Falchion+1"),
    (40332, "Crescent Falchion+2"),
    (40333, "Crescent Falchion+3"),
    (40334, "Crescent Falchion+4"),
    (40335, "Crescent Falchion+5"),
    (40341, "Quality Falchion+1"),
    (40342, "Quality Falchion+2"),
    (40343, "Quality Falchion+3"),
    (40344, "Quality Falchion+4"),
    (40345, "Quality Falchion+5"),
    (40351, "Mercury Falchion+1"),
    (40352, "Mercury Falchion+2"),
    (40353, "Mercury Falchion+3"),
    (40354, "Mercury Falchion+4"),
    (40355, "Mercury Falchion+5"),
    (40361, "Moon Falchion+1"),
    (40362, "Moon Falchion+2"),
    (40363, "Moon Falchion+3"),
    (40364, "Moon Falchion+4"),
    (40365, "Moon Falchion+5"),
    (40400, "Uchigatana"),
    (40401, "Uchigatana+1"),
    (40402, "Uchigatana+2"),
    (40403, "Uchigatana+3"),
    (40404, "Uchigatana+4"),
    (40405, "Uchigatana+5"),
    (40406, "Uchigatana+6"),
    (40407, "Uchigatana+7"),
    (40408, "Uchigatana+8"),
    (40409, "Uchigatana+9"),
    (40410, "Uchigatana+10"),
    (40411, "Sharp Uchigatana+1"),
    (40412, "Sharp Uchigatana+2"),
    (40413, "Sharp Uchigatana+3"),
    (40414, "Sharp Uchigatana+4"),
    (40415, "Sharp Uchigatana+5"),
    (40421, "Tearing Uchigatana+1"),
    (40422, "Tearing Uchigatana+2"),
    (40423, "Tearing Uchigatana+3"),
    (40424, "Tearing Uchigatana+4"),
    (40425, "Tearing Uchigatana+5"),
    (40431, "Crescent Uchigatana+1"),
    (40432, "Crescent Uchigatana+2"),
    (40433, "Crescent Uchigatana+3"),
    (40434, "Crescent Uchigatana+4"),
    (40435, "Crescent Uchigatana+5"),
    (40441, "Quality Uchigatana+1"),
    (40442, "Quality Uchigatana+2"),
    (40443, "Quality Uchigatana+3"),
    (40444, "Quality Uchigatana+4"),
    (40445, "Quality Uchigatana+5"),
    (40451, "Mercury Uchigatana+1"),
    (40452, "Mercury Uchigatana+2"),
    (40453, "Mercury Uchigatana+3"),
    (40454, "Mercury Uchigatana+4"),
    (40455, "Mercury Uchigatana+5"),
    (40461, "Moon Uchigatana+1"),
    (40462, "Moon Uchigatana+2"),
    (40463, "Moon Uchigatana+3"),
    (40464, "Moon Uchigatana+4"),
    (40465, "Moon Uchigatana+5"),
    (40500, "Hiltless"),
    (40501, "Hiltless+1"),
    (40502, "Hiltless+2"),
    (40503, "Hiltless+3"),
    (40504, "Hiltless+4"),
    (40505, "Hiltless+5"),
    (40600, "Blind"),
    (40601, "Blind+1"),
    (40602, "Blind+2"),
    (40603, "Blind+3"),
    (40604, "Blind+4"),
    (40605, "Blind+5"),
    (40700, "Magic Sword 'Makoto'"),
    (40701, "Magic Sword 'Makoto'+1"),
    (40702, "Magic Sword 'Makoto'+2"),
    (40703, "Magic Sword 'Makoto'+3"),
    (40704, "Magic Sword 'Makoto'+4"),
    (40705, "Magic Sword 'Makoto'+5"),
    (40900, "Large Sword of Searching"),
    (50000, "Battle Axe"),
    (50001, "Battle Axe+1"),
    (50002, "Battle Axe+2"),
    (50003, "Battle Axe+3"),
    (50004, "Battle Axe+4"),
    (50005, "Battle Axe+5"),
    (50006, "Battle Axe+6"),
    (50007, "Battle Axe+7"),
    (50008, "Battle Axe+8"),
    (50009, "Battle Axe+9"),
    (50010, "Battle Axe+10"),
    (50011, "Crushing Battle Axe+1"),
    (50012, "Crushing Battle Axe+2"),
    (50013, "Crushing Battle Axe+3"),
    (50014, "Crushing Battle Axe+4"),
    (50015, "Crushing Battle Axe+5"),
    (50021, "Dragon Battle Axe+1"),
    (50022, "Dragon Battle Axe+2"),
    (50023, "Dragon Battle Axe+3"),
    (50024, "Dragon Battle Axe+4"),
    (50025, "Dragon Battle Axe+5"),
    (50031, "Moon Battle Axe+1"),
    (50032, "Moon Battle Axe+2"),
    (50033, "Moon Battle Axe+3"),
    (50034, "Moon Battle Axe+4"),
    (50035, "Moon Battle Axe+5"),
    (50041, "Quality Battle Axe+1"),
    (50042, "Quality Battle Axe+2"),
    (50043, "Quality Battle Axe+3"),
    (50044, "Quality Battle Axe+4"),
    (50045, "Quality Battle Axe+5"),
    (50051, "Blessed Battle Axe+1"),
    (50052, "Blessed Battle Axe+2"),
    (50053, "Blessed Battle Axe+3"),
    (50054, "Blessed Battle Axe+4"),
    (50055, "Blessed Battle Axe+5"),
    (50200, "Great Axe"),
    (50201, "Great Axe+1"),
    (50202, "Great Axe+2"),
    (50203, "Great Axe+3"),
    (50204, "Great Axe+4"),
    (50205, "Great Axe+5"),
    (50206, "Great Axe+6"),
    (50207, "Great Axe+7"),
    (50208, "Great Axe+8"),
    (50209, "Great Axe+9"),
    (50210, "Great Axe+10"),
    (50211, "Crushing Great Axe+1"),
    (50212, "Crushing Great Axe+2"),
    (50213, "Crushing Great Axe+3"),
    (50214, "Crushing Great Axe+4"),
    (50215, "Crushing Great Axe+5"),
    (50221, "Dragon Great Axe+1"),
    (50222, "Dragon Great Axe+2"),
    (50223, "Dragon Great Axe+3"),
    (50224, "Dragon Great Axe+4"),
    (50225, "Dragon Great Axe+5"),
    (50231, "Moon Great Axe+1"),
    (50232, "Moon Great Axe+2"),
    (50233, "Moon Great Axe+3"),
    (50234, "Moon Great Axe+4"),
    (50235, "Moon Great Axe+5"),
    (50241, "Quality Great Axe+1"),
    (50242, "Quality Great Axe+2"),
    (50243, "Quality Great Axe+3"),
    (50244, "Quality Great Axe+4"),
    (50245, "Quality Great Axe+5"),
    (50251, "Blessed Great Axe+1"),
    (50252, "Blessed Great Axe+2"),
    (50253, "Blessed Great Axe+3"),
    (50254, "Blessed Great Axe+4"),
    (50255, "Blessed Great Axe+5"),
    (50300, "Crescent Axe"),
    (50301, "Crescent Axe+1"),
    (50302, "Crescent Axe+2"),
    (50303, "Crescent Axe+3"),
    (50304, "Crescent Axe+4"),
    (50305, "Crescent Axe+5"),
    (50306, "Crescent Axe+6"),
    (50307, "Crescent Axe+7"),
    (50308, "Crescent Axe+8"),
    (50309, "Crescent Axe+9"),
    (50310, "Crescent Axe+10"),
    (50311, "Crushing Crescent Axe+1"),
    (50312, "Crushing Crescent Axe+2"),
    (50313, "Crushing Crescent Axe+3"),
    (50314, "Crushing Crescent Axe+4"),
    (50315, "Crushing Crescent Axe+5"),
    (50321, "Dragon Crescent Axe+1"),
    (50322, "Dragon Crescent Axe+2"),
    (50323, "Dragon Crescent Axe+3"),
    (50324, "Dragon Crescent Axe+4"),
    (50325, "Dragon Crescent Axe+5"),
    (50331, "Moon Crescent Axe+1"),
    (50332, "Moon Crescent Axe+2"),
    (50333, "Moon Crescent Axe+3"),
    (50334, "Moon Crescent Axe+4"),
    (50335, "Moon Crescent Axe+5"),
    (50341, "Quality Crescent Axe+1"),
    (50342, "Quality Crescent Axe+2"),
    (50343, "Quality Crescent Axe+3"),
    (50344, "Quality Crescent Axe+4"),
    (50345, "Quality Crescent Axe+5"),
    (50351, "Blessed Crescent Axe+1"),
    (50352, "Blessed Crescent Axe+2"),
    (50353, "Blessed Crescent Axe+3"),
    (50354, "Blessed Crescent Axe+4"),
    (50355, "Blessed Crescent Axe+5"),
    (50400, "Guillotine Axe"),
    (50401, "Guillotine Axe+1"),
    (50402, "Guillotine Axe+2"),
    (50403, "Guillotine Axe+3"),
    (50404, "Guillotine Axe+4"),
    (50405, "Guillotine Axe+5"),
    (50406, "Guillotine Axe+6"),
    (50407, "Guillotine Axe+7"),
    (50408, "Guillotine Axe+8"),
    (50409, "Guillotine Axe+9"),
    (50410, "Guillotine Axe+10"),
    (50411, "Crushing Guillotine Axe+1"),
    (50412, "Crushing Guillotine Axe+2"),
    (50413, "Crushing Guillotine Axe+3"),
    (50414, "Crushing Guillotine Axe+4"),
    (50415, "Crushing Guillotine Axe+5"),
    (50421, "Dragon Guillotine Axe+1"),
    (50422, "Dragon Guillotine Axe+2"),
    (50423, "Dragon Guillotine Axe+3"),
    (50424, "Dragon Guillotine Axe+4"),
    (50425, "Dragon Guillotine Axe+5"),
    (50431, "Moon Guillotine Axe+1"),
    (50432, "Moon Guillotine Axe+2"),
    (50433, "Moon Guillotine Axe+3"),
    (50434, "Moon Guillotine Axe+4"),
    (50435, "Moon Guillotine Axe+5"),
    (50441, "Quality Guillotine Axe+1"),
    (50442, "Quality Guillotine Axe+2"),
    (50443, "Quality Guillotine Axe+3"),
    (50444, "Quality Guillotine Axe+4"),
    (50445, "Quality Guillotine Axe+5"),
    (50451, "Blessed Guillotine Axe+1"),
    (50452, "Blessed Guillotine Axe+2"),
    (50453, "Blessed Guillotine Axe+3"),
    (50454, "Blessed Guillotine Axe+4"),
    (50455, "Blessed Guillotine Axe+5"),
    (50500, "Dozer Axe"),
    (60000, "Club"),
    (60001, "Crushing Club+1"),
    (60002, "Crushing Club+2"),
    (60003, "Crushing Club+3"),
    (60004, "Crushing Club+4"),
    (60005, "Crushing Club+5"),
    (60011, "Blessed Club+1"),
    (60012, "Blessed Club+2"),
    (60013, "Blessed Club+3"),
    (60014, "Blessed Club+4"),
    (60015, "Blessed Club+5"),
    (60100, "Mace"),
    (60101, "Crushing Mace+1"),
    (60102, "Crushing Mace+2"),
    (60103, "Crushing Mace+3"),
    (60104, "Crushing Mace+4"),
    (60105, "Crushing Mace+5"),
    (60111, "Blessed Mace+1"),
    (60112, "Blessed Mace+2"),
    (60113, "Blessed Mace+3"),
    (60114, "Blessed Mace+4"),
    (60115, "Blessed Mace+5"),
    (60121, "Mace+1"),
    (60122, "Mace+2"),
    (60123, "Mace+3"),
    (60124, "Mace+4"),
    (60125, "Mace+5"),
    (60126, "Mace+6"),
    (60127, "Mace+7"),
    (60128, "Mace+8"),
    (60129, "Mace+9"),
    (60130, "Mace+10"),
    (60131, "Quality Mace+1"),
    (60132, "Quality Mace+2"),
    (60133, "Quality Mace+3"),
    (60134, "Quality Mace+4"),
    (60135, "Quality Mace+5"),
    (60141, "Dragon Mace+1"),
    (60142, "Dragon Mace+2"),
    (60143, "Dragon Mace+3"),
    (60144, "Dragon Mace+4"),
    (60145, "Dragon Mace+5"),
    (60151, "Moon Mace+1"),
    (60152, "Moon Mace+2"),
    (60153, "Moon Mace+3"),
    (60154, "Moon Mace+4"),
    (60155, "Moon Mace+5"),
    (60200, "War Pick"),
    (60201, "War Pick+1"),
    (60202, "War Pick+2"),
    (60203, "War Pick+3"),
    (60204, "War Pick+4"),
    (60205, "War Pick+5"),
    (60206, "War Pick+6"),
    (60207, "War Pick+7"),
    (60208, "War Pick+8"),
    (60209, "War Pick+9"),
    (60210, "War Pick+10"),
    (60211, "Quality War Pick+1"),
    (60212, "Quality War Pick+2"),
    (60213, "Quality War Pick+3"),
    (60214, "Quality War Pick+4"),
    (60215, "Quality War Pick+5"),
    (60221, "Mercury War Pick+1"),
    (60222, "Mercury War Pick+2"),
    (60223, "Mercury War Pick+3"),
    (60224, "Mercury War Pick+4"),
    (60225, "Mercury War Pick+5"),
    (60231, "Sharp War Pick+1"),
    (60232, "Sharp War Pick+2"),
    (60233, "Sharp War Pick+3"),
    (60234, "Sharp War Pick+4"),
    (60235, "Sharp War Pick+5"),
    (60241, "Tearing War Pick+1"),
    (60242, "Tearing War Pick+2"),
    (60243, "Tearing War Pick+3"),
    (60244, "Tearing War Pick+4"),
    (60245, "Tearing War Pick+5"),
    (60251, "Moon War Pick+1"),
    (60252, "Moon War Pick+2"),
    (60253, "Moon War Pick+3"),
    (60254, "Moon War Pick+4"),
    (60255, "Moon War Pick+5"),
    (60300, "Morning Star"),
    (60301, "Crushing Morning Star+1"),
    (60302, "Crushing Morning Star+2"),
    (60303, "Crushing Morning Star+3"),
    (60304, "Crushing Morning Star+4"),
    (60305, "Crushing Morning Star+5"),
    (60311, "Blessed Morning Star+1"),
    (60312, "Blessed Morning Star+2"),
    (60313, "Blessed Morning Star+3"),
    (60314, "Blessed Morning Star+4"),
    (60315, "Blessed Morning Star+5"),
    (60321, "Morning Star+1"),
    (60322, "Morning Star+2"),
    (60323, "Morning Star+3"),
    (60324, "Morning Star+4"),
    (60325, "Morning Star+5"),
    (60326, "Morning Star+6"),
    (60327, "Morning Star+7"),
    (60328, "Morning Star+8"),
    (60329, "Morning Star+9"),
    (60330, "Morning Star+10"),
    (60331, "Quality Morning Star+1"),
    (60332, "Quality Morning Star+2"),
    (60333, "Quality Morning Star+3"),
    (60334, "Quality Morning Star+4"),
    (60335, "Quality Morning Star+5"),
    (60341, "Dragon Morning Star+1"),
    (60342, "Dragon Morning Star+2"),
    (60343, "Dragon Morning Star+3"),
    (60344, "Dragon Morning Star+4"),
    (60345, "Dragon Morning Star+5"),
    (60351, "Moon Morning Star+1"),
    (60352, "Moon Morning Star+2"),
    (60353, "Moon Morning Star+3"),
    (60354, "Moon Morning Star+4"),
    (60355, "Moon Morning Star+5"),
    (60400, "Great Club"),
    (60401, "Crushing Great Club+1"),
    (60402, "Crushing Great Club+2"),
    (60403, "Crushing Great Club+3"),
    (60404, "Crushing Great Club+4"),
    (60405, "Crushing Great Club+5"),
    (60411, "Blessed Great Club+1"),
    (60412, "Blessed Great Club+2"),
    (60413, "Blessed Great Club+3"),
    (60414, "Blessed Great Club+4"),
    (60415, "Blessed Great Club+5"),
    (60500, "Bramd"),
    (60501, "Bramd+1"),
    (60502, "Bramd+2"),
    (60503, "Bramd+3"),
    (60504, "Bramd+4"),
    (60505, "Bramd+5"),
    (60600, "Pickaxe"),
    (60601, "Pickaxe+1"),
    (60602, "Pickaxe+2"),
    (60603, "Pickaxe+3"),
    (60604, "Pickaxe+4"),
    (60605, "Pickaxe+5"),
    (60606, "Pickaxe+6"),
    (60607, "Pickaxe+7"),
    (60608, "Pickaxe+8"),
    (60609, "Pickaxe+9"),
    (60610, "Pickaxe+10"),
    (60611, "Quality Pickaxe+1"),
    (60612, "Quality Pickaxe+2"),
    (60613, "Quality Pickaxe+3"),
    (60614, "Quality Pickaxe+4"),
    (60615, "Quality Pickaxe+5"),
    (60621, "Mercury Pickaxe+1"),
    (60622, "Mercury Pickaxe+2"),
    (60623, "Mercury Pickaxe+3"),
    (60624, "Mercury Pickaxe+4"),
    (60625, "Mercury Pickaxe+5"),
    (60631, "Sharp Pickaxe+1"),
    (60632, "Sharp Pickaxe+2"),
    (60633, "Sharp Pickaxe+3"),
    (60634, "Sharp Pickaxe+4"),
    (60635, "Sharp Pickaxe+5"),
    (60641, "Tearing Pickaxe+1"),
    (60642, "Tearing Pickaxe+2"),
    (60643, "Tearing Pickaxe+3"),
    (60644, "Tearing Pickaxe+4"),
    (60645, "Tearing Pickaxe+5"),
    (60651, "Moon Pickaxe+1"),
    (60652, "Moon Pickaxe+2"),
    (60653, "Moon Pickaxe+3"),
    (60654, "Moon Pickaxe+4"),
    (60655, "Moon Pickaxe+5"),
    (60700, "Meat Cleaver"),
    (70000, "Short Spear"),
    (70001, "Short Spear+1"),
    (70002, "Short Spear+2"),
    (70003, "Short Spear+3"),
    (70004, "Short Spear+4"),
    (70005, "Short Spear+5"),
    (70006, "Short Spear+6"),
    (70007, "Short Spear+7"),
    (70008, "Short Spear+8"),
    (70009, "Short Spear+9"),
    (70010, "Short Spear+10"),
    (70011, "Quality Short Spear+1"),
    (70012, "Quality Short Spear+2"),
    (70013, "Quality Short Spear+3"),
    (70014, "Quality Short Spear+4"),
    (70015, "Quality Short Spear+5"),
    (70021, "Mercury Short Spear+1"),
    (70022, "Mercury Short Spear+2"),
    (70023, "Mercury Short Spear+3"),
    (70024, "Mercury Short Spear+4"),
    (70025, "Mercury Short Spear+5"),
    (70031, "Sharp Short Spear+1"),
    (70032, "Sharp Short Spear+2"),
    (70033, "Sharp Short Spear+3"),
    (70034, "Sharp Short Spear+4"),
    (70035, "Sharp Short Spear+5"),
    (70041, "Fatal Short Spear+1"),
    (70042, "Fatal Short Spear+2"),
    (70043, "Fatal Short Spear+3"),
    (70044, "Fatal Short Spear+4"),
    (70045, "Fatal Short Spear+5"),
    (70051, "Moon Short Spear+1"),
    (70052, "Moon Short Spear+2"),
    (70053, "Moon Short Spear+3"),
    (70054, "Moon Short Spear+4"),
    (70055, "Moon Short Spear+5"),
    (70100, "Winged Spear"),
    (70101, "Winged Spear+1"),
    (70102, "Winged Spear+2"),
    (70103, "Winged Spear+3"),
    (70104, "Winged Spear+4"),
    (70105, "Winged Spear+5"),
    (70106, "Winged Spear+6"),
    (70107, "Winged Spear+7"),
    (70108, "Winged Spear+8"),
    (70109, "Winged Spear+9"),
    (70110, "Winged Spear+10"),
    (70111, "Quality Winged Spear+1"),
    (70112, "Quality Winged Spear+2"),
    (70113, "Quality Winged Spear+3"),
    (70114, "Quality Winged Spear+4"),
    (70115, "Quality Winged Spear+5"),
    (70121, "Mercury Winged Spear+1"),
    (70122, "Mercury Winged Spear+2"),
    (70123, "Mercury Winged Spear+3"),
    (70124, "Mercury Winged Spear+4"),
    (70125, "Mercury Winged Spear+5"),
    (70131, "Sharp Winged Spear+1"),
    (70132, "Sharp Winged Spear+2"),
    (70133, "Sharp Winged Spear+3"),
    (70134, "Sharp Winged Spear+4"),
    (70135, "Sharp Winged Spear+5"),
    (70141, "Fatal Winged Spear+1"),
    (70142, "Fatal Winged Spear+2"),
    (70143, "Fatal Winged Spear+3"),
    (70144, "Fatal Winged Spear+4"),
    (70145, "Fatal Winged Spear+5"),
    (70151, "Moon Winged Spear+1"),
    (70152, "Moon Winged Spear+2"),
    (70153, "Moon Winged Spear+3"),
    (70154, "Moon Winged Spear+4"),
    (70155, "Moon Winged Spear+5"),
    (70300, "Istarelle"),
    (70301, "Istarelle+1"),
    (70302, "Istarelle+2"),
    (70303, "Istarelle+3"),
    (70304, "Istarelle+4"),
    (70305, "Istarelle+5"),
    (70400, "Scraping Spear"),
    (80000, "War Scythe"),
    (80001, "War Scythe+1"),
    (80002, "War Scythe+2"),
    (80003, "War Scythe+3"),
    (80004, "War Scythe+4"),
    (80005, "War Scythe+5"),
    (80006, "War Scythe+6"),
    (80007, "War Scythe+7"),
    (80008, "War Scythe+8"),
    (80009, "War Scythe+9"),
    (80010, "War Scythe+10"),
    (80011, "Sharp War Scythe+1"),
    (80012, "Sharp War Scythe+2"),
    (80013, "Sharp War Scythe+3"),
    (80014, "Sharp War Scythe+4"),
    (80015, "Sharp War Scythe+5"),
    (80021, "Tearing War Scythe+1"),
    (80022, "Tearing War Scythe+2"),
    (80023, "Tearing War Scythe+3"),
    (80024, "Tearing War Scythe+4"),
    (80025, "Tearing War Scythe+5"),
    (80031, "Crescent War Scythe+1"),
    (80032, "Crescent War Scythe+2"),
    (80033, "Crescent War Scythe+3"),
    (80034, "Crescent War Scythe+4"),
    (80035, "Crescent War Scythe+5"),
    (80041, "Quality War Scythe+1"),
    (80042, "Quality War Scythe+2"),
    (80043, "Quality War Scythe+3"),
    (80044, "Quality War Scythe+4"),
    (80045, "Quality War Scythe+5"),
    (80051, "Mercury War Scythe+1"),
    (80052, "Mercury War Scythe+2"),
    (80053, "Mercury War Scythe+3"),
    (80054, "Mercury War Scythe+4"),
    (80055, "Mercury War Scythe+5"),
    (80061, "Moon War Scythe+1"),
    (80062, "Moon War Scythe+2"),
    (80063, "Moon War Scythe+3"),
    (80064, "Moon War Scythe+4"),
    (80065, "Moon War Scythe+5"),
    (80100, "Mirdan Hammer"),
    (80101, "Mirdan Hammer+1"),
    (80102, "Mirdan Hammer+2"),
    (80103, "Mirdan Hammer+3"),
    (80104, "Mirdan Hammer+4"),
    (80105, "Mirdan Hammer+5"),
    (80106, "Mirdan Hammer+6"),
    (80107, "Mirdan Hammer+7"),
    (80108, "Mirdan Hammer+8"),
    (80109, "Mirdan Hammer+9"),
    (80110, "Mirdan Hammer+10"),
    (80111, "Quality Mirdan Hammer+1"),
    (80112, "Quality Mirdan Hammer+2"),
    (80113, "Quality Mirdan Hammer+3"),
    (80114, "Quality Mirdan Hammer+4"),
    (80115, "Quality Mirdan Hammer+5"),
    (80121, "Mercury Mirdan Hammer+1"),
    (80122, "Mercury Mirdan Hammer+2"),
    (80123, "Mercury Mirdan Hammer+3"),
    (80131, "Crushing Mirdan Hammer+1"),
    (80132, "Crushing Mirdan Hammer+2"),
    (80133, "Crushing Mirdan Hammer+3"),
    (80134, "Crushing Mirdan Hammer+4"),
    (80135, "Crushing Mirdan Hammer+5"),
    (80141, "Dragon Mirdan Hammer+1"),
    (80142, "Dragon Mirdan Hammer+2"),
    (80143, "Dragon Mirdan Hammer+3"),
    (80144, "Dragon Mirdan Hammer+4"),
    (80145, "Dragon Mirdan Hammer+5"),
    (80151, "Moon Mirdan Hammer+1"),
    (80152, "Moon Mirdan Hammer+2"),
    (80153, "Moon Mirdan Hammer+3"),
    (80154, "Moon Mirdan Hammer+4"),
    (80155, "Moon Mirdan Hammer+5"),
    (80161, "Blessed Mirdan Hammer+1"),
    (80162, "Blessed Mirdan Hammer+2"),
    (80163, "Blessed Mirdan Hammer+3"),
    (80164, "Blessed Mirdan Hammer+4"),
    (80165, "Blessed Mirdan Hammer+5"),
    (80200, "Halberd"),
    (80201, "Halberd+1"),
    (80202, "Halberd+2"),
    (80203, "Halberd+3"),
    (80204, "Halberd+4"),
    (80205, "Halberd+5"),
    (80206, "Halberd+6"),
    (80207, "Halberd+7"),
    (80208, "Halberd+8"),
    (80209, "Halberd+9"),
    (80210, "Halberd+10"),
    (80211, "Quality Halberd+1"),
    (80212, "Quality Halberd+2"),
    (80213, "Quality Halberd+3"),
    (80214, "Quality Halberd+4"),
    (80215, "Quality Halberd+5"),
    (80221, "Mercury Halberd+1"),
    (80222, "Mercury Halberd+2"),
    (80223, "Mercury Halberd+3"),
    (80231, "Crushing Halberd+1"),
    (80232, "Crushing Halberd+2"),
    (80233, "Crushing Halberd+3"),
    (80234, "Crushing Halberd+4"),
    (80235, "Crushing Halberd+5"),
    (80241, "Dragon Halberd+1"),
    (80242, "Dragon Halberd+2"),
    (80243, "Dragon Halberd+3"),
    (80244, "Dragon Halberd+4"),
    (80245, "Dragon Halberd+5"),
    (80251, "Moon Halberd+1"),
    (80252, "Moon Halberd+2"),
    (80253, "Moon Halberd+3"),
    (80254, "Moon Halberd+4"),
    (80255, "Moon Halberd+5"),
    (80261, "Blessed Halberd+1"),
    (80262, "Blessed Halberd+2"),
    (80263, "Blessed Halberd+3"),
    (80264, "Blessed Halberd+4"),
    (80265, "Blessed Halberd+5"),
    (80300, "Phosphorescent Pole"),
    (80301, "Phosphorescent Pole+1"),
    (80302, "Phosphorescent Pole+2"),
    (80303, "Phosphorescent Pole+3"),
    (80304, "Phosphorescent Pole+4"),
    (80305, "Phosphorescent Pole+5"),
    (90000, "Wooden Catalyst"),
    (90001, "Crushing Wooden Catalyst+1"),
    (90002, "Crushing Wooden Catalyst+2"),
    (90003, "Crushing Wooden Catalyst+3"),
    (90004, "Crushing Wooden Catalyst+4"),
    (90005, "Crushing Wooden Catalyst+5"),
    (90100, "Silver Catalyst"),
    (90101, "Crushing Silver Catalyst+1"),
    (90102, "Crushing Silver Catalyst+2"),
    (90103, "Crushing Silver Catalyst+3"),
    (90104, "Crushing Silver Catalyst+4"),
    (90105, "Crushing Silver Catalyst+5"),
    (90200, "Insanity Catalyst"),
    (90400, "Talisman of God"),
    (90500, "Talisman of Beasts"),
    (100000, "Iron Knuckles"),
    (100001, "Crushing Iron Knuckles+1"),
    (100002, "Crushing Iron Knuckles+2"),
    (100003, "Crushing Iron Knuckles+3"),
    (100004, "Crushing Iron Knuckles+4"),
    (100005, "Crushing Iron Knuckles+5"),
    (100011, "Blessed Iron Knuckles+1"),
    (100012, "Blessed Iron Knuckles+2"),
    (100013, "Blessed Iron Knuckles+3"),
    (100014, "Blessed Iron Knuckles+4"),
    (100015, "Blessed Iron Knuckles+5"),
    (100021, "Iron Knuckles+1"),
    (100022, "Iron Knuckles+2"),
    (100023, "Iron Knuckles+3"),
    (100024, "Iron Knuckles+4"),
    (100025, "Iron Knuckles+5"),
    (100026, "Iron Knuckles+6"),
    (100027, "Iron Knuckles+7"),
    (100028, "Iron Knuckles+8"),
    (100029, "Iron Knuckles+9"),
    (100030, "Iron Knuckles+10"),
    (100031, "Quality Iron Knuckles+1"),
    (100032, "Quality Iron Knuckles+2"),
    (100033, "Quality Iron Knuckles+3"),
    (100034, "Quality Iron Knuckles+4"),
    (100035, "Quality Iron Knuckles+5"),
    (100041, "Dragon Iron Knuckles+1"),
    (100042, "Dragon Iron Knuckles+2"),
    (100043, "Dragon Iron Knuckles+3"),
    (100044, "Dragon Iron Knuckles+4"),
    (100045, "Dragon Iron Knuckles+5"),
    (100051, "Moon Iron Knuckles+1"),
    (100052, "Moon Iron Knuckles+2"),
    (100053, "Moon Iron Knuckles+3"),
    (100054, "Moon Iron Knuckles+4"),
    (100055, "Moon Iron Knuckles+5"),
    (100100, "Claws"),
    (100101, "Claws+1"),
    (100102, "Claws+2"),
    (100103, "Claws+3"),
    (100104, "Claws+4"),
    (100105, "Claws+5"),
    (100106, "Claws+6"),
    (100107, "Claws+7"),
    (100108, "Claws+8"),
    (100109, "Claws+9"),
    (100110, "Claws+10"),
    (100111, "Sharp Claws+1"),
    (100112, "Sharp Claws+2"),
    (100113, "Sharp Claws+3"),
    (100114, "Sharp Claws+4"),
    (100115, "Sharp Claws+5"),
    (100121, "Tearing Claws+1"),
    (100122, "Tearing Claws+2"),
    (100123, "Tearing Claws+3"),
    (100124, "Tearing Claws+4"),
    (100125, "Tearing Claws+5"),
    (100131, "Crescent Claws+1"),
    (100132, "Crescent Claws+2"),
    (100133, "Crescent Claws+3"),
    (100134, "Crescent Claws+4"),
    (100135, "Crescent Claws+5"),
    (100141, "Quality Claws+1"),
    (100142, "Quality Claws+2"),
    (100143, "Quality Claws+3"),
    (100144, "Quality Claws+4"),
    (100145, "Quality Claws+5"),
    (100151, "Mercury Claws+1"),
    (100152, "Mercury Claws+2"),
    (100153, "Mercury Claws+3"),
    (100154, "Mercury Claws+4"),
    (100155, "Mercury Claws+5"),
    (100161, "Moon Claws+1"),
    (100162, "Moon Claws+2"),
    (100163, "Moon Claws+3"),
    (100164, "Moon Claws+4"),
    (100165, "Moon Claws+5"),
    (100200, "Hands of God"),
    (100201, "Hands of God+1"),
    (100202, "Hands of God+2"),
    (100203, "Hands of God+3"),
    (100204, "Hands of God+4"),
    (100205, "Hands of God+5"),
    (130000, "Short Bow"),
    (130001, "Short Bow+1"),
    (130002, "Short Bow+2"),
    (130003, "Short Bow+3"),
    (130004, "Short Bow+4"),
    (130005, "Short Bow+5"),
    (130006, "Short Bow+6"),
    (130007, "Short Bow+7"),
    (130008, "Short Bow+8"),
    (130009, "Short Bow+9"),
    (130010, "Short Bow+10"),
    (130011, "Short Bow+1"),
    (130012, "Short Bow+2"),
    (130013, "Short Bow+3"),
    (130014, "Short Bow+4"),
    (130015, "Short Bow+5"),
    (130021, "Sticky Short Bow+1"),
    (130022, "Sticky Short Bow+2"),
    (130023, "Sticky Short Bow+3"),
    (130024, "Sticky Short Bow+4"),
    (130025, "Sticky Short Bow+5"),
    (130031, "Quality Short Bow+1"),
    (130032, "Quality Short Bow+2"),
    (130033, "Quality Short Bow+3"),
    (130034, "Quality Short Bow+4"),
    (130035, "Quality Short Bow+5"),
    (130100, "Compound Short Bow"),
    (130101, "Compound Short Bow+1"),
    (130102, "Compound Short Bow+2"),
    (130103, "Compound Short Bow+3"),
    (130104, "Compound Short Bow+4"),
    (130105, "Compound Short Bow+5"),
    (130106, "Compound Short Bow+6"),
    (130107, "Compound Short Bow+7"),
    (130108, "Compound Short Bow+8"),
    (130109, "Compound Short Bow+9"),
    (130110, "Compound Short Bow+10"),
    (130111, "Compound Short Bow+1"),
    (130112, "Compound Short Bow+2"),
    (130113, "Compound Short Bow+3"),
    (130114, "Compound Short Bow+4"),
    (130115, "Compound Short Bow+5"),
    (130121, "Sticky Compound Short Bow+1"),
    (130122, "Sticky Compound Short Bow+2"),
    (130123, "Sticky Compound Short Bow+3"),
    (130124, "Sticky Compound Short Bow+4"),
    (130125, "Sticky Compound Short Bow+5"),
    (130131, "Quality Compound Short Bow+1"),
    (130132, "Quality Compound Short Bow+2"),
    (130133, "Quality Compound Short Bow+3"),
    (130134, "Quality Compound Short Bow+4"),
    (130135, "Quality Compound Short Bow+5"),
    (130200, "Long Bow"),
    (130201, "Long Bow+1"),
    (130202, "Long Bow+2"),
    (130203, "Long Bow+3"),
    (130204, "Long Bow+4"),
    (130205, "Long Bow+5"),
    (130206, "Long Bow+6"),
    (130207, "Long Bow+7"),
    (130208, "Long Bow+8"),
    (130209, "Long Bow+9"),
    (130210, "Long Bow+10"),
    (130211, "Long Bow+1"),
    (130212, "Long Bow+2"),
    (130213, "Long Bow+3"),
    (130214, "Long Bow+4"),
    (130215, "Long Bow+5"),
    (130221, "Sticky Long Bow+1"),
    (130222, "Sticky Long Bow+2"),
    (130223, "Sticky Long Bow+3"),
    (130224, "Sticky Long Bow+4"),
    (130225, "Sticky Long Bow+5"),
    (130231, "Quality Long Bow+1"),
    (130232, "Quality Long Bow+2"),
    (130233, "Quality Long Bow+3"),
    (130234, "Quality Long Bow+4"),
    (130235, "Quality Long Bow+5"),
    (130300, "Compound Long Bow"),
    (130301, "Compound Long Bow+1"),
    (130302, "Compound Long Bow+2"),
    (130303, "Compound Long Bow+3"),
    (130304, "Compound Long Bow+4"),
    (130305, "Compound Long Bow+5"),
    (130306, "Compound Long Bow+6"),
    (130307, "Compound Long Bow+7"),
    (130308, "Compound Long Bow+8"),
    (130309, "Compound Long Bow+9"),
    (130310, "Compound Long Bow+10"),
    (130311, "Compound Long Bow+1"),
    (130312, "Compound Long Bow+2"),
    (130313, "Compound Long Bow+3"),
    (130314, "Compound Long Bow+4"),
    (130315, "Compound Long Bow+5"),
    (130321, "Sticky Compound Long Bow+1"),
    (130322, "Sticky Compound Long Bow+2"),
    (130323, "Sticky Compound Long Bow+3"),
    (130324, "Sticky Compound Long Bow+4"),
    (130325, "Sticky Compound Long Bow+5"),
    (130331, "Quality Compound Long Bow+1"),
    (130332, "Quality Compound Long Bow+2"),
    (130333, "Quality Compound Long Bow+3"),
    (130334, "Quality Compound Long Bow+4"),
    (130335, "Quality Compound Long Bow+5"),
    (130400, "White Bow"),
    (130401, "White Bow+1"),
    (130402, "White Bow+2"),
    (130403, "White Bow+3"),
    (130404, "White Bow+4"),
    (130405, "White Bow+5"),
    (130500, "Lava Bow"),
    (140000, "Light Crossbow"),
    (140100, "Heavy Crossbow"),
    (140200, "Gargoyle Crossbow"),
    (150000, "Buckler"),
    (150001, "Buckler+1"),
    (150002, "Buckler+2"),
    (150003, "Buckler+3"),
    (150004, "Buckler+4"),
    (150005, "Buckler+5"),
    (150006, "Buckler+6"),
    (150007, "Buckler+7"),
    (150008, "Buckler+8"),
    (150009, "Buckler+9"),
    (150010, "Buckler+10"),
    (150011, "Buckler+1"),
    (150012, "Buckler+2"),
    (150013, "Buckler+3"),
    (150014, "Buckler+4"),
    (150015, "Buckler+5"),
    (150021, "Dark Buckler+1"),
    (150022, "Dark Buckler+2"),
    (150023, "Dark Buckler+3"),
    (150024, "Dark Buckler+4"),
    (150025, "Dark Buckler+5"),
    (150100, "Wooden Shield"),
    (150200, "Kite Shield"),
    (150201, "Kite Shield+1"),
    (150202, "Kite Shield+2"),
    (150203, "Kite Shield+3"),
    (150204, "Kite Shield+4"),
    (150205, "Kite Shield+5"),
    (150206, "Kite Shield+6"),
    (150207, "Kite Shield+7"),
    (150208, "Kite Shield+8"),
    (150209, "Kite Shield+9"),
    (150210, "Kite Shield+10"),
    (150211, "Kite Shield+1"),
    (150212, "Kite Shield+2"),
    (150213, "Kite Shield+3"),
    (150214, "Kite Shield+4"),
    (150215, "Kite Shield+5"),
    (150221, "Dark Kite Shield+1"),
    (150222, "Dark Kite Shield+2"),
    (150223, "Dark Kite Shield+3"),
    (150224, "Dark Kite Shield+4"),
    (150225, "Dark Kite Shield+5"),
    (150300, "Heater Shield"),
    (150301, "Heater Shield+1"),
    (150302, "Heater Shield+2"),
    (150303, "Heater Shield+3"),
    (150304, "Heater Shield+4"),
    (150305, "Heater Shield+5"),
    (150306, "Heater Shield+6"),
    (150307, "Heater Shield+7"),
    (150308, "Heater Shield+8"),
    (150309, "Heater Shield+9"),
    (150310, "Heater Shield+10"),
    (150311, "Heater Shield+1"),
    (150312, "Heater Shield+2"),
    (150313, "Heater Shield+3"),
    (150314, "Heater Shield+4"),
    (150315, "Heater Shield+5"),
    (150321, "Dark Heater Shield+1"),
    (150322, "Dark Heater Shield+2"),
    (150323, "Dark Heater Shield+3"),
    (150324, "Dark Heater Shield+4"),
    (150325, "Dark Heater Shield+5"),
    (150400, "Adjudicator's Shield"),
    (150401, "Adjudicator's Shield+1"),
    (150402, "Adjudicator's Shield+2"),
    (150403, "Adjudicator's Shield+3"),
    (150404, "Adjudicator's Shield+4"),
    (150405, "Adjudicator's Shield+5"),
    (150406, "Adjudicator's Shield+1"),
    (150407, "Adjudicator's Shield+2"),
    (150408, "Adjudicator's Shield+3"),
    (150409, "Adjudicator's Shield+4"),
    (150410, "Adjudicator's Shield+5"),
    (150500, "Spiked Shield"),
    (150501, "Spiked Shield+1"),
    (150502, "Spiked Shield+2"),
    (150503, "Spiked Shield+3"),
    (150504, "Spiked Shield+4"),
    (150505, "Spiked Shield+5"),
    (150506, "Spiked Shield+6"),
    (150507, "Spiked Shield+7"),
    (150508, "Spiked Shield+8"),
    (150509, "Spiked Shield+9"),
    (150510, "Spiked Shield+10"),
    (150511, "Spiked Shield+1"),
    (150512, "Spiked Shield+2"),
    (150513, "Spiked Shield+3"),
    (150514, "Spiked Shield+4"),
    (150515, "Spiked Shield+5"),
    (150516, "Sharp Spiked Shield+1"),
    (150517, "Sharp Spiked Shield+2"),
    (150518, "Sharp Spiked Shield+3"),
    (150519, "Sharp Spiked Shield+4"),
    (150520, "Sharp Spiked Shield+5"),
    (150600, "Tower Shield"),
    (150601, "Tower Shield+1"),
    (150602, "Tower Shield+2"),
    (150603, "Tower Shield+3"),
    (150604, "Tower Shield+4"),
    (150605, "Tower Shield+5"),
    (150700, "Dark Silver Shield"),
    (150701, "Dark Silver Shield+1"),
    (150702, "Dark Silver Shield+2"),
    (150703, "Dark Silver Shield+3"),
    (150704, "Dark Silver Shield+4"),
    (150705, "Dark Silver Shield+5"),
    (150800, "Soldier's Shield"),
    (150801, "Soldier's Shield+1"),
    (150802, "Soldier's Shield+2"),
    (150803, "Soldier's Shield+3"),
    (150804, "Soldier's Shield+4"),
    (150805, "Soldier's Shield+5"),
    (150806, "Soldier's Shield+6"),
    (150807, "Soldier's Shield+7"),
    (150808, "Soldier's Shield+8"),
    (150809, "Soldier's Shield+9"),
    (150810, "Soldier's Shield+10"),
    (150811, "Dark Soldier's Shield+1"),
    (150812, "Dark Soldier's Shield+2"),
    (150813, "Dark Soldier's Shield+3"),
    (150814, "Dark Soldier's Shield+4"),
    (150815, "Dark Soldier's Shield+5"),
    (150900, "Knight's Shield"),
    (150901, "Knight's Shield+1"),
    (150902, "Knight's Shield+2"),
    (150903, "Knight's Shield+3"),
    (150904, "Knight's Shield+4"),
    (150905, "Knight's Shield+5"),
    (150906, "Knight's Shield+6"),
    (150907, "Knight's Shield+7"),
    (150908, "Knight's Shield+8"),
    (150909, "Knight's Shield+9"),
    (150910, "Knight's Shield+10"),
    (150911, "Knight's Shield+1"),
    (150912, "Knight's Shield+2"),
    (150913, "Knight's Shield+3"),
    (150914, "Knight's Shield+4"),
    (150915, "Knight's Shield+5"),
    (150921, "Dark Knight's Shield+1"),
    (150922, "Dark Knight's Shield+2"),
    (150923, "Dark Knight's Shield+3"),
    (150924, "Dark Knight's Shield+4"),
    (150925, "Dark Knight's Shield+5"),
    (151000, "Slave's Shield"),
    (151100, "Rune Shield"),
    (151101, "Rune Shield+1"),
    (151102, "Rune Shield+2"),
    (151103, "Rune Shield+3"),
    (151104, "Rune Shield+4"),
    (151105, "Rune Shield+5"),
    (151200, "Large Brushwood Shield"),
    (151201, "Large Brushwood Shield+1"),
    (151202, "Large Brushwood Shield+2"),
    (151203, "Large Brushwood Shield+3"),
    (151204, "Large Brushwood Shield+4"),
    (151205, "Large Brushwood Shield+5"),
    (151300, "Steel Shield"),
    (151301, "Steel Shield+1"),
    (151302, "Steel Shield+2"),
    (151303, "Steel Shield+3"),
    (151304, "Steel Shield+4"),
    (151305, "Steel Shield+5"),
    (151306, "Steel Shield+6"),
    (151307, "Steel Shield+7"),
    (151308, "Steel Shield+8"),
    (151309, "Steel Shield+9"),
    (151310, "Steel Shield+10"),
    (151321, "Dark Steel Shield+1"),
    (151322, "Dark Steel Shield+2"),
    (151323, "Dark Steel Shield+3"),
    (151324, "Dark Steel Shield+4"),
    (151325, "Dark Steel Shield+5"),
    (151400, "Purple Flame Shield"),
    (151401, "Purple Flame Shield+1"),
    (151402, "Purple Flame Shield+2"),
    (151403, "Purple Flame Shield+3"),
    (151404, "Purple Flame Shield+4"),
    (151405, "Purple Flame Shield+5"),
    (151406, "Purple Flame Shield+6"),
    (151407, "Purple Flame Shield+7"),
    (151408, "Purple Flame Shield+8"),
    (151409, "Purple Flame Shield+9"),
    (151410, "Purple Flame Shield+10"),
    (151421, "Dark Purple Flame Shield+1"),
    (151422, "Dark Purple Flame Shield+2"),
    (151423, "Dark Purple Flame Shield+3"),
    (151424, "Dark Purple Flame Shield+4"),
    (151425, "Dark Purple Flame Shield+5"),
    (151500, "Leather Shield"),
    (160000, "Arrow"),
    (160100, "Heavy Arrow"),
    (160200, "Light Arrow"),
    (160400, "Fire Arrow"),
    (160500, "Rotten Arrow"),
    (160600, "Holy Arrow"),
    (160700, "White Arrow"),
    (160800, "Wooden Arrow"),
    (170000, "Bolt"),
    (170100, "Heavy Bolt"),
    (170200, "Black Bolt"),
    (170300, "Wooden Bolt"),
)

def weapon_families():
    """{base id: (name, {infusion name: {upgrade level: id}})}, worked out from the names in WEAPON_LIST:
    "Quality Dagger+3" is the Dagger, infusion Quality, level 3; the plain "Dagger+3" has the infusion "None"."""
    names, out = dict(WEAPON_LIST), {}
    for ident, name in WEAPON_LIST:
        base = ident // 100 * 100
        if base not in names:
            continue
        plain = names[base]
        stem, level = name, 0
        match = re.match(r"^(.*)\+(\d+)$", name)
        if match:
            stem, level = match.group(1), int(match.group(2))
        infusion = stem[:-len(plain)].strip() if stem.endswith(plain) else stem
        infusion = infusion or "None"
        levels = out.setdefault(base, (plain, {}))[1].setdefault(infusion, {})
        if level in levels:                       # the lists repeat a few names: keep them apart
            infusion = "Variant %d" % (ident % 100 // 10)
            levels = out[base][1].setdefault(infusion, {})
        levels[level] = ident
    return out


FAMILIES = weapon_families()

# Armor, rings and goods from the same community lists (item id, name).
ARMOR_LIST = (
    (100000, "Gold Mask"),
    (100100, "Silver Coronet"),
    (100200, "Assassin's Mask"),
    (100300, "Leather Cap"),
    (100400, "Chain Helmet"),
    (100500, "Mirdan Helmet"),
    (100600, "Plate Helmet"),
    (100700, "Fluted Helmet"),
    (100800, "Brushwood Helmet"),
    (100900, "Dark Silver Helmet"),
    (101000, "Gloom Helmet"),
    (101100, "Ancient King's Mask"),
    (101400, "Venerable Sage's Hood"),
    (101800, "Official's Cap"),
    (101900, "Dull Gold Helm"),
    (102000, "Binded Hood"),
    (102100, "Three-Cornered Hat"),
    (180000, "Monk's Head Wrappings"),
    (200000, "Shaman's Clothes"),
    (200100, "Wizard's Clothes"),
    (200200, "Black Leather"),
    (200300, "Leather Armor"),
    (200400, "Chain Mail"),
    (200500, "Mirdan Scale Mail"),
    (200600, "Coat of Plate"),
    (200700, "Fluted Armor"),
    (200800, "Brushwood Armor"),
    (200900, "Dark Silver Armor"),
    (201000, "Gloom Armor"),
    (201100, "Ancient King's Breastplate"),
    (201200, "Saint's Robe"),
    (201400, "Venerable Sage's Robe"),
    (201800, "Rogue's Clothes"),
    (201900, "Dull Gold Armor"),
    (202000, "Binded Cross"),
    (202100, "Old Ragged Robes"),
    (300000, "Shaman's Armbands"),
    (300100, "Wizard's Gloves"),
    (300200, "Black Gloves"),
    (300300, "Leather Gloves"),
    (300400, "Chain Gloves"),
    (300500, "Mirdan Gauntlets"),
    (300600, "Plate Gauntlets"),
    (300700, "Fluted Gauntlets"),
    (300800, "Brushwood Gauntlets"),
    (300900, "Dark Silver Gauntlets"),
    (301000, "Gloom Gauntlets"),
    (301100, "Ancient King's Gauntlets"),
    (301200, "Saint's Gloves"),
    (301400, "Venerable Sage's Gloves"),
    (301700, "Silver Bracelets"),
    (301800, "Rogue's Gloves"),
    (301900, "Dull Gold Gauntlets"),
    (302000, "Binded Gloves"),
    (302100, "Old Ragged Gloves"),
    (400000, "Shaman's Tabi"),
    (400100, "Wizard's Shoes"),
    (400200, "Black Boots"),
    (400300, "Leather Boots"),
    (400400, "Hard Leather Boots"),
    (400500, "Mirdan Leggings"),
    (400600, "Plate Leggings"),
    (400700, "Fluted Leggings"),
    (400800, "Brushwood Leggings"),
    (400900, "Dark Silver Leggings"),
    (401000, "Gloom Leggings"),
    (401100, "Ancient King's Leggings"),
    (401200, "Saint's Boots"),
    (401400, "Venerable Sage's Boots"),
    (401800, "Rogue's Boots"),
    (401900, "Dull Gold Leggings"),
    (402000, "Binded Boots"),
    (402100, "Old Ragged Boots"),
)
RING_LIST = (
    (100, "Ring of Great Strength"),
    (101, "Ring of Herculean Strength"),
    (102, "Clever Rat's Ring"),
    (103, "Dull Rat's Ring"),
    (104, "Eternal Warrior's Ring"),
    (105, "Fragrant Ring"),
    (106, "Regenerator's Ring"),
    (107, "Ring of Flame Resistance"),
    (108, "Ring of Poison Resistance"),
    (109, "Ring of Magical Sharpness"),
    (110, "Ring of Magical Dullness"),
    (111, "Ring of Magical Nature"),
    (112, "Ring of Sincere Prayer"),
    (113, "Cling Ring"),
    (114, "Friend's Ring"),
    (115, "Foe's Ring"),
    (116, "Thief's Ring"),
    (117, "Graverobber's Ring"),
    (118, "Cat's Ring"),
    (119, "Ring of the Accursed"),
    (120, "Ring of Avarice"),
    (121, "Ronin's Ring"),
    (123, "Master's Ring"),
    (124, "Ring of Devout Prayer"),
    (125, "Ring of Gash Resistance"),
    (126, "Ring of Disease Resistance"),
)
GOODS_LIST = (
    (7, "False King Demon's Soul"),
    (8, "Iron Ring of Keys"),
    (9, "Copper Key"),
    (10, "Prison of Hope, 1F Key"),
    (11, "Prison of Hope, 2F Key"),
    (12, "Prison of Hope, 3F Key"),
    (13, "Prison of Hope, 4F Key"),
    (14, "Prison of Hope, Warden's Key"),
    (15, "Lead Demon's Soul"),
    (16, "Iron Demon's Soul"),
    (17, "Silver Demon's Soul"),
    (18, "Swollen Demon's Soul"),
    (19, "Hero Demon's Soul"),
    (20, "Storm Demon's Soul"),
    (21, "Doll Demon's Soul"),
    (22, "Mixed Demon's Soul"),
    (23, "Yellow Demon's Soul"),
    (24, "Wriggling Demon's Soul"),
    (25, "Eroded Demon's Soul"),
    (26, "Pureblood Demon's Soul"),
    (27, "Hard Demon's Soul"),
    (28, "Red Hot Demon's Soul"),
    (29, "Dragon Demon's Soul"),
    (30, "Maiden in Black Demon's Soul"),
    (31, "Grey Demon's Soul"),
    (32, "Small Flame-Scale Demon's Soul"),
    (33, "Large Flame-Scale Demon's Soul"),
    (34, "Colorless Demon's Soul"),
    (35, "Mausoleum Key"),
    (36, "Bloody Iron Key"),
    (37, "Crest of Vinland"),
    (38, "Jade Hair Ornament"),
    (39, "Prison of Hope, 1F Cell Key"),
    (40, "Prison of Hope, 2F W. Cell Key"),
    (41, "Prison of Hope, 3F Cell Key"),
    (42, "Prison of Hope, 4F Cell Key"),
    (43, "Prison of Hope, 2F E. Cell Key"),
    (44, "Prison of Hope, Special Key"),
    (45, "Beast Demon's Soul"),
    (1000, "Crescent Moon Grass"),
    (1001, "Half Moon Grass"),
    (1002, "Late Moon Grass"),
    (1003, "Full Moon Grass"),
    (1004, "New Moon Grass"),
    (1005, "Fresh Spice"),
    (1006, "Old Spice"),
    (1007, "Royal Lotus"),
    (1008, "Widow's Lotus"),
    (1009, "Dark Moon Grass"),
    (1010, "Ed's Grindstone"),
    (1011, "Throwing Knife"),
    (1012, "Kunai"),
    (1013, "Firebomb"),
    (1014, "Soul Remains"),
    (1015, "Turpentine"),
    (1016, "Black Turpentine"),
    (1017, "Sticky White Stuff"),
    (1018, "Brass Telescope"),
    (1020, "Shard of Archstone"),
    (1021, "Stone of Ephemeral Eyes"),
    (1022, "Augite of Guidance"),
    (1023, "Soldier's Lotus"),
    (1024, "Secret Throwing Dagger"),
    (1025, "Unknown Soldier's Soul"),
    (1026, "Unknown Hero's Soul"),
    (1027, "Renowned Soldier's Soul"),
    (1028, "Renowned Hero's Soul"),
    (1029, "Storied Soldier's Soul"),
    (1030, "Storied Hero's Soul"),
    (1031, "Legendary Soldier's Soul"),
    (1032, "Legendary Hero's Soul"),
    (2000, "Shard of Hardstone"),
    (2001, "Large Hardstone Shard"),
    (2002, "Chunk of Hardstone"),
    (2003, "Pure Hardstone"),
    (2004, "Shard of Sharpstone"),
    (2005, "Large Sharpstone Shard"),
    (2006, "Chunk of Sharpstone"),
    (2007, "Pure Sharpstone"),
    (2012, "Shard of Clearstone"),
    (2013, "Chunk of Clearstone"),
    (2014, "Pure Clearstone"),
    (2015, "Shard of Greystone"),
    (2016, "Chunk of Greystone"),
    (2017, "Pure Greystone"),
    (2021, "Shard of Bladestone"),
    (2022, "Chunk of Bladestone"),
    (2023, "Pure Bladestone"),
    (2024, "Shard of Spiderstone"),
    (2025, "Chunk of Spiderstone"),
    (2026, "Pure Spiderstone"),
    (2027, "Shard of Mercurystone"),
    (2028, "Chunk of Mercurystone"),
    (2029, "Pure Mercurystone"),
    (2030, "Shard of Dragonstone"),
    (2031, "Chunk of Dragonstone"),
    (2032, "Pure Dragonstone"),
    (2033, "Shard of Suckerstone"),
    (2034, "Chunk of Suckerstone"),
    (2035, "Pure Suckerstone"),
    (2036, "Shard of Marrowstone"),
    (2037, "Chunk of Marrowstone"),
    (2038, "Pure Marrowstone"),
    (2039, "Shard of Moonlightstone"),
    (2040, "Chunk of Moonlightstone"),
    (2041, "Pure Moonlightstone"),
    (2042, "Shard of Darkmoonstone"),
    (2043, "Chunk of Darkmoonstone"),
    (2044, "Pure Darkmoonstone"),
    (2045, "Shard of Faintstone"),
    (2046, "Chunk of Faintstone"),
    (2047, "Pure Faintstone"),
    (2048, "Shard of Cloudstone"),
    (2049, "Chunk of Cloudstone"),
    (2050, "Pure Cloudstone"),
    (2054, "Shard of Meltstone"),
)

# Full durability of each armor piece. The Cheat Engine table only knows weapons (its ids overlap armor ids,
# which gave wrong values), so these come from the set each piece belongs to.
ARMOR_SET_DURABILITY = (
    ("Gold Mask", 150), ("Silver Coronet", 100), ("Silver Bracelet", 100), ("Assassin's Mask", 300),
    ("Monk's Head", 400), ("Three-Cornered", 300), ("Hard Leather", 300), ("Black ", 350), ("Leather", 400),
    ("Shaman", 300), ("Wizard", 350), ("Chain", 300), ("Mirdan", 200), ("Plate", 300), ("Fluted", 250),
    ("Brushwood", 600), ("Dark Silver", 550), ("Gloom", 450), ("Ancient King", 800), ("Venerable Sage", 500),
    ("Saint", 450), ("Rogue", 150), ("Dull Gold", 550), ("Binded", 300), ("Old Ragged", 300), ("Official", 250),
)


def armor_durability(name):
    for key, value in ARMOR_SET_DURABILITY:
        if key in name:
            return value
    return 300


ARMOR_DURABILITY = dict((ident, armor_durability(name)) for ident, name in ARMOR_LIST)


def goods_category(ident, name=""):
    """Which group of the Items list an item belongs to (my own grouping)."""
    if "Demon's Soul" in name:
        return "Consumable"
    return "Key item" if ident < 100 else "Upgrade material" if ident >= 2000 else "Consumable"


# Spells and miracles do not live in the inventory: the character keeps a list of the ones it has learned.
SPELL_LIST = (
    (1000, "Soul Arrow"), (1001, "Flame Toss"), (1002, "Relief"), (1003, "Enchant Weapon"), (1004, "Curse Weapon"),
    (1005, "Soul Thirst"), (1006, "Poison Cloud"), (1007, "Demon's Prank"), (1008, "Fireball"), (1009, "Ignite"),
    (1010, "Soul Ray"), (1011, "Homing Soul Arrow"), (1012, "Cloak"), (1013, "Protection"), (1014, "Light Weapon"),
    (1015, "Water Veil"), (1016, "Death Cloud"), (1017, "Fire Spray"), (1018, "Soulsucker"), (1019, "Acid Cloud"),
    (1020, "Warding"), (1021, "Firestorm"),
)
MIRACLE_LIST = (
    (2000, "God's Wrath"), (2001, "Anti-Magic Field"), (2002, "Recovery"), (2003, "Second Chance"),
    (2004, "Regeneration"), (2005, "Resurrection"), (2006, "Cure"), (2007, "Hidden Soul"), (2008, "Evacuate"),
    (2009, "Banish"), (2010, "Heal"), (2011, "Antidote"),
)
# The sort value the game gives some spells (from real saves; unknown ones get 0, which lists them first).
SPELL_SORT = {1000: 1, 1015: 3, 1012: 51, 1013: 31, 1020: 32, 1007: 53, 1001: 11, 1017: 12, 1021: 53,
              2010: 8, 2011: 7, 2008: 5, 2004: 5, 2007: 8}


ITEM_GROUPS = ("Weapon", "Arrow / Bolt", "Armor", "Ring", "Consumable", "Key item", "Upgrade material",
               "Spell", "Miracle")


def item_catalogs():
    """{group: {name shown: id}}: a name is shown alone; when two items share one, the group (or the id) is added."""
    groups = {"Weapon": [], "Arrow / Bolt": [], "Armor": list(ARMOR_LIST), "Ring": list(RING_LIST),
              "Consumable": [], "Key item": [], "Upgrade material": [], "Spell": list(SPELL_LIST),
              "Miracle": list(MIRACLE_LIST)}
    for base, (name, _) in sorted(FAMILIES.items(), key=lambda kv: (kv[1][0].lower(), kv[0])):
        groups["Arrow / Bolt" if AMMO_FROM <= base < AMMO_TO else "Weapon"].append((base, name))
    for ident, name in GOODS_LIST:
        groups[goods_category(ident, name)].append((ident, name))
    total = {}
    for pairs in groups.values():
        for _, name in pairs:
            total[name] = total.get(name, 0) + 1
    out = {}
    for group in ITEM_GROUPS:
        out[group] = {}
        for ident, name in groups[group]:
            shown = name if total[name] == 1 else "%s (%s)" % (name, group)
            if shown in out[group]:
                shown = "%s (%d)" % (name, ident)
            out[group][shown] = ident
    return out


WEAPONS = tuple(("%s (%d)" % (name, ident), ident) for ident, name in WEAPON_LIST)
WEAPON = dict(WEAPONS)


# Full durability of each weapon, from the Soulbrandt Cheat Engine table's list (the game's own current
# durability lives in the second table, word 0 of the record the slot points at).
WEAPON_DURABILITY = {
    10000: 200, 10001: 200, 10002: 200, 10003: 200, 10004: 200, 10005: 200, 10006: 200, 10007: 200,
    10008: 200, 10009: 200, 10010: 200, 10011: 200, 10012: 200, 10013: 200, 10014: 200, 10015: 200,
    10021: 200, 10022: 200, 10023: 200, 10024: 200, 10025: 200, 10031: 200, 10032: 200, 10033: 200,
    10034: 200, 10035: 200, 10041: 200, 10042: 200, 10043: 200, 10044: 200, 10045: 200, 10051: 200,
    10052: 200, 10053: 200, 10054: 200, 10055: 200, 10100: 200, 10101: 200, 10102: 200, 10103: 200,
    10104: 200, 10105: 200, 10106: 200, 10107: 200, 10108: 200, 10109: 200, 10110: 200, 10111: 200,
    10112: 200, 10113: 200, 10114: 200, 10115: 200, 10121: 200, 10122: 200, 10123: 200, 10124: 200,
    10125: 200, 10131: 200, 10132: 200, 10133: 200, 10134: 200, 10135: 200, 10141: 200, 10142: 200,
    10143: 200, 10144: 200, 10145: 200, 10151: 200, 10152: 200, 10153: 200, 10154: 200, 10155: 200,
    10200: 200, 10201: 200, 10202: 200, 10203: 200, 10204: 200, 10205: 200, 10206: 200, 10207: 200,
    10208: 200, 10209: 200, 10210: 200, 10211: 200, 10212: 200, 10213: 200, 10214: 200, 10215: 200,
    10221: 200, 10222: 200, 10223: 200, 10224: 200, 10225: 200, 10231: 200, 10232: 200, 10233: 200,
    10234: 200, 10235: 200, 10241: 200, 10242: 200, 10243: 200, 10244: 200, 10245: 200, 10251: 200,
    10252: 200, 10253: 200, 10254: 200, 10255: 200, 10400: 100, 10401: 100, 10402: 100, 10403: 100,
    10404: 100, 10405: 100, 10500: 200, 10501: 200, 10502: 200, 10503: 200, 10504: 200, 10505: 200,
    10600: 120, 10601: 120, 10602: 120, 10603: 120, 10604: 120, 10605: 120, 10700: 100, 10701: 100,
    10702: 100, 10703: 100, 10704: 100, 10705: 100, 10706: 100, 10707: 100, 10708: 100, 10709: 100,
    10710: 100, 10711: 100, 10712: 100, 10713: 100, 10714: 100, 10715: 100, 10731: 100, 10732: 100,
    10733: 100, 10734: 100, 10735: 100, 10741: 100, 10742: 100, 10743: 100, 10744: 100, 10745: 100,
    10751: 100, 10752: 100, 10753: 100, 10754: 100, 10755: 100, 10761: 100, 10762: 100, 10763: 100,
    10764: 100, 10765: 100, 20000: 200, 20001: 200, 20002: 200, 20003: 200, 20004: 200, 20005: 200,
    20006: 200, 20007: 200, 20008: 200, 20009: 200, 20010: 200, 20011: 200, 20012: 200, 20013: 200,
    20014: 200, 20015: 200, 20021: 200, 20022: 200, 20023: 200, 20024: 200, 20025: 200, 20031: 200,
    20032: 200, 20033: 200, 20034: 200, 20035: 200, 20041: 200, 20042: 200, 20043: 200, 20044: 200,
    20045: 200, 20051: 200, 20052: 200, 20053: 200, 20054: 200, 20055: 200, 20100: 150, 20101: 150,
    20102: 150, 20103: 150, 20104: 150, 20105: 150, 20106: 150, 20107: 150, 20108: 150, 20109: 150,
    20110: 150, 20111: 150, 20112: 150, 20113: 150, 20114: 150, 20115: 150, 20121: 150, 20122: 150,
    20123: 150, 20124: 150, 20125: 150, 20131: 150, 20132: 150, 20133: 150, 20134: 150, 20135: 150,
    20141: 150, 20142: 150, 20143: 150, 20144: 150, 20145: 150, 20151: 150, 20152: 150, 20153: 150,
    20154: 150, 20155: 150, 20161: 150, 20162: 150, 20163: 150, 20164: 150, 20165: 150, 20200: 200,
    20201: 200, 20202: 200, 20203: 200, 20204: 200, 20205: 200, 20206: 200, 20207: 200, 20208: 200,
    20209: 200, 20210: 200, 20211: 200, 20212: 200, 20213: 200, 20214: 200, 20215: 200, 20221: 200,
    20222: 200, 20223: 200, 20224: 200, 20225: 200, 20231: 200, 20232: 200, 20233: 200, 20234: 200,
    20235: 200, 20241: 200, 20242: 200, 20243: 200, 20244: 200, 20245: 200, 20251: 200, 20252: 200,
    20253: 200, 20254: 200, 20255: 200, 20300: 150, 20301: 150, 20302: 150, 20303: 150, 20304: 150,
    20305: 150, 20306: 150, 20307: 150, 20308: 150, 20309: 150, 20310: 150, 20311: 150, 20312: 150,
    20313: 150, 20314: 150, 20315: 150, 20321: 150, 20322: 150, 20323: 150, 20324: 150, 20325: 150,
    20331: 150, 20332: 150, 20333: 150, 20334: 150, 20335: 150, 20341: 150, 20342: 150, 20343: 150,
    20344: 150, 20345: 150, 20351: 150, 20352: 150, 20353: 150, 20354: 150, 20355: 150, 20361: 150,
    20362: 150, 20363: 150, 20364: 150, 20365: 150, 20400: 220, 20401: 220, 20402: 220, 20403: 220,
    20404: 220, 20405: 220, 20406: 220, 20407: 220, 20408: 220, 20409: 220, 20410: 220, 20411: 220,
    20412: 220, 20413: 220, 20414: 220, 20415: 220, 20421: 220, 20422: 220, 20423: 220, 20424: 220,
    20425: 220, 20431: 220, 20432: 220, 20433: 220, 20434: 220, 20435: 220, 20441: 220, 20442: 220,
    20443: 220, 20444: 220, 20445: 220, 20451: 220, 20452: 220, 20453: 220, 20454: 220, 20455: 220,
    20500: 220, 20501: 220, 20502: 220, 20503: 220, 20504: 220, 20505: 220, 20506: 220, 20507: 220,
    20508: 220, 20509: 220, 20510: 220, 20511: 220, 20512: 220, 20513: 220, 20514: 220, 20515: 220,
    20521: 220, 20522: 220, 20523: 220, 20524: 220, 20525: 220, 20531: 220, 20532: 220, 20533: 220,
    20534: 220, 20535: 220, 20541: 220, 20542: 220, 20543: 220, 20544: 220, 20545: 220, 20551: 220,
    20552: 220, 20553: 220, 20554: 220, 20555: 220, 20600: 230, 20601: 230, 20602: 230, 20603: 230,
    20604: 230, 20605: 230, 20606: 230, 20607: 230, 20608: 230, 20609: 230, 20610: 230, 20611: 230,
    20612: 230, 20613: 230, 20614: 230, 20615: 230, 20621: 230, 20622: 230, 20623: 230, 20624: 230,
    20625: 230, 20631: 230, 20632: 230, 20633: 230, 20634: 230, 20635: 230, 20641: 230, 20642: 230,
    20643: 230, 20644: 230, 20645: 230, 20651: 230, 20652: 230, 20653: 230, 20654: 230, 20655: 230,
    20700: 600, 20701: 600, 20702: 600, 20703: 600, 20704: 600, 20705: 600, 20800: 80, 20801: 80,
    20802: 80, 20803: 80, 20804: 80, 20805: 80, 20900: 400, 21000: 400, 21100: 10, 21300: 220,
    21301: 220, 21302: 220, 21303: 220, 21304: 220, 21305: 220, 21306: 220, 21307: 220, 21308: 220,
    21309: 220, 21310: 220, 21311: 220, 21312: 220, 21313: 220, 21314: 220, 21315: 220, 21321: 220,
    21322: 220, 21323: 220, 21324: 220, 21325: 220, 21331: 220, 21332: 220, 21333: 220, 21334: 220,
    21335: 220, 21341: 220, 21342: 220, 21343: 220, 21344: 220, 21345: 220, 21351: 220, 21352: 220,
    21353: 220, 21354: 220, 21355: 220, 21400: 11, 21500: 400, 21600: 900, 21601: 900, 21602: 900,
    21603: 900, 21604: 900, 21605: 900, 21700: 400, 21800: 240, 21801: 240, 21802: 240, 21803: 240,
    21804: 240, 21805: 240, 21900: 400, 30000: 150, 30001: 150, 30002: 150, 30003: 150, 30004: 150,
    30005: 150, 30006: 150, 30007: 150, 30008: 150, 30009: 150, 30010: 150, 30011: 150, 30012: 150,
    30013: 150, 30014: 150, 30015: 150, 30021: 150, 30022: 150, 30023: 150, 30024: 150, 30025: 150,
    30031: 150, 30032: 150, 30033: 150, 30034: 150, 30035: 150, 30041: 150, 30042: 150, 30043: 150,
    30044: 150, 30045: 150, 30051: 150, 30052: 150, 30053: 150, 30054: 150, 30055: 150, 30100: 150,
    30101: 150, 30102: 150, 30103: 150, 30104: 150, 30105: 150, 30106: 150, 30107: 150, 30108: 150,
    30109: 150, 30110: 150, 30111: 150, 30112: 150, 30113: 150, 30114: 150, 30115: 150, 30121: 150,
    30122: 150, 30123: 150, 30124: 150, 30125: 150, 30131: 150, 30132: 150, 30133: 150, 30134: 150,
    30135: 150, 30141: 150, 30142: 150, 30143: 150, 30144: 150, 30145: 150, 30151: 150, 30152: 150,
    30153: 150, 30154: 150, 30155: 150, 30200: 400, 30201: 400, 30202: 400, 30203: 400, 30204: 400,
    30205: 400, 30300: 100, 30301: 100, 30302: 100, 30303: 100, 30304: 100, 30305: 100, 30306: 100,
    30307: 100, 30308: 100, 30309: 100, 30310: 100, 30311: 100, 30312: 100, 30313: 100, 30314: 100,
    30315: 100, 30321: 100, 30322: 100, 30323: 100, 30324: 100, 30325: 100, 30331: 100, 30332: 100,
    30333: 100, 30334: 100, 30335: 100, 30341: 100, 30342: 100, 30343: 100, 30344: 100, 30345: 100,
    30351: 100, 30352: 100, 30353: 100, 30354: 100, 30355: 100, 30400: 400, 40000: 120, 40001: 120,
    40002: 120, 40003: 120, 40004: 120, 40005: 120, 40006: 120, 40007: 120, 40008: 120, 40009: 120,
    40010: 120, 40011: 120, 40012: 120, 40013: 120, 40014: 120, 40015: 120, 40021: 120, 40022: 120,
    40023: 120, 40024: 120, 40025: 120, 40031: 120, 40032: 120, 40033: 120, 40034: 120, 40035: 120,
    40041: 120, 40042: 120, 40043: 120, 40044: 120, 40045: 120, 40051: 120, 40052: 120, 40053: 120,
    40054: 120, 40055: 120, 40061: 120, 40062: 120, 40063: 120, 40064: 120, 40065: 120, 40100: 140,
    40101: 140, 40102: 140, 40103: 140, 40104: 140, 40105: 140, 40106: 140, 40107: 140, 40108: 140,
    40109: 140, 40110: 140, 40111: 140, 40112: 140, 40113: 140, 40114: 140, 40115: 140, 40121: 140,
    40122: 140, 40123: 140, 40124: 140, 40125: 140, 40131: 140, 40132: 140, 40133: 140, 40134: 140,
    40135: 140, 40141: 140, 40142: 140, 40143: 140, 40144: 140, 40145: 140, 40151: 140, 40152: 140,
    40153: 140, 40154: 140, 40155: 140, 40161: 140, 40162: 140, 40163: 140, 40164: 140, 40165: 140,
    40200: 100, 40201: 100, 40202: 100, 40203: 100, 40204: 100, 40205: 100, 40206: 100, 40207: 100,
    40208: 100, 40209: 100, 40210: 100, 40211: 100, 40212: 100, 40213: 100, 40214: 100, 40215: 100,
    40221: 100, 40222: 100, 40223: 100, 40224: 100, 40225: 100, 40231: 100, 40232: 100, 40233: 100,
    40234: 100, 40235: 100, 40241: 100, 40242: 100, 40243: 100, 40244: 100, 40245: 100, 40251: 100,
    40252: 100, 40253: 100, 40254: 100, 40255: 100, 40261: 100, 40262: 100, 40263: 100, 40264: 100,
    40265: 100, 40300: 120, 40301: 120, 40302: 120, 40303: 120, 40304: 120, 40305: 120, 40306: 120,
    40307: 120, 40308: 120, 40309: 120, 40310: 120, 40311: 120, 40312: 120, 40313: 120, 40314: 120,
    40315: 120, 40321: 120, 40322: 120, 40323: 120, 40324: 120, 40325: 120, 40331: 120, 40332: 120,
    40333: 120, 40334: 120, 40335: 120, 40341: 120, 40342: 120, 40343: 120, 40344: 120, 40345: 120,
    40351: 120, 40352: 120, 40353: 120, 40354: 120, 40355: 120, 40361: 120, 40362: 120, 40363: 120,
    40364: 120, 40365: 120, 40400: 70, 40401: 70, 40402: 70, 40403: 70, 40404: 70, 40405: 70,
    40406: 70, 40407: 70, 40408: 70, 40409: 70, 40410: 70, 40411: 70, 40412: 70, 40413: 70,
    40414: 70, 40415: 70, 40421: 70, 40422: 70, 40423: 70, 40424: 70, 40425: 70, 40431: 70,
    40432: 70, 40433: 70, 40434: 70, 40435: 70, 40441: 70, 40442: 70, 40443: 70, 40444: 70,
    40445: 70, 40451: 70, 40452: 70, 40453: 70, 40454: 70, 40455: 70, 40461: 70, 40462: 70,
    40463: 70, 40464: 70, 40465: 70, 40500: 70, 40501: 70, 40502: 70, 40503: 70, 40504: 70,
    40505: 70, 40600: 50, 40601: 50, 40602: 50, 40603: 50, 40604: 50, 40605: 50, 40700: 70,
    40701: 70, 40702: 70, 40703: 70, 40704: 70, 40705: 70, 40900: 400, 50000: 220, 50001: 220,
    50002: 220, 50003: 220, 50004: 220, 50005: 220, 50006: 220, 50007: 220, 50008: 220, 50009: 220,
    50010: 220, 50011: 220, 50012: 220, 50013: 220, 50014: 220, 50015: 220, 50021: 220, 50022: 220,
    50023: 220, 50024: 220, 50025: 220, 50031: 220, 50032: 220, 50033: 220, 50034: 220, 50035: 220,
    50041: 220, 50042: 220, 50043: 220, 50044: 220, 50045: 220, 50051: 220, 50052: 220, 50053: 220,
    50054: 220, 50055: 220, 50200: 230, 50201: 230, 50202: 230, 50203: 230, 50204: 230, 50205: 230,
    50206: 230, 50207: 230, 50208: 230, 50209: 230, 50210: 230, 50211: 230, 50212: 230, 50213: 230,
    50214: 230, 50215: 230, 50221: 230, 50222: 230, 50223: 230, 50224: 230, 50225: 230, 50231: 230,
    50232: 230, 50233: 230, 50234: 230, 50235: 230, 50241: 230, 50242: 230, 50243: 230, 50244: 230,
    50245: 230, 50251: 230, 50252: 230, 50253: 230, 50254: 230, 50255: 230, 50300: 200, 50301: 200,
    50302: 200, 50303: 200, 50304: 200, 50305: 200, 50306: 200, 50307: 200, 50308: 200, 50309: 200,
    50310: 200, 50311: 200, 50312: 200, 50313: 200, 50314: 200, 50315: 200, 50321: 200, 50322: 200,
    50323: 200, 50324: 200, 50325: 200, 50331: 200, 50332: 200, 50333: 200, 50334: 200, 50335: 200,
    50341: 200, 50342: 200, 50343: 200, 50344: 200, 50345: 200, 50351: 200, 50352: 200, 50353: 200,
    50354: 200, 50355: 200, 50400: 250, 50401: 250, 50402: 250, 50403: 250, 50404: 250, 50405: 250,
    50406: 250, 50407: 250, 50408: 250, 50409: 250, 50410: 250, 50411: 250, 50412: 250, 50413: 250,
    50414: 250, 50415: 250, 50421: 250, 50422: 250, 50423: 250, 50424: 250, 50425: 250, 50431: 250,
    50432: 250, 50433: 250, 50434: 250, 50435: 250, 50441: 250, 50442: 250, 50443: 250, 50444: 250,
    50445: 250, 50451: 250, 50452: 250, 50453: 250, 50454: 250, 50455: 250, 50500: 400, 60000: 120,
    60100: 250, 60101: 250, 60102: 250, 60103: 250, 60104: 250, 60105: 250, 60111: 250, 60112: 250,
    60113: 250, 60114: 250, 60115: 250, 60121: 250, 60122: 250, 60123: 250, 60124: 250, 60125: 250,
    60126: 250, 60127: 250, 60128: 250, 60129: 250, 60130: 250, 60131: 250, 60132: 250, 60133: 250,
    60134: 250, 60135: 250, 60141: 250, 60142: 250, 60143: 250, 60144: 250, 60145: 250, 60151: 250,
    60152: 250, 60153: 250, 60154: 250, 60155: 250, 60200: 170, 60201: 170, 60202: 170, 60203: 170,
    60204: 170, 60205: 170, 60206: 170, 60207: 170, 60208: 170, 60209: 170, 60210: 170, 60211: 170,
    60212: 170, 60213: 170, 60214: 170, 60215: 170, 60221: 170, 60222: 170, 60223: 170, 60224: 170,
    60225: 170, 60231: 170, 60232: 170, 60233: 170, 60234: 170, 60235: 170, 60241: 170, 60242: 170,
    60243: 170, 60244: 170, 60245: 170, 60251: 170, 60252: 170, 60253: 170, 60254: 170, 60255: 170,
    60300: 210, 60301: 210, 60302: 210, 60303: 210, 60304: 210, 60305: 210, 60311: 210, 60312: 210,
    60313: 210, 60314: 210, 60315: 210, 60321: 210, 60322: 210, 60323: 210, 60324: 210, 60325: 210,
    60326: 210, 60327: 210, 60328: 210, 60329: 210, 60330: 210, 60331: 210, 60332: 210, 60333: 210,
    60334: 210, 60335: 210, 60341: 210, 60342: 210, 60343: 210, 60344: 210, 60345: 210, 60351: 210,
    60352: 210, 60353: 210, 60354: 210, 60355: 210, 60400: 140, 60500: 950, 60501: 950, 60502: 950,
    60503: 950, 60504: 950, 60505: 950, 60600: 300, 60601: 300, 60602: 300, 60603: 300, 60604: 300,
    60605: 300, 60606: 300, 60607: 300, 60608: 300, 60609: 300, 60610: 300, 60611: 300, 60612: 300,
    60613: 300, 60614: 300, 60615: 300, 60621: 300, 60622: 300, 60623: 300, 60624: 300, 60625: 300,
    60631: 300, 60632: 300, 60633: 300, 60634: 300, 60635: 300, 60641: 300, 60642: 300, 60643: 300,
    60644: 300, 60645: 300, 60651: 300, 60652: 300, 60653: 300, 60654: 300, 60655: 300, 60700: 400,
    70000: 180, 70001: 180, 70002: 180, 70003: 180, 70004: 180, 70005: 180, 70006: 180, 70007: 180,
    70008: 180, 70009: 180, 70010: 180, 70011: 180, 70012: 180, 70013: 180, 70014: 180, 70015: 180,
    70021: 180, 70022: 180, 70023: 180, 70024: 180, 70025: 180, 70031: 180, 70032: 180, 70033: 180,
    70034: 180, 70035: 180, 70041: 180, 70042: 180, 70043: 180, 70044: 180, 70045: 180, 70051: 180,
    70052: 180, 70053: 180, 70054: 180, 70055: 180, 70100: 160, 70101: 160, 70102: 160, 70103: 160,
    70104: 160, 70105: 160, 70106: 160, 70107: 160, 70108: 160, 70109: 160, 70110: 160, 70111: 160,
    70112: 160, 70113: 160, 70114: 160, 70115: 160, 70121: 160, 70122: 160, 70123: 160, 70124: 160,
    70125: 160, 70131: 160, 70132: 160, 70133: 160, 70134: 160, 70135: 160, 70141: 160, 70142: 160,
    70143: 160, 70144: 160, 70145: 160, 70151: 160, 70152: 160, 70153: 160, 70154: 160, 70155: 160,
    70300: 800, 70301: 800, 70302: 800, 70303: 800, 70304: 800, 70305: 800, 70400: 400, 80000: 130,
    80001: 130, 80002: 130, 80003: 130, 80004: 130, 80005: 130, 80006: 130, 80007: 130, 80008: 130,
    80009: 130, 80010: 130, 80011: 130, 80012: 130, 80013: 130, 80014: 130, 80015: 130, 80021: 130,
    80022: 130, 80023: 130, 80024: 130, 80025: 130, 80041: 130, 80042: 130, 80043: 130, 80044: 130,
    80045: 130, 80051: 130, 80052: 130, 80053: 130, 80054: 130, 80055: 130, 80061: 130, 80062: 130,
    80063: 130, 80064: 130, 80065: 130, 80100: 200, 80101: 200, 80102: 200, 80103: 200, 80104: 200,
    80105: 200, 80106: 200, 80107: 200, 80108: 200, 80109: 200, 80110: 200, 80111: 200, 80112: 200,
    80113: 200, 80114: 200, 80115: 200, 80131: 200, 80132: 200, 80133: 200, 80134: 200, 80135: 200,
    80141: 200, 80142: 200, 80143: 200, 80144: 200, 80145: 200, 80151: 200, 80152: 200, 80153: 200,
    80154: 200, 80155: 200, 80161: 200, 80162: 200, 80163: 200, 80164: 200, 80165: 200, 80200: 200,
    80201: 200, 80202: 200, 80203: 200, 80204: 200, 80205: 200, 80206: 200, 80207: 200, 80208: 200,
    80209: 200, 80210: 200, 80211: 200, 80212: 200, 80213: 200, 80214: 200, 80215: 200, 80231: 200,
    80232: 200, 80233: 200, 80234: 200, 80235: 200, 80241: 200, 80242: 200, 80243: 200, 80244: 200,
    80245: 200, 80251: 200, 80252: 200, 80253: 200, 80254: 200, 80255: 200, 80261: 200, 80262: 200,
    80263: 200, 80264: 200, 80265: 200, 80300: 250, 80301: 250, 80302: 250, 80303: 250, 80304: 250,
    80305: 250, 90000: 30, 90100: 40, 90200: 400, 90400: 300, 90500: 150, 100000: 300, 100001: 300,
    100002: 300, 100003: 300, 100004: 300, 100005: 300, 100011: 300, 100012: 300, 100013: 300, 100014: 300,
    100015: 300, 100021: 300, 100022: 300, 100023: 300, 100024: 300, 100025: 300, 100026: 300, 100027: 300,
    100028: 300, 100029: 300, 100030: 300, 100031: 300, 100032: 300, 100033: 300, 100034: 300, 100035: 300,
    100041: 300, 100042: 300, 100043: 300, 100044: 300, 100045: 300, 100051: 300, 100052: 300, 100053: 300,
    100054: 300, 100055: 300, 100100: 130, 100101: 130, 100102: 130, 100103: 130, 100104: 130, 100105: 130,
    100106: 130, 100107: 130, 100108: 130, 100109: 130, 100110: 130, 100111: 130, 100112: 130, 100113: 130,
    100114: 130, 100115: 130, 100121: 130, 100122: 130, 100123: 130, 100124: 130, 100125: 130, 100141: 130,
    100142: 130, 100143: 130, 100144: 130, 100145: 130, 100151: 130, 100152: 130, 100153: 130, 100154: 130,
    100155: 130, 100161: 130, 100162: 130, 100163: 130, 100164: 130, 100165: 130, 100200: 727, 100201: 727,
    100202: 727, 100203: 727, 100204: 727, 100205: 727, 100300: 400, 100400: 300, 100500: 200, 100600: 300,
    100700: 250, 100800: 600, 100900: 550, 101000: 450, 101100: 800, 101400: 500, 101800: 50, 101900: 550,
    102000: 300, 102100: 300, 130000: 100, 130001: 100, 130002: 100, 130003: 100, 130004: 100, 130005: 100,
    130006: 100, 130007: 100, 130008: 100, 130009: 100, 130010: 100, 130021: 100, 130022: 100, 130023: 100,
    130024: 100, 130025: 100, 130031: 100, 130032: 100, 130033: 100, 130034: 100, 130035: 100, 130100: 100,
    130101: 100, 130102: 100, 130103: 100, 130104: 100, 130105: 100, 130106: 100, 130107: 100, 130108: 100,
    130109: 100, 130110: 100, 130121: 100, 130122: 100, 130123: 100, 130124: 100, 130125: 100, 130131: 100,
    130132: 100, 130133: 100, 130134: 100, 130135: 100, 130200: 100, 130201: 100, 130202: 100, 130203: 100,
    130204: 100, 130205: 100, 130206: 100, 130207: 100, 130208: 100, 130209: 100, 130210: 100, 130221: 100,
    130222: 100, 130223: 100, 130224: 100, 130225: 100, 130231: 100, 130232: 100, 130233: 100, 130234: 100,
    130235: 100, 130300: 100, 130301: 100, 130302: 100, 130303: 100, 130304: 100, 130305: 100, 130306: 100,
    130307: 100, 130308: 100, 130309: 100, 130310: 100, 130321: 100, 130322: 100, 130323: 100, 130324: 100,
    130325: 100, 130331: 100, 130332: 100, 130333: 100, 130334: 100, 130335: 100, 130400: 300, 130401: 300,
    130402: 300, 130403: 300, 130404: 300, 130405: 300, 130500: 400, 140000: 150, 140100: 150, 140200: 150,
    150000: 200, 150001: 200, 150002: 200, 150003: 200, 150004: 200, 150005: 200, 150006: 200, 150007: 200,
    150008: 200, 150009: 200, 150010: 200, 150021: 200, 150022: 200, 150023: 200, 150024: 200, 150025: 200,
    150100: 110, 150200: 220, 150201: 220, 150202: 220, 150203: 220, 150204: 220, 150205: 220, 150206: 220,
    150207: 220, 150208: 220, 150209: 220, 150210: 220, 150221: 220, 150222: 220, 150223: 220, 150224: 220,
    150225: 220, 150300: 200, 150301: 200, 150302: 200, 150303: 200, 150304: 200, 150305: 200, 150306: 200,
    150307: 200, 150308: 200, 150309: 200, 150310: 200, 150321: 200, 150322: 200, 150323: 200, 150324: 200,
    150325: 200, 150400: 150, 150401: 150, 150402: 150, 150403: 150, 150404: 150, 150405: 150, 150500: 120,
    150501: 120, 150502: 120, 150503: 120, 150504: 120, 150505: 120, 150506: 120, 150507: 120, 150508: 120,
    150509: 120, 150510: 120, 150521: 120, 150522: 120, 150523: 120, 150524: 120, 150525: 120, 150600: 600,
    150601: 600, 150602: 600, 150603: 600, 150604: 600, 150605: 600, 150700: 450, 150701: 450, 150702: 450,
    150703: 450, 150704: 450, 150705: 450, 150800: 190, 150801: 190, 150802: 190, 150803: 190, 150804: 190,
    150805: 190, 150806: 190, 150807: 190, 150808: 190, 150809: 190, 150810: 190, 150821: 190, 150822: 190,
    150823: 190, 150824: 190, 150825: 190, 150900: 300, 150901: 300, 150902: 300, 150903: 300, 150904: 300,
    150905: 300, 150906: 300, 150907: 300, 150908: 300, 150909: 300, 150910: 300, 150921: 300, 150922: 300,
    150923: 300, 150924: 300, 150925: 300, 151000: 33, 151100: 80, 151101: 80, 151102: 80, 151103: 80,
    151104: 80, 151105: 80, 151200: 600, 151201: 600, 151202: 600, 151203: 600, 151204: 600, 151205: 600,
    151300: 300, 151301: 300, 151302: 300, 151303: 300, 151304: 300, 151305: 300, 151306: 300, 151307: 300,
    151308: 300, 151309: 300, 151310: 300, 151321: 300, 151322: 300, 151323: 300, 151324: 300, 151325: 300,
    151400: 170, 151401: 170, 151402: 170, 151403: 170, 151404: 170, 151405: 170, 151406: 170, 151407: 170,
    151408: 170, 151409: 170, 151410: 170, 151421: 170, 151422: 170, 151423: 170, 151424: 170, 151425: 170,
    151500: 160, 200000: 300, 200100: 350, 200200: 350, 200300: 400, 200400: 300, 200500: 200, 200600: 300,
    200700: 250, 200800: 600, 200900: 550, 201000: 450, 201100: 800, 201200: 450, 201400: 500, 201800: 150,
    201900: 550, 202000: 300, 202100: 300, 300000: 300, 300100: 350, 300200: 300, 300300: 400, 300400: 300,
    300500: 200, 300600: 300, 300700: 250, 300800: 600, 300900: 550, 301000: 450, 301100: 800, 301200: 450,
    301400: 500, 301700: 100, 301800: 150, 301900: 550, 302000: 300, 302100: 300, 400000: 300, 400100: 350,
    400200: 350, 400300: 450, 400400: 300, 400500: 200, 400600: 300, 400700: 250, 400800: 600, 400900: 550,
    401000: 450, 401100: 800, 401200: 450, 401400: 500, 401800: 150, 401900: 550, 402000: 300, 402100: 300
}


MAX_COPIES, MAX_AMMO, AMMO_FROM, AMMO_TO = 50, 999, 160000, 180000


def inventory_slots(mem):
    """(list header words, [(slot number, type, id, quantity, variation, sort word, in use)])"""
    data = mem.words(GAME_DATA, 1)[0]
    if not pointer_ok(data):
        raise CheatError("game not ready")
    person = mem.words(data + PERSON, 1)[0]
    if not pointer_ok(person):
        raise CheatError("game not ready")
    head = person + INV_AT + INV_LIST
    count, slots, array, free, last = mem.words(head + 8, 5)
    if not pointer_ok(array) or not 0 < slots <= 4096:
        raise CheatError("inventory not found (slots %d, address %08X)" % (slots, array))
    raw = mem.read(array, slots * SLOT_SIZE)
    rows = []
    for n in range(slots):
        chunk = raw[n * SLOT_SIZE:(n + 1) * SLOT_SIZE]
        kind, ident, quantity, variation, sort = (int.from_bytes(chunk[i:i + 4], "big") for i in range(0, 20, 4))
        rows.append((n, kind, ident, quantity, variation, sort, chunk[20], chunk[20:32].hex()))
    return (count, slots, array, free, last), rows


def variation_table(mem, person):
    """The game's second table (inventory +252): one 8-byte record per item, handed out by index.
    Returns (capacity, count, address, raw records)."""
    cap, count, array = mem.words(person + INV_AT + VAR_TABLE + 8, 3)
    if not pointer_ok(array) or not 0 < cap <= 4096:
        raise CheatError("inventory not found (table %08X, size %d)" % (array, cap))
    return cap, count, array, mem.read(array, cap * 8)


SPELL_SLOTS = ((10, 1), (14, 2), (18, 3), (24, 4), (30, 5), (40, 6))      # Intelligence -> spell slots
MIRACLE_SLOTS = ((10, 1), (16, 2), (24, 3), (36, 4))                    # Faith -> miracle slots


def slots_for(stat, table):
    """The slots a stat gives, from the game's thresholds (wiki: demonssouls.com Spells - Magic and Miracles)."""
    return max([slots for need, slots in table if stat >= need] or [0])


LOCK_CONTROLLER = 0x01B40D68     # holds a pointer to the lock-on controller object


def floats_at(mem, address, count):
    raw = mem.read(address, 4 * count)
    return struct.unpack(">%df" % count, raw)


# Candidates for poise and status build-up on the character (from the target snapshots); the window shows them
# live so that you can see which one moves when you hit, poison or bleed the enemy.
# Poison resistance: starts full and each poisoned hit takes some off; the enemy is poisoned at 0. It is at 0x3E8
# (500 on the Flamelurker, 75 on a mob, 999 when immune). Plague is at 0x490: Baby's Nail hits took 12 to 16 off it
# (42 -> 27, 28 -> 16) and the plague effect came when it went below 0 (10 -> -5).
METERS = {"Bleed": 0x3F0, "Poison": 0x3E8, "Plague": 0x3EC}      # bleed sits after plague (seen falling ~20 per Crescent Falchion hit)
IMMUNE = 999
# Poise. Each hit adds the HP it took to a count; when the count reaches the enemy's limit, the enemy staggers and the
# count starts again at 0. When the timer runs out, some of the count is taken off and the timer starts again.
# The game's file has only three kinds of enemy (NpcParam, 394 rows, read 2026-12-27): 364 with limit 0, 21 with 999
# that lose 100 of the count every 0.1 s, and the 9 Mind Flayers, with 80 that never comes back. So it is a line of
# text and not a bar.
POISE_TIMER, POISE_COUNT = 0x2F0, 0x2F4
POISE_ROW = 0x6C                # in the character's table of functions: the one that finds its parameters
POISE_HOLDERS = {0x002BE568: 0x4A0, 0x002CEFB8: 0x668}      # that function -> where it looks in the character
POISE_LIMIT = 0xAC              # in the parameters
POISE_GIANT = 999               # the limit of enemies that ordinary hits never stagger
TARGET_STATUS = {1007: "Poisoned", 1009: "Plagued", 3020: "Poisoned", 6135: "Plagued", 6001: "Bleeding"}      # 3020: the kunai poison on some enemies, not yet confirmed       # effect ids seen on a target; more once bleed, curse and plague are seen
STATUS_COLOURS = {"Poisoned": "#3cb043", "Plagued": "#a455d6", "Bleeding": "#b03030"}
BAR_WIDTH = 200
BAR_COLOURS = {"HP": "#ff2d2d", "Bleed": "#8e2a2a", "Poison": "#3cb043", "Plague": "#a455d6"}
TARGET_BARS = ("HP", "Poise", "Bleed", "Poison", "Plague")


class Target:
    """The enemy you are locked on to: the game aims the camera at a point just above it, so the
    target is the character nearest that point."""

    def __init__(self, mem, require_offline):
        self.mem, self.require_offline = mem, require_offline
        self.want = {"freeze": False}
        self.frozen = set()           # characters whose AI we switched off
        self.top = {}                 # the highest poison resistance seen on each character

    def toggle(self, table, key, name):
        table[key] = not table[key]
        return "%s %s" % (name, "ON" if table[key] else "OFF")

    def find(self):
        """The locked-on character, or None."""
        controller = self.mem.words(LOCK_CONTROLLER, 1)[0]
        if not pointer_ok(controller):
            return None
        if self.mem.read(controller + 4112, 1)[0] == 0:       # not locked on
            return None
        camera = self.mem.words(controller + 4116, 1)[0]
        if not pointer_ok(camera):
            return None
        aim = floats_at(self.mem, camera + 128, 3)
        player, found = characters(self.mem)
        best = None
        for c in found:
            if c == player:
                continue
            try:
                here = floats_at(self.mem, body(self.mem, c) + 0x10, 3)
            except (CheatError, OSError):
                continue
            d = sum((a - b) ** 2 for a, b in zip(here, aim)) ** 0.5
            if best is None or d < best[0]:
                best = (d, c)
        return best[1] if best and best[0] < 4.0 else None

    def read(self):
        """What the window shows about the target, or None."""
        c = self.find()
        if c is None:
            return None
        hp, max_hp = self.mem.words(c + HP, 2)
        ai = None
        motion = self.mem.words(c + MOTION, 1)[0]
        if pointer_ok(motion):
            ai = bool(self.mem.words(motion + AI_AT, 1)[0] >> 24 & AI_BIT)
        return {"character": c, "hp": hp, "max_hp": max_hp, "ai": ai, "frozen": c in self.frozen,
                "bars": dict([("HP", (hp, max_hp)), ("Poise", self.poise(c))] + [(n, self.meter(c, n)) for n in METERS]),
                "effects": self.effect_list(c)}

    def learn(self):
        """Note every enemy's resistance meters while the window is open, so the full value is known
        before the first hit and not only from the moment you lock on."""
        player, found = characters(self.mem)
        for key in [k for k in self.top if k[0] not in found]:
            del self.top[key]                       # gone from the area: its address may be reused
        for c in found:
            if c == player or all((c, name) in self.top for name in METERS):
                continue                            # already known: nothing to read
            first = min(METERS.values())
            words = self.mem.words(c + first, (max(METERS.values()) - first) // 4 + 1)      # they sit side by side
            for name, at in METERS.items():
                value = words[(at - first) // 4]
                if value <= 100000 and (c, name) not in self.top:
                    self.top[(c, name)] = value

    def meter(self, c, name):
        """(value, top) of a resistance meter, the value never below 0."""
        at = METERS[name]
        value = self.mem.words(c + at, 1)[0]
        value = 0 if value > 100000 else value          # negative numbers: it already took
        top = self.top[(c, name)] = max(self.top.get((c, name), value), value)
        return value, top

    def poise(self, c):
        """(what is left before it staggers, its limit). A limit of 0: every hit staggers it. None: nothing does."""
        if self.mem.words(c + FLAGS_LOW, 1)[0] & NO_STAGGER:        # a scripted moment
            return None, None
        try:
            find = self.mem.words(self.mem.words(self.mem.words(c, 1)[0] + POISE_ROW, 1)[0], 1)[0]
            holder = self.mem.words(c + POISE_HOLDERS[find], 1)[0] if find in POISE_HOLDERS else 0
            row = self.mem.words(holder + 4, 1)[0] if pointer_ok(holder) else 0
            limit = signed(self.mem.words(row + POISE_LIMIT, 1)[0]) if pointer_ok(row) else 0
        except (CheatError, OSError):
            limit = 0
        if limit <= 0:
            return 0, 0
        count = signed(self.mem.words(c + POISE_COUNT, 1)[0])       # goes a little below 0 while it recovers
        return max(0, min(limit, limit - count)), limit

    def effect_list(self, c):
        """The special effects on the target: [(id, state, counter)]; poison and the like show up here."""
        try:
            # an enemy collects many short effects; poison and bleed can sit far down the list
            return [(w[EFFECT_ID // 4], w[EFFECT_STATE // 4], w[5]) for _, w in effects(self.mem, c, 400)]
        except (CheatError, OSError):
            return []

    def kill(self):
        self.require_offline()
        c = self.find()
        if c is None:
            raise CheatError("not locked on to anything")
        self.mem.poke(c + HP, 0)
        return "Target killed"

    def set_hp(self, value):
        self.require_offline()
        c = self.find()
        if c is None:
            raise CheatError("not locked on to anything")
        max_hp = self.mem.words(c + HP + 4, 1)[0]
        value = max(0, min(int(value), max_hp))
        self.mem.poke(c + HP, value)
        return "Target HP set to %d/%d" % (value, max_hp)

    def set_hp_percent(self, percent):
        self.require_offline()
        c = self.find()
        if c is None:
            raise CheatError("not locked on to anything")
        max_hp = self.mem.words(c + HP + 4, 1)[0]
        value = max_hp * percent // 100
        self.mem.poke(c + HP, value)
        return "Target HP set to %d%% (%d/%d)" % (percent, value, max_hp)

    def _ai(self, c, on):
        motion = self.mem.words(c + MOTION, 1)[0]
        if not pointer_ok(motion):
            return
        ai = self.mem.words(motion + AI_AT, 1)[0] >> 24
        if on and not ai & AI_BIT:
            self.mem.poke_byte(motion + AI_AT, ai | AI_BIT)
        elif not on and ai & AI_BIT:
            self.mem.poke_byte(motion + AI_AT, ai & ~AI_BIT)

    def update(self):
        """Freeze: every enemy you lock on to while this is on stops attacking and moving (its AI is
        off) and stays that way until you switch freeze off."""
        player, found = characters(self.mem)
        self.frozen = {c for c in self.frozen if c in found}
        if self.want["freeze"]:
            c = self.find()
            if c is not None:
                self.frozen.add(c)
            for c in self.frozen:
                self._ai(c, False)
        else:
            for c in self.frozen:
                self._ai(c, True)
            self.frozen = set()

    def off(self):
        self.want["freeze"] = False
        try:
            player, found = characters(self.mem)
        except CheatError:
            self.frozen = set()
            raise
        for c in self.frozen:
            if c in found:
                self._ai(c, True)
        self.frozen = set()


KIND_WEAPON, KIND_ARMOR, KIND_RING, KIND_GOODS = 0, 0x10000000, 0x20000000, 0x40000000
KIND_IDS = {KIND_WEAPON: (10000, 180000), KIND_ARMOR: (100000, 490400), KIND_RING: (100, 127),
            KIND_GOODS: (1, 2100)}
MAX_GOODS = 99
KIND_SPELL = "spell"                              # not an inventory type: the learned-spells list
KIND_NAMES = (("Weapon", KIND_WEAPON), ("Arrow / Bolt", KIND_WEAPON), ("Armor", KIND_ARMOR), ("Ring", KIND_RING),
              ("Consumable", KIND_GOODS), ("Key item", KIND_GOODS), ("Upgrade material", KIND_GOODS),
              ("Spell", KIND_SPELL), ("Miracle", KIND_SPELL))
FAMILY_TYPES = ("Weapon", "Arrow / Bolt")       # the types that have infusions and upgrade levels


def add_weapon(mem, require_offline, item_id, count=1, kind=KIND_WEAPON):
    """Put an item in the inventory the way the game's own insert routine does (seen working in game
    for weapons). Arrows, bolts and goods stack; weapons, armor and rings take a slot each."""
    require_offline()
    if not in_level(mem):
        raise CheatError("only in the game")
    low, high = KIND_IDS.get(kind, (0, 0))
    if not low <= item_id < high:
        raise CheatError("this kind of item has ids from %d to %d" % (low, high - 1))
    stacks = kind == KIND_GOODS or (kind == KIND_WEAPON and AMMO_FROM <= item_id < AMMO_TO)
    limit = (MAX_GOODS if kind == KIND_GOODS else MAX_AMMO) if stacks else MAX_COPIES
    if not 1 <= count <= limit:
        raise CheatError("the amount goes from 1 to %d for this item" % limit)
    if stacks:
        stack = next((r for r in inventory_slots(mem)[1] if r[6] == 1 and r[1] == kind and r[2] == item_id), None)
        if stack:
            array = inventory_slots(mem)[0][2]
            total = min(limit, stack[3] + count)
            mem.poke(array + stack[0] * SLOT_SIZE + 8, total)
            return "%d now in the inventory" % total
        return add_one(mem, item_id, count, kind)
    done = []
    for _ in range(count):
        done.append(add_one(mem, item_id, 1, kind))
    return done[0] if count == 1 else "Added %d (last in slot %s)" % (count, done[-1].split("slot ")[-1].rstrip(")"))


SPELL_COUNT_AT = 0x1410C     # where the Cheat Engine table says the list is (it was not there in this game)
SPELL_MAX = 64
SPELL_CHUNK = 0x1000


def spell_ids_ok(ident):
    return 1000 <= ident <= 1021 or 2000 <= ident <= 2011


def spell_window(mem, low, size):
    """The words of [low, low + size) that can be read (None where they cannot)."""
    words = []
    for at in range(low, low + size, SPELL_CHUNK):
        try:
            chunk = mem.read(at, SPELL_CHUNK)
            words.extend(int.from_bytes(chunk[i:i + 4], "big") for i in range(0, SPELL_CHUNK, 4))
        except (CheatError, OSError):
            words.extend([None] * (SPELL_CHUNK // 4))
    return words


def spell_candidates(mem, low, size):
    """Every place in the window with a count (1..64) followed by that many valid 16-byte spell records
    {status 0-3, id, sort, 0}: the character's list of learned spells."""
    words = spell_window(mem, low, size)
    found = []
    for i in range(len(words) - 1 - 4 * SPELL_MAX):
        count = words[i]
        if count is None or not 1 <= count <= SPELL_MAX:
            continue
        for k in range(count):
            status, ident, sort, zero = words[i + 1 + 4 * k:i + 5 + 4 * k]
            if None in (status, ident, sort, zero) or status > 3 or not spell_ids_ok(ident) or zero or sort > 0xFFFF:
                break
        else:
            found.append((low + 4 * i, count))
    return found


def spell_list(mem):
    """(address of the count, [(status, id, sort, 0), ...]) of the character's learned spells. The list is looked
    for around the inventory (the game's layout is not the save file's); it can only be found when at least
    one spell or miracle is already known."""
    head = inventory_slots(mem)[0]
    array = head[2]
    person = mem.words(mem.words(GAME_DATA, 1)[0] + PERSON, 1)[0]
    found = []
    for low, size in ((array - 0x10000, 0x30000), (person, 0x20000)):
        found += [c for c in spell_candidates(mem, low & ~3, size) if c not in found]
    if not found:
        at = array + SPELL_COUNT_AT
        try:
            log("spell list not found; words around %08X: %s" % (at, " ".join("%08X" % w for w in mem.words(at - 16, 12))))
        except (CheatError, OSError):
            pass
        raise CheatError("no spell list found: learn one spell or miracle in the game first, then try again")
    at, count = max(found, key=lambda c: (c[1], -abs(c[0] - (array + SPELL_COUNT_AT))))
    log("spell list at %08X, %d records (candidates %s)" % (at, count, ", ".join("%08X/%d" % c for c in found)))
    return at, [tuple(mem.words(at + 4 + 16 * i, 4)) for i in range(count)]


def learn_spell(mem, require_offline, spell_id):
    """Learn a spell or miracle: status 2 (learned). Memorize it on the Menus tab."""
    require_offline()
    if not in_level(mem):
        raise CheatError("only in the game")
    if not spell_ids_ok(spell_id):
        raise CheatError("not a spell or miracle id")
    at, records = spell_list(mem)
    for i, (status, ident, _, _) in enumerate(records):
        if ident == spell_id:
            if status >= 2:
                return "You already have it"
            log("learn spell %d: record %d status %d -> 2" % (spell_id, i, status))
            mem.poke(at + 4 + 16 * i, 2)
            return "Learned"
    if len(records) >= SPELL_MAX:
        raise CheatError("the spell list is full")
    base = at + 4 + 16 * len(records)
    if any(mem.words(base, 4)):
        raise CheatError("no room after the last spell in the list")
    log("learn spell %d: new record %d" % (spell_id, len(records)))
    for offset, value in ((0, 2), (4, spell_id), (8, SPELL_SORT.get(spell_id, 0)), (12, 0)):
        mem.poke(base + offset, value)
    mem.poke(at, len(records) + 1)
    return "Learned"


EMPTY = 0xFFFFFFFF


def add_one(mem, item_id, quantity, kind=KIND_WEAPON):
    head, rows = inventory_slots(mem)
    count, slots, array, tail, last = head
    person = mem.words(mem.words(GAME_DATA, 1)[0] + PERSON, 1)[0]
    cap, used, table, raw = variation_table(mem, person)
    if used != count:
        raise CheatError("the inventory looks different than expected (%d items, %d records): nothing written"
                         % (count, used))
    slot = next((r[0] for r in rows if r[6] == 0 and r[4] == 0xFFFFFFFF), None)
    record = next((i for i in range(cap) if raw[8 * i:8 * i + 4] == b"\xff\xff\xff\xff"), None)
    if slot is None or record is None:
        raise CheatError("the inventory is full")
    base = array + slot * SLOT_SIZE
    list_at = person + INV_AT + INV_LIST
    log("add item %08X %d x%d: slot %d, record %d, items %d -> %d" % (kind, item_id, quantity, slot, record, count, count + 1))
    worn = kind in (KIND_WEAPON, KIND_ARMOR)
    mem.poke(table + 8 * record, (ARMOR_DURABILITY.get(item_id, 300) if kind == KIND_ARMOR else WEAPON_DURABILITY.get(item_id, 200)) if worn else 0)   # word 0: durability, full
    mem.poke(table + 8 * record + 4, 0)
    mem.poke(person + INV_AT + VAR_TABLE + 12, used + 1)
    mem.poke(base, kind)                             # the kind: weapon, armor, ring or goods
    mem.poke(base + 4, item_id)
    mem.poke(base + 8, quantity)
    mem.poke(base + 12, record)                      # the variation index
    near = min((r for r in rows if r[6] == 1 and r[1] == kind and r[2] != item_id), default=None,
               key=lambda r: abs(r[2] - item_id))
    mem.poke(base + 16, ((near[5] >> 16) << 16 if near else 0) | record)   # sort word: a near weapon's key
    mem.poke_byte(base + 20, 1)                      # in use, last: the slot only counts from here
    if tail < slot or tail == 0xFFFFFFFF:
        mem.poke(list_at + 20, slot)
    mem.poke(list_at + 24, slot)
    mem.poke(list_at + 8, count + 1)
    new = inventory_slots(mem)[1][slot]
    if new[1:5] != (kind, item_id, quantity, record) or new[6] != 1:
        raise CheatError("the slot does not read back as written: %s" % (new,))
    return "Added to the inventory (slot %d)" % slot




# ---------------------------------------------------------------- weapon wear, status ailments

# In the saved character, for each equipment slot (0 left hand 1, 1 right hand 1, 2 left hand 2, 3 right hand 2):
# the item's place in the inventory list, then its id. After them, which of its two slots each hand uses (0 or 1).
EQUIP_PLACE, EQUIP_ID, HAND_IN_USE = 0x148, 0x1A8, {"left": 0x1A0, "right": 0x1A4}
HAND_SLOTS = 4
BARE_HANDS = 100300
WEAPONS_AT = 0x0C               # in the parameter tables: the weapons (EquipParamWeapon)
WEAPON_MAX_AT = 0x2A            # in a weapon's row: its full durability (16 bits)


class Durability:
    """The wear of the weapons and shields in your hands. The inventory keeps two words for each: its durability (0:
    broken) and the wear counted so far. A hit adds 1 or 2 to the second, and each time it gets to 10 the first goes
    down by 1. So putting the second back to 0 many times a second is enough for a weapon never to wear out."""

    def __init__(self, mem, require_offline):
        self.mem, self.require_offline = mem, require_offline
        self.want, self.keep = False, {}

    def toggle(self):
        self.want, self.keep = not self.want, {}
        return "Infinite durability %s" % ("ON" if self.want else "OFF")

    def off(self):
        self.want, self.keep = False, {}

    def _person(self):
        data = self.mem.words(GAME_DATA, 1)[0]
        person = self.mem.words(data + PERSON, 1)[0] if pointer_ok(data) else 0
        if not pointer_ok(person):
            raise CheatError("game not ready")
        return person

    def held(self, person):
        """{slot: (item id, address of its two words)} for the hand slots with a weapon or shield in them."""
        places = self.mem.words(person + EQUIP_PLACE, HAND_SLOTS)
        ids = self.mem.words(person + EQUIP_ID, HAND_SLOTS)
        _, slots, array = self.mem.words(person + INV_AT + INV_LIST + 8, 3)
        size, _, records = self.mem.words(person + INV_AT + VAR_TABLE + 8, 3)
        if not (pointer_ok(array) and pointer_ok(records) and 0 < slots <= 4096 and 0 < size <= 4096):
            raise CheatError("inventory not found")
        found = {}
        for slot, (place, ident) in enumerate(zip(places, ids)):
            if ident in (EMPTY, BARE_HANDS) or place >= slots:
                continue
            kind, listed, _, record = self.mem.words(array + place * SLOT_SIZE, 4)
            if kind == KIND_WEAPON and listed == ident and record < size:       # else: being changed right now
                found[slot] = (ident, records + 8 * record)
        return found

    def update(self):
        if not self.want:
            return
        if not in_level(self.mem):
            self.keep = {}              # maybe another character: start again from what is there
            return
        keep = {}
        for ident, at in self.held(self._person()).values():
            left, wear = self.mem.words(at, 2)
            if left > 9999:
                continue                # not a durability
            # what takes durability off in one go (acid) is put back too
            keep[at, ident] = wanted = max(left, self.keep.get((at, ident), 0))
            if left < wanted:
                self.mem.poke(at, wanted)
            if 0 < signed(wear):
                self.mem.poke(at + 4, 0)
        self.keep = keep

    def full(self, ident):
        """A weapon's full durability, from the game's own table (or from our list if it isn't found there)."""
        try:
            tables = self.mem.words(PARAM_ROOT, 1)[0]
            table = self.mem.words(self.mem.words(tables + WEAPONS_AT, 1)[0] + 0x20, 1)[0]
            rows = self.mem.words(table + 8, 1)[0] & 0xFFFF
            index = table + ((self.mem.words(table - 0x10, 1)[0] + 15) & ~15)
            entries = struct.unpack(">%dI" % (2 * rows), self.mem.read(index, 8 * rows))
            row = table + self.mem.words(table + 0x34 + 12 * entries[entries[::2].index(ident) * 2 + 1], 1)[0]
            value = int.from_bytes(self.mem.read(row + WEAPON_MAX_AT, 2), "big")
            if 0 < value <= 9999:
                return value
            log("durability of %d: unexpected maximum %d" % (ident, value))
        except (CheatError, OSError, ValueError, IndexError, struct.error) as e:
            log("durability of %d: not found in the game's table (%s)" % (ident, e))
        if ident not in WEAPON_DURABILITY:
            raise CheatError("this weapon's full durability was not found")
        return WEAPON_DURABILITY[ident]

    def set(self, hand, repair):
        """Repair or break what is in one hand."""
        self.require_offline()
        person = self._person()
        use = self.mem.words(person + HAND_IN_USE[hand], 1)[0]
        if use > 1:
            raise CheatError("unexpected weapon slot (%d): nothing changed" % use)
        held = self.held(person).get(2 * use + (hand == "right"))
        if held is None:
            raise CheatError("nothing in your %s hand" % hand)
        ident, at = held
        value = self.full(ident) if repair else 0
        self.keep.pop((at, ident), None)        # else Infinite durability would put the old value back
        self.mem.poke(at + 4, 0)
        self.mem.poke(at, value)
        return "%s hand: %s" % (hand.capitalize(), "repaired (%d)" % value if repair else "broken")


# Your ailment meters: how much more you can take, then the same three when full. The ailment starts at 0, and the
# game fills the meter up again at that moment. "type" is what an ailment's effect has in its row, at +4.
AILMENTS = {"poison": (0, 2), "plague": (1, 5), "bleed": (2, 6)}        # (place among the three, type)
AILMENTS_LEFT, AILMENTS_FULL = 0x3E8, 0x3F4


class Immunity:
    """Keeps your ailment meters full. A hit that takes a whole meter at once still starts the ailment, so one that is
    on you is ended too, by the game itself (as for Body form)."""

    def __init__(self, mem, require_offline):
        self.mem, self.require_offline = mem, require_offline
        self.want = {name: False for name in AILMENTS}
        self.types = {}                 # effect id -> its type

    def toggle(self, table, key, name):
        table[key] = not table[key]
        return "%s %s" % (name, "ON" if table[key] else "OFF")

    def off(self):
        for name in self.want:
            self.want[name] = False

    def update(self):
        wanted = [AILMENTS[name] for name, on in self.want.items() if on]
        if not wanted or not in_level(self.mem):
            return
        player = self.mem.words(self.mem.words(CHR_MAN, 1)[0] + PLAYER, 1)[0]
        if not self.mem.words(player + HP, 1)[0]:
            return
        meters = self.mem.words(player + AILMENTS_LEFT, 6)
        for place, _ in wanted:
            left, full = signed(meters[place]), meters[place + 3]
            if left < full <= 100000:
                self.mem.poke(player + AILMENTS_LEFT + 4 * place, full)
        types = {kind for _, kind in wanted}
        for node, words in effects(self.mem, player):
            ident, row = words[EFFECT_ID // 4], words[EFFECT_PARAM // 4]
            if ident not in self.types and pointer_ok(row):
                self.types[ident] = self.mem.read(row + 4, 1)[0]
            ending = words[EFFECT_END // 4] >> 8 & 0xFF
            if self.types.get(ident) in types and words[EFFECT_STATE // 4] in (2, 3) and not ending:
                self.mem.poke_byte(node + EFFECT_END, 1)
                log("immunity: ended effect %d" % ident)


# ---------------------------------------------------------------- world tendency
# From soulbrandt's docs/47, section 1.12 (its own "Change Tendency").

QWC_AT = 0x24           # GAME_DATA object: pointer to the tendency object
QWC_IN_USE, QWC_OWN, QWC_COPY = 0x10, 0x48, 0x80    # per area, 8 bytes each, the float first
QWC_AWAY_COPY, QWC_AWAY = 0xC0, 0x10C               # another player's world is in use (online)
WORLDS = (("1", "Boletarian Palace", 2), ("2", "Stonefang Tunnel", 6), ("3", "Tower of Latria", 4),
          ("4", "Shrine of Storms", 3), ("5", "Valley of Defilement", 5))   # archstone, name, area
TENDENCIES = (("Pure Black", -200.0), ("Black", -160.0), ("Neutral Black", -100.0), ("Neutral", 0.0),
              ("Neutral White", 100.0), ("White", 160.0), ("Pure White", 200.0))
TENDENCY = dict(TENDENCIES)


def tendency_name(value):
    """The level a value counts as (the game's events are at 50, 100, 150 and 180 either way)."""
    size = abs(value)
    if size < 50:
        return "Neutral"
    step = 0 if size < 150 else 1 if size < 180 else 2
    return (("Neutral White", "White", "Pure White") if value > 0 else
            ("Neutral Black", "Black", "Pure Black"))[step]


class Tendency:
    def __init__(self, mem, require_offline):
        self.mem, self.require_offline = mem, require_offline

    def _object(self):
        data = self.mem.words(GAME_DATA, 1)[0]
        qwc = self.mem.words(data + QWC_AT, 1)[0] if pointer_ok(data) else 0
        if not pointer_ok(qwc):
            raise CheatError("world tendency not found: load your save first")
        for _, name, area in WORLDS:
            value = as_float(self.mem.words(qwc + QWC_OWN + 8 * (area - 1), 1)[0])
            if not -200.0 <= value <= 200.0:      # also catches "not a number"
                raise CheatError("unexpected world tendency for %s: nothing changed" % name)
        return qwc

    def read(self):
        """{archstone: value}"""
        qwc = self._object()
        return {key: as_float(self.mem.words(qwc + QWC_OWN + 8 * (area - 1), 1)[0])
                for key, _, area in WORLDS}

    def apply(self, changes):
        """changes: {archstone: level name}"""
        self.require_offline()
        current_area(self.mem)
        if any(key not in [w[0] for w in WORLDS] or level not in TENDENCY for key, level in changes.items()):
            raise CheatError("unknown world or tendency")
        qwc = self._object()
        away = (self.mem.words(qwc + QWC_AWAY, 1)[0] >> 24) != 0
        done = []
        for key, name, area in WORLDS:
            if key not in changes:
                continue
            word, at = as_word(TENDENCY[changes[key]]), 8 * (area - 1)
            self.mem.poke(qwc + QWC_OWN + at, word)
            for copy in ((QWC_AWAY_COPY,) if away else (QWC_IN_USE, QWC_COPY)):
                self.mem.poke(qwc + copy + at, word)
            done.append("%s %s" % (name, changes[key]))
        what = done[0] if len(done) == 1 else "all worlds " + next(iter(changes.values()))
        return "Tendency: %s (applies when you next enter the world)" % what


# ---------------------------------------------------------------- the game's program

def load_settings():
    try:
        with open(SETTINGS_PATH) as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_settings(settings):
    try:
        with open(SETTINGS_PATH, "w") as f:
            json.dump(settings, f, indent=1)
    except OSError as e:
        log("could not save the settings: %s" % e)


def search_places():
    home = os.path.expanduser("~")
    places = [APP_DIR]
    for parent in (home, os.path.join(home, "OneDrive")):
        places += [os.path.join(parent, n) for n in ("Desktop", "Downloads", "Documents", "Games")]
    places += ["%s:\\Games" % d for d in "CDEF"]
    return places


def find_game(places, depth=3, seconds=4.0):
    """The newest Soulbrandt.exe in the usual folders, or None."""
    found, end = [], time.monotonic() + seconds
    for place in places:
        top = place.rstrip(os.sep).count(os.sep)
        for folder, folders, files in os.walk(place):
            if folder.count(os.sep) - top >= depth or time.monotonic() > end:
                folders[:] = []
            for name in files:
                if name.lower() == GAME_EXE.lower():
                    found.append(os.path.join(folder, name))
    try:
        return max(found, key=os.path.getmtime) if found else None
    except OSError:
        return found[0]


def start_game(path, popen=subprocess.Popen, debug_menu=False):
    """What start-soulbrandt-debug.bat does: start the game with its debug console.
    debug_menu also sets DES_DBGMENU=1: Soulbrandt then shows the game's own debug menu
    (Select cycles: shown with the pad / shown while playing / hidden)."""
    try:
        os.remove(CONSOLE_PATH)     # no command left over from last time
    except OSError:
        pass
    try:
        env = dict(os.environ, PS3_DEBUG=CONSOLE_PATH)
        if debug_menu:
            env["DES_DBGMENU"] = "1"
        popen([path], cwd=os.path.dirname(path), env=env)
    except OSError as e:
        raise CheatError("could not start %s: %s" % (path, e))


# ---------------------------------------------------------------- hitbox view

HITBOX_DLL = os.path.join(BUNDLE_DIR, "plugin", "demons_tools_classic.dll")   # the one that comes with this version
HITBOX_NATIVE = "plugins\\demons_tools_classic\\demons_tools_classic.dll"             # where it goes in Soulbrandt's mods folder
OLD_NATIVE = "plugins\\hitboxes\\hitboxes.dll"                        # its name up to version 22 of the plugin
HITBOX_SHARED = "Local\\DemonsToolsClassicHitboxes"      # memory shared with the plugin (see plugin/demons_tools_classic.c)
HITBOX_FLAGS = {"hit_chars": 1, "hit_attacks": 2, "hit_filled": 4,
                "hit_through": 0x4008,      # through walls (8), but not through characters (0x4000)
                "view_navmesh": 0x10, "view_paths": 0x20, "view_sight": 0x40, "view_sound": 0x80,
                "hide_map": 0x100, "hide_objects": 0x200, "hide_chars": 0x400, "hide_effects": 0x800,
                "view_areas": 0x1000,
                "view_hurt": 0x2000, "view_3d": 0x8000, "view_solid": 0x10000}


def soulbrandt_data_dir(game=None, env=os.environ):
    """Where Soulbrandt keeps its settings and mods, chosen the way it does; None when it has never run."""
    if env.get("DES_DATA_DIR"):
        return env["DES_DATA_DIR"]
    if game and os.path.isfile(os.path.join(os.path.dirname(game), "portable.txt")):
        return os.path.join(os.path.dirname(game), "data")
    old = os.path.join(env.get("APPDATA") or "", "DemonsSoulsRecomp", "DemonsSouls")    # an earlier version's
    for folder in (old, os.path.join(env.get("LOCALAPPDATA") or "", "Soulbrandt")):
        try:
            if os.path.isabs(folder) and os.listdir(folder):
                return folder
        except OSError:
            pass
    return None


def file_sum(path):
    """A file's SHA-256, or None when it can't be read."""
    import hashlib
    try:
        with open(path, "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()
    except OSError:
        return None


def replace_file(path, data):
    """Write a whole file, or leave the old one as it was."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".new", "wb") as f:
        f.write(data)
    try:
        os.replace(path + ".new", path)
    except OSError:
        os.remove(path + ".new")
        raise


class HitboxView:
    """What the plugin shows. The app writes it in memory that both share, and the plugin follows: this works whichever
    of the two starts first. The plugin writes Windows' clock there once a frame, which tells that it runs."""

    def __init__(self, shared=None, clock=None):
        self.shared, self.clock = shared, clock

    def memory(self):
        if self.shared is None:
            import mmap
            self.shared = mmap.mmap(-1, 4096, tagname=HITBOX_SHARED)
        return self.shared

    def flags(self):
        try:
            return struct.unpack_from("<I", self.memory(), 0)[0]
        except (OSError, TypeError):                # not on Windows
            return 0

    def running(self):
        try:
            if self.clock is None:
                import ctypes
                self.clock = ctypes.windll.kernel32.GetTickCount
            seen = struct.unpack_from("<I", self.memory(), 4)[0]
            return bool(seen) and (self.clock() - seen) & 0xFFFFFFFF < 5000
        except (OSError, TypeError, AttributeError):
            return False

    def on(self, action):
        return bool(self.flags() & HITBOX_FLAGS[action])

    def toggle(self, action, label):
        flags = self.flags() ^ HITBOX_FLAGS[action]
        struct.pack_into("<I", self.memory(), 0, flags)
        return "%s %s%s" % (label, "ON" if flags & HITBOX_FLAGS[action] else "OFF",
                            "" if self.running() else " (once the game mod runs: see the Settings tab)")

    def off(self):
        if self.flags():
            struct.pack_into("<I", self.memory(), 0, 0)


ATTACKS_ASKED, ATTACKS_TOLD = 1024, 1088        # bytes, in the memory shared with the plugin (see plugin/attacks.h)
ATTACKS_MOST = 16
OWN_CHOICE = "Its own choice"
HAND_ATTACKS = {0: "right hand", 1: "strong right hand", 2: "push", 3: "left hand", 6: "left hand magic",
                21: "right hand magic"}         # enemies that fight like players; others have a number for each move


def attack_name(numbers, flying=False, spell=-1):
    """An attack as the list shows it: the game's own numbers, in order."""
    parts = []
    for n in numbers:
        name = HAND_ATTACKS.get(n, str(n))
        if parts and parts[-1][0] == name:
            parts[-1][1] += 1
        else:
            parts.append([name, 1])
    text = " + ".join(name if times == 1 else "%s x%d" % (name, times) for name, times in parts)
    return text + (" (spell %d)" % (spell + 1) if spell >= 0 else "") + (" (in the air)" if flying else "")


class EnemyAttacks:
    """Makes the locked-on enemy repeat an attack. The plugin does it, and tells which attacks it has seen."""

    OFF, LAST, CHOSEN, NEXT = 0, 1, 2, 3

    def __init__(self, view):
        self.view = view
        self.mode, self.choice, self.target = self.OFF, 0, 0
        self.told = None

    def write(self):
        memory = self.view.memory()
        asked = struct.unpack_from("<I", memory, ATTACKS_ASKED + 12)[0]
        struct.pack_into("<3I", memory, ATTACKS_ASKED, self.mode, self.target, self.choice)
        struct.pack_into("<I", memory, ATTACKS_ASKED + 12, (asked + 1) & 0xFFFFFFFF)     # last: the plugin looks at it

    def follow(self, character):
        """Which enemy is locked on; without one, the plugin stays with the last."""
        self.target = character or 0
        try:
            struct.pack_into("<I", self.view.memory(), ATTACKS_ASKED + 4, self.target)
        except (OSError, TypeError):                # not on Windows
            pass
        self.told = self.read()

    def read(self):
        """What the plugin says, or None when it isn't running (or is an older one, without this)."""
        if not self.view.running():
            return None
        for _ in range(5):
            raw = bytes(self.view.memory()[ATTACKS_TOLD:ATTACKS_TOLD + 32 * (1 + ATTACKS_MOST)])
            works, turn, kind, count, last, forced, state, repeats = struct.unpack_from("<8I", raw)
            if not works:
                return None
            if turn % 2 or struct.unpack_from("<I", self.view.memory(), ATTACKS_TOLD + 4)[0] != turn:
                continue                            # it was writing
            attacks = {}
            for i in range(min(count, ATTACKS_MOST)):
                uid, about, *numbers = struct.unpack_from("<8I", raw, 32 * (i + 1))
                attacks[uid] = attack_name(numbers[:about & 0xFF], bool(about >> 8 & 0xFF), (about >> 16) - 1)
            return {"works": works, "kind": kind, "attacks": attacks, "last": last, "forced": forced, "state": state, "repeats": repeats}
        return self.told

    def on(self):
        return self.mode != self.OFF

    def ask(self, mode, choice=0):
        self.mode, self.choice = mode, choice
        self.write()

    def later(self):
        return "" if self.told else " (once the game mod runs: see the Settings tab)"

    def toggle(self):
        self.ask(self.OFF if self.on() else self.LAST)
        return "Repeat last action %s%s" % ("ON" if self.on() else "OFF", self.later())

    def pick_next(self):
        """It chooses again by itself, and the attack it does then is the one it repeats."""
        if self.told and self.told["works"] < 2:
            return "Pick next attack: restart the game first, for the new version of the game mod"
        self.ask(self.NEXT)
        return "The next attack will be repeated%s" % self.later()

    def pick(self, uid):
        """One of the attacks in the list, or 0: the enemy's own choice."""
        self.ask(self.CHOSEN if uid else self.OFF, uid)
        name = (self.told or {"attacks": {}})["attacks"].get(uid)
        return "Enemy attack: %s%s" % (name or "its own choice", self.later())

    def next(self):
        """The hotkey: the attack after the one it repeats now, and after the last its own choice again."""
        told = self.told
        if not told:
            return "Enemy attack: the game mod isn't running (see the Settings tab)"
        if not told["attacks"]:
            return "Enemy attack: none seen yet"
        turn = [0] + list(told["attacks"])
        return self.pick(turn[(turn.index(self.current()) + 1) % len(turn)])

    def current(self):
        """The attack it was told to do, 0 when none."""
        told = self.told
        if self.mode == self.OFF or not told:
            return 0
        uid = self.choice if self.mode == self.CHOSEN else told["forced"]
        return uid if uid in told["attacks"] else 0

    def text(self):
        """One line for the window."""
        told = self.told
        if told is None:
            return "Needs the game mod from the Settings tab, running in the game."
        attacks = told["attacks"]
        if not attacks:
            return "Lock on to an enemy and let it attack: its attacks are listed here."
        now = self.current()
        if self.mode != self.OFF and not now:
            return "This enemy doesn't have the chosen attack." if self.mode == self.CHOSEN else "Waiting for its next attack."
        if now and told["state"] == 3:
            return "It can't do this attack right now. It tries again after another one."
        return "Last attack: %s" % attacks.get(told["last"], "none yet")

    def game_closed(self):
        """An attack from the list belongs to that run of the game. Repeating the last one goes on in the next run."""
        if self.mode == self.CHOSEN:
            self.ask(self.OFF)
        elif self.mode == self.NEXT:
            self.ask(self.LAST)

    def off(self):
        if self.mode != self.OFF:
            self.ask(self.OFF)


class HitboxPlugin:
    """The plugin that makes the game draw its hitboxes: its file in Soulbrandt's mods folder, and its lines in the mod
    profile there (soulbrandt.me3, a TOML file). The player's own mods stay as they are. Soulbrandt only loads the
    plugin once the player has allowed that very file in its Mods window: that is left to them, never done here.

    Older versions of the app installed it under another name (OLD_NATIVE). The game must never load both, so
    installing and removing take the old one away."""

    LOCKED = "Close the game first, then try again."

    def __init__(self, data_dir, source=HITBOX_DLL, env=os.environ):
        self.source = source
        self.allowed_list = os.path.join(data_dir, "plugins_allowed.txt")
        self.mods = env.get("DES_MODS_DIR") or os.path.join(data_dir, "mods")
        named = env.get("DES_MODS_PROFILE")
        self.profile = named if named and os.path.isfile(named) else os.path.join(self.mods, "soulbrandt.me3")
        self.dll = os.path.join(self.mods, *HITBOX_NATIVE.split("\\"))
        self.old_dll = os.path.join(self.mods, *OLD_NATIVE.split("\\"))

    def state(self):
        """"missing" (nothing to install in this copy of the app), "absent", "old" (another version of the plugin, or
        its old name), "new" (the player hasn't allowed it yet) or "allowed"."""
        mine, there = file_sum(self.source), file_sum(self.dll)
        if not mine:
            return "missing"
        profile = self.read_profile()[1]
        old_file, old_line = os.path.exists(self.old_dll), self.listed(profile, self.old_dll)
        if old_file and old_line:
            return "old"
        if not there or not self.listed(profile):
            return "absent"
        if there != mine or old_file or old_line:
            return "old"
        try:
            with open(self.allowed_list, encoding="utf-8", errors="replace") as f:
                sums = [line.split()[0].lower() for line in f if line.strip()]
        except OSError:
            sums = []
        return "allowed" if mine in sums else "new"

    # ---- the profile

    def parse(self, raw):
        try:
            import tomllib
        except ImportError:
            raise CheatError("This needs Python 3.11 or newer (or the exe).")
        try:
            return tomllib.loads(raw.decode("utf-8-sig"))
        except ValueError:
            raise CheatError("Soulbrandt's mod profile can't be read, so it was left alone: %s" % self.profile)

    def read_profile(self):
        """The profile as written and as understood; (None, {}) when there is none."""
        try:
            with open(self.profile, "rb") as f:
                raw = f.read()
        except FileNotFoundError:
            return None, {}
        return raw, self.parse(raw)

    def is_ours(self, native, dll=None):
        """Whether an entry of the profile is the plugin (or the file given)."""
        path = str(native.get("path") or native.get("source") or "").replace("/", "\\")
        full = lambda p: os.path.normcase(os.path.normpath(os.path.join(os.path.dirname(self.profile),
                                                                        p.replace("\\", os.sep))))
        return bool(path) and full(path) == os.path.normcase(os.path.normpath(dll or self.dll))

    @staticmethod
    def natives(profile):
        return [n for key in ("natives", "native") for n in profile.get(key) or [] if isinstance(n, dict)]

    def listed(self, profile, dll=None):
        return any(self.is_ours(n, dll) for n in self.natives(profile))

    def native_path(self):
        """The file as the profile names it: from its own folder, or in full when the profile is somewhere else."""
        beside = os.path.normcase(os.path.dirname(self.profile)) == os.path.normcase(self.mods)
        return HITBOX_NATIVE if beside else self.dll

    def without(self, raw, dll):
        """The profile without the lines of that file."""
        profile = self.parse(raw)
        for native in self.natives(profile):
            if self.is_ours(native, dll):
                lines = r"\s*\[\[natives?\]\]\s*?\n\s*path\s*=\s*'%s'[ \t]*(?=\r?\n|$)" % re.escape(str(native.get("path")))
                raw = re.sub(lines.encode("utf-8"), b"", raw, count=1)
        if self.natives(self.parse(raw)) != [n for n in self.natives(profile) if not self.is_ours(n, dll)]:
            raise CheatError("Take the plugin out of Soulbrandt's mod profile yourself: %s" % self.profile)
        return raw

    def renamed(self, raw):
        """The profile with the plugin's new name in place of the old one, on the same line."""
        profile = self.parse(raw)
        if self.listed(profile):
            return self.without(raw, self.old_dll)
        wanted = [dict(n, path=self.native_path()) if self.is_ours(n, self.old_dll) else n for n in self.natives(profile)]
        for native in self.natives(profile):
            if self.is_ours(native, self.old_dll):
                line = r"(?m)^([ \t]*path[ \t]*=[ \t]*)'%s'" % re.escape(str(native.get("path")))
                new = ("'%s'" % self.native_path()).encode("utf-8")
                raw = re.sub(line.encode("utf-8"), lambda m: m.group(1) + new, raw, count=1)
        if self.natives(self.parse(raw)) != wanted:
            raise CheatError("Take hitboxes.dll out of Soulbrandt's mod profile yourself, then install the game mod "
                             "again: %s" % self.profile)
        return raw

    @staticmethod
    def delete(dll):
        """The file, and its folders when nothing else is in them."""
        if os.path.exists(dll):
            os.remove(dll)
            try:
                os.rmdir(os.path.dirname(dll))
                os.rmdir(os.path.dirname(os.path.dirname(dll)))
            except OSError:                         # something else is in there
                pass

    def lines(self, key="natives"):
        return "[[%s]]\npath = '%s'\n" % (key, self.native_path())

    def mods_on(self):
        """The mods that are on in the Mods window's own list, the first one first. A mod listed twice counts once."""
        found = {}
        try:
            with open(os.path.join(self.mods, "load_order.txt"), encoding="utf-8-sig") as f:
                for line in f:
                    word, _, name = line.strip().replace("\t", " ", 1).partition(" ")
                    if word.lower() in ("on", "off") and name.strip():
                        found.setdefault(name.strip(), word.lower() == "on")
        except OSError:
            pass
        return [name for name, on in found.items() if on]

    def new_profile(self, mods):
        """A profile takes the place of the Mods window's list, so it holds the mods that are on there. The last one
        wins in a profile, the first one in that list."""
        text = 'profileVersion = "v1"\n\n[[supports]]\ngame = "demonssouls"\n\n'
        for name in reversed(mods):
            text += "[[packages]]\npath = %s\n\n" % json.dumps(name, ensure_ascii=False)
        return (text + self.lines()).encode("utf-8")

    # ---- what the buttons do

    def install(self):
        """Put this version's file in place, and list it if it isn't. Returns the player's mods now in the profile."""
        moved = []
        raw, profile = self.read_profile()              # first: a profile that can't be read stops everything
        with open(self.source, "rb") as f:
            dll = f.read()
        written = None                                  # what the profile becomes; None: it stays as it is
        if raw is None:
            moved = self.mods_on()
            written = self.new_profile(moved)
        elif self.listed(profile, self.old_dll):
            written = self.renamed(raw)
        elif not self.listed(profile):
            key = "native" if "native" in profile else "natives"
            end = "\r\n" if b"\r\n" in raw else "\n"
            written = raw + (end * 2 + self.lines(key).replace("\n", end)).encode("utf-8")
            after = self.parse(written)
            if self.natives(after)[:-1] != self.natives(profile) or not self.listed(after):
                raise CheatError("Soulbrandt's mod profile was left alone: add the plugin to it yourself.")
        try:
            self.delete(self.old_dll)                   # first: the game holds it while it runs
            if file_sum(self.dll) != file_sum(self.source):
                replace_file(self.dll, dll)
            if written is not None:
                replace_file(self.profile, written)
        except PermissionError:
            raise CheatError(self.LOCKED)
        return moved

    def remove(self):
        """Take the file and its lines away again. A profile that only exists for the plugin goes too, which gives the
        Mods window its own list back."""
        raw, profile = self.read_profile()
        ours = [dll for dll in (self.dll, self.old_dll) if self.listed(profile, dll)]
        left = raw
        if self.old_dll in ours:                        # so that a profile made by an older version is known as well
            profile = self.parse(self.renamed(raw))
        if ours and profile in [self.parse(self.new_profile(mods)) for mods in (self.mods_on(), [])]:
            left = None
        else:
            for dll in ours:
                left = self.without(left, dll)
        try:
            for dll in (self.dll, self.old_dll):
                self.delete(dll)                        # first: the game holds it while it runs
            if left is None and raw is not None:
                os.remove(self.profile)
            elif left != raw:
                replace_file(self.profile, left)
        except PermissionError:
            raise CheatError(self.LOCKED)


# ---------------------------------------------------------------- hotkeys

MODIFIERS = (("Ctrl", 0x11), ("Shift", 0x10), ("Alt", 0x12))
KEY_NAMES = {0x08: "Backspace", 0x09: "Tab", 0x0D: "Enter", 0x1B: "Esc", 0x20: "Space",
             0x21: "PageUp", 0x22: "PageDown", 0x23: "End", 0x24: "Home", 0x25: "Left",
             0x26: "Up", 0x27: "Right", 0x28: "Down", 0x2D: "Insert", 0x2E: "Delete"}
KEY_NAMES.update({c: chr(c) for c in list(range(0x30, 0x3A)) + list(range(0x41, 0x5B))})
KEY_NAMES.update({0x60 + i: "Num%d" % i for i in range(10)})
KEY_NAMES.update({0x6A: "Num*", 0x6B: "Num+", 0x6D: "Num-", 0x6E: "Num.", 0x6F: "Num/"})
KEY_NAMES.update({0x70 + i: "F%d" % (i + 1) for i in range(12)})
# Punctuation keys: what is printed on them depends on the layout (AZERTY has one with ²).
LAYOUT_KEYS = (0xBA, 0xBB, 0xBC, 0xBD, 0xBE, 0xBF, 0xC0, 0xDB, 0xDC, 0xDD, 0xDE, 0xDF, 0xE2)
KEY_NAMES.update({vk: "Key%02X" % vk for vk in LAYOUT_KEYS})


def name_layout_keys(char_of):
    """Name those keys after the character Windows says they type."""
    for vk in LAYOUT_KEYS:
        code = char_of(vk) & 0xFFFF         # the top bit marks a dead key
        char = chr(code)
        if code and char.isprintable() and not char.isspace():
            name = "Plus" if char == "+" else char      # "+" joins the parts of a combination
            if name not in KEY_NAMES.values():
                KEY_NAMES[vk] = name

# (action, label, group, default hotkey or "")
ACTIONS = (
    ("no_death", "No death", "Cheats", ""),
    ("no_damage", "No damage", "Cheats", ""),
    ("one_hit", "One-shot kill", "Cheats", ""),
    ("no_roll", "No roll or backstep", "Cheats", ""),
    ("stamina", "Infinite stamina", "Cheats", ""),
    ("mp", "Infinite MP", "Cheats", ""),
    ("inf_items", "Infinite items and arrows", "Cheats", ""),
    ("no_wear", "Infinite durability", "Cheats", ""),
    ("poise", "Infinite poise", "Cheats", ""),
    ("no_poison", "Immune to poison", "Cheats", ""),
    ("no_plague", "Immune to plague", "Cheats", ""),
    ("no_bleed", "Immune to bleed", "Cheats", ""),
    ("all_death", "All: no death", "Cheats", ""),
    ("all_damage", "All: no damage", "Cheats", ""),
    ("ai_off", "Disable AI", "Cheats", ""),
    ("noclip", "No clip", "Cheats", ""),
    ("freeze", "Freeze game", "Cheats", ""),
    ("speed", "Game speed", "Cheats", ""),
    ("speed_up", "Faster", "Cheats", ""),
    ("speed_down", "Slower", "Cheats", ""),
    ("my_speed", "Player speed", "Cheats", ""),
    ("my_speed_up", "Player faster", "Cheats", ""),
    ("my_speed_down", "Player slower", "Cheats", ""),
    ("enemy_speed", "Enemy speed", "Cheats", ""),
    ("enemy_speed_up", "Enemies faster", "Cheats", ""),
    ("enemy_speed_down", "Enemies slower", "Cheats", ""),
    ("new_items", "Spawn weapon at start", "Cheats", ""),
    ("new_ng", "NG+5 on new game", "Cheats", ""),
    ("start_pbwt", "All Pure Black at start", "Cheats", ""),
    ("start_pwwt", "All Pure White at start", "Cheats", ""),
    ("hp_low", "CRR", "Player", ""),
    ("hp_full", "Full HP", "Player", ""),
    ("body_form", "Body form", "Player", ""),
    ("repair_right", "Repair right hand", "Player", ""),
    ("break_right", "Break right hand", "Player", ""),
    ("repair_left", "Repair left hand", "Player", ""),
    ("break_left", "Break left hand", "Player", ""),
    ("save_pos", "Save position", "Player", ""),
    ("load_pos", "Load position", "Player", ""),
    ("tgt_kill", "Kill locked-on enemy", "Enemies", ""),
    ("tgt_freeze", "Freeze locked-on enemy", "Enemies", ""),
    ("atk_repeat", "Repeat last action", "Enemies", ""),
    ("atk_pick", "Pick next attack", "Enemies", ""),
    ("atk_next", "Attack list: next one", "Enemies", ""),
    ("all_pbwt", "All Pure Black", "World", ""),
    ("all_pwwt", "All Pure White", "World", ""),
    ("phalanx_door", "Open Phalanx door", "World", ""),
    ("idol_priest", "Kill Fool's Idol dregling", "World", ""),
    ("skip_tutorial", "Skip tutorial", "World", ""),
    ("warp", "Warp", "Warps", ""),
    ("open_shop", "Open the chosen shop", "Menus", ""),
    ("take_items", "Take items out", "Menus", ""),
    ("store_items", "Put items in", "Menus", ""),
    ("repair_menu", "Repair", "Menus", ""),
    ("upgrade_boldwin", "Upgrade: Boldwin", "Menus", ""),
    ("upgrade_ed", "Upgrade: Ed", "Menus", ""),
    ("level_up", "Level up", "Menus", ""),
    ("memorize_spells", "Memorize spells", "Menus", ""),
    ("memorize_miracles", "Memorize miracles", "Menus", ""),
    ("hit_chars", "Hitboxes: characters", "Debug", ""),
    ("hit_attacks", "Hitboxes: attacks", "Debug", ""),
    ("view_hurt", "Hurtboxes", "Debug", ""),
    ("view_solid", "Map collision near you", "Debug", ""),
    ("view_navmesh", "Navmesh near you", "Debug", ""),
    ("view_areas", "Event triggers near you", "Debug", ""),
    ("view_paths", "Enemy paths", "Debug", ""),
    ("view_sight", "Enemy sight", "Debug", ""),
    ("view_sound", "Sound range", "Debug", ""),
    ("hide_map", "Hide the map", "Debug", ""),
    ("hide_objects", "Hide objects", "Debug", ""),
    ("hide_chars", "Hide characters", "Debug", ""),
    ("hide_effects", "Hide effects", "Debug", ""),
    ("hit_through", "Show through walls", "Debug", ""),
    ("hit_filled", "Filled shapes", "Debug", ""),
    ("view_3d", "3D sight and sound", "Debug", ""),
    ("to_title", "Quitout", "Game", ""),
)
# The tabs are named and ordered like those of Hunter's Practice Tool and Tools of P.
TABS = ("Cheats", "Player", "Enemies", "World", "Warps", "Items", "Menus", "Debug", "Hotkeys", "Settings")
KEY_PAGES = TABS + ("Game",)
IN_LEVEL_ONLY = ("repair_right", "break_right", "repair_left", "break_left", "hp_low", "hp_full", "save_pos", "load_pos", "to_title",
                  "body_form", "skip_tutorial",
                  "all_pbwt", "all_pwwt", "warp", "phalanx_door", "idol_priest", "tgt_kill",
                  "open_shop") + tuple(SERVICES)   # else: nothing happens
CHECKS = ("speed", "freeze", "my_speed", "enemy_speed", "no_damage", "no_death", "poise", "stamina", "mp", "no_roll", "no_wear", "no_poison", "no_plague", "no_bleed",
          "all_damage", "all_death", "ai_off", "one_hit", "new_ng", "new_items", "inf_items", "noclip", "start_pbwt", "start_pwwt", "tgt_freeze", "atk_repeat") + tuple(HITBOX_FLAGS)


def combo_name(mods, vk):
    return "+".join([n for n, _ in MODIFIERS if n in mods] + [KEY_NAMES[vk]])


def load_keys():
    keys = {a: default for a, _, _, default in ACTIONS}
    try:
        with open(KEYS_PATH) as f:
            saved = json.load(f)
        keys.update({a: v for a, v in saved.items() if a in keys and isinstance(v, str)})
    except (OSError, ValueError, AttributeError):
        pass
    return keys


def save_keys(keys):
    try:
        with open(KEYS_PATH, "w") as f:
            json.dump(keys, f, indent=1)
    except OSError as e:
        log("could not save the hotkeys: %s" % e)


class Keyboard:
    """Turns the keyboard's state into newly pressed combinations."""

    def __init__(self, key_state):
        self.key_state = key_state
        self.down = {vk for vk in KEY_NAMES if self._down(vk)}

    def _down(self, vk):
        return bool(self.key_state(vk) & 0x8000)

    def pressed(self):
        now = {vk for vk in KEY_NAMES if self._down(vk)}
        new, self.down = now - self.down, now
        if not new:
            return []
        mods = {n for n, vk in MODIFIERS if self._down(vk)}
        return [combo_name(mods, vk) for vk in sorted(new)]


def front_process():
    """The process id of the window in front (0 when there is none, or not on Windows)."""
    try:
        import ctypes
        user, pid = ctypes.windll.user32, ctypes.c_ulong(0)
        user.GetForegroundWindow.restype = ctypes.c_void_p
        user.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)]
        user.GetWindowThreadProcessId(user.GetForegroundWindow(), ctypes.byref(pid))
        return pid.value
    except (AttributeError, OSError):
        return 0


def types_text(combo):
    """Would this key change the text box you are typing in? (Not with Ctrl or Alt, and not F1 to F12.)"""
    *mods, key = re.split(r"\+(?=.)", combo)          # "Num+" ends with one
    return not {"Ctrl", "Alt"} & set(mods) and not re.fullmatch(r"F\d+", key)


# ---------------------------------------------------------------- engine

class Engine:
    """Everything that touches the game. Runs on its own thread, away from the window."""

    def __init__(self, mem, require_offline, key_state, front=front_process):
        self.mem, self.require_offline, self.front = mem, require_offline, front
        self.position = Position(mem, require_offline)
        self.stat_editor = Stats(mem, require_offline)
        self.stats, self.next_stats = None, 0.0    # what the Stats tab shows
        self.stats_done = 0                         # changes dealt with, so the window can wait
        self.tendency_editor = Tendency(mem, require_offline)
        self.tendency, self.tendency_done = None, 0
        self.spots, self.spots_changed = load_spots(), 0
        self.destination = saved_destination(self.spots)
        self.shop = saved_shop()
        self.pending = None      # a warp to a spot still under way
        self.hitboxes = HitboxView()
        self.attacks = EnemyAttacks(self.hitboxes)
        self.reset()
        self.link, self.console_error, self.console_ok = "closed", None, False
        self.next_link = self.next_console = 0.0
        self.keyboard = Keyboard(key_state)
        self.keys = load_keys()
        self.hotkeys_on = True
        self.only_in_game = bool(load_settings().get("hotkeys_only_in_game"))
        self.typing = False            # the window says so: a text box of ours has the focus
        self.capturing = None          # action waiting for its new hotkey
        self.commands = queue.Queue()  # from the window
        self.messages = queue.Queue()  # to the window
        self.info = "Looking for the game"
        self.running = True
        self.next_cheats = self.next_others = self.next_check = self.next_items = self.next_speeds = 0.0

    def reset(self):
        """Start again, without touching the game (used when it has been closed). What was ticked stays ticked, for the
        next time the game runs, except Freeze game: the game would not get past its start."""
        ticked = self.ticks() if hasattr(self, "cheats") else None
        self.cheats = Cheats(self.mem, self.require_offline)
        self.extras = Extras(self.mem, self.require_offline)
        self.target = Target(self.mem, self.require_offline)
        watching = getattr(self, "target_watch", False)      # the target window stays open
        self.target_info, self.target_watch, self.next_target, self.next_look = None, watching, 0.0, 0.0
        self.next_learn = 0.0
        self.hp_now, self.next_hp = None, 0.0
        self.seen_effects = set()
        chosen = self.speed.chosen if hasattr(self, "speed") else saved_speed()
        self.speed = Speed(self.mem, chosen)
        before = getattr(self, "speeds", {})
        self.speeds = {"speed": self.speed}         # each has its tick and its number
        for action, name, yours in (("my_speed", "Player speed", True), ("enemy_speed", "Enemy speed", False)):
            chosen = before[action].chosen if action in before else saved_speed(action)
            self.speeds[action] = CharacterSpeed(self.mem, name, yours, chosen)
        self.no_roll = NoRoll(self.mem)
        self.infinite = InfiniteItems(self.mem, self.require_offline)
        self.durability = Durability(self.mem, self.require_offline)
        self.immunity = Immunity(self.mem, self.require_offline)
        if hasattr(self, "noclip"):
            self.noclip.fine_timer(False)
        self.noclip = NoClip(self.mem, self.require_offline,
                             speed=self.noclip.speed if hasattr(self, "noclip") else saved_noclip_speed())
        old_items, old_level = getattr(self, "new_items", None), getattr(self, "start_tendency", None)
        old_ng = getattr(self, "new_game", None)
        self.start = StartWatch(self.mem)
        self.new_game = MaxNewGame(self.mem, self.start)
        if old_ng:
            self.new_game.armed = old_ng.armed
        self.new_items = NewGameItems(self.mem, self.require_offline, lambda: self.start.kind,
                                      lambda: self.start.entries)
        self.start_tendency = NewGameTendency(self.mem, self.set_all, self.start)
        if old_items:                   # these switches belong to the person, not to one game session
            self.new_items.items, self.new_items.armed = old_items.items, old_items.armed
        if old_level:
            self.start_tendency.level = old_level.level
        if ticked:
            self.tick_again(ticked)

    def ticks(self):
        """What is ticked: the tables of switches, then the parts that have a single one."""
        return ([dict(table) for table in self.tables()], [s.on for s in self.speeds.values()],
                [part.want for part in self.singles()])

    def tables(self):
        return (self.cheats.you, self.cheats.all, self.extras.refill, self.extras.others, self.target.want,
                self.no_roll.want, self.immunity.want)

    def singles(self):
        return self.infinite, self.durability, self.noclip

    def tick_again(self, ticked):
        tables, speeds, singles = ticked
        for table, before in zip(self.tables(), tables):
            table.update(before)
        for speed, on in zip(self.speeds.values(), speeds):
            speed.on = on
        for part, on in zip(self.singles(), singles):
            part.want = on
        self.noclip.fine_timer(self.noclip.want)

    def watch(self, now):
        """Keep track of whether the game is there, in the menu as well as in a level."""
        if now < self.next_link:
            return
        self.next_link = now + 2.0
        before, self.link = self.link, self.mem.connection()
        if self.link != "attached":
            if before == "attached":
                self.reset()
                self.attacks.game_closed()
                self.say("The game was closed. What you ticked stays ticked.")
            self.console_ok, self.console_error, self.next_console = False, None, 0.0
            self.info = ("It attaches once the game has loaded" if self.link == "starting"
                         else "Press Start game. Cheats can already be ticked.")
            return
        if before != "attached":
            self.say("Attached to the game")
        if not self.console_ok and now >= self.next_console:
            self.next_console = now + 10.0
            try:
                self.require_offline()      # also shows that the debug console answers
                self.console_ok, self.console_error = True, None
                self.undo_leftover()
            except (CheatError, OSError) as e:
                self.console_error = str(e)
                if "ONLINE" in self.console_error and self.wanted():
                    self.say("Error: %s" % e)
                    self.all_off()
                    self.noclip.stop()
        if self.console_error:
            self.info = "Cheats not available yet: %s" % self.console_error
        elif not in_level(self.mem):
            self.info = "At the menu: what you tick now applies once you are in the game"
        else:
            try:
                self.info = "In game, NG+%d" % ng_address(self.mem)[1]
            except (CheatError, OSError):
                self.info = "In game"

    def character_speeds(self):
        return [self.speeds["my_speed"], self.speeds["enemy_speed"]]

    def undo_leftover(self):
        """Speeds or no roll left in the game by an earlier run of this window: back to normal."""
        parts = ([self.speed] if self.speed.wanted == 1 else []) + [s for s in self.character_speeds() if not s.on] + (
            [] if self.no_roll.want["roll"] else [self.no_roll])
        for part in parts:
            try:
                part.restore()
            except (CheatError, OSError):
                pass

    def say(self, text):
        self.messages.put(text)

    def state(self):
        c, e = self.cheats, self.extras
        return {"no_damage": c.you[NO_DAMAGE], "no_death": c.you[NO_DEAD], "poise": c.you[NO_STAGGER],
                "stamina": e.refill[STAMINA], "mp": e.refill[MP], "inf_items": self.infinite.want, "noclip": self.noclip.want,
                "no_wear": self.durability.want, **{"no_" + name: on for name, on in self.immunity.want.items()},
                "all_damage": c.all[NO_DAMAGE], "all_death": c.all[NO_DEAD],
                "ai_off": e.others["ai"], "one_hit": e.others["kill"], "tgt_freeze": self.target.want["freeze"],
                "no_roll": self.no_roll.want["roll"], "new_ng": self.new_game.armed, "new_items": self.new_items.armed,
                "start_pbwt": self.start_tendency.level == "Pure Black",
                "start_pwwt": self.start_tendency.level == "Pure White",
                "speed": self.speed.on, "freeze": self.speed.frozen, "my_speed": self.speeds["my_speed"].on, "enemy_speed": self.speeds["enemy_speed"].on, "atk_repeat": self.attacks.on(),
                **{a: self.hitboxes.on(a) for a in HITBOX_FLAGS}}

    def _action(self, name):
        c, e = self.cheats, self.extras
        label = next(l for a, l, _, _ in ACTIONS if a == name)
        flags = {"no_damage": (c, c.you, NO_DAMAGE), "no_death": (c, c.you, NO_DEAD),
                 "poise": (c, c.you, NO_STAGGER),
                 "all_damage": (c, c.all, NO_DAMAGE), "all_death": (c, c.all, NO_DEAD),
                 "stamina": (e, e.refill, STAMINA), "mp": (e, e.refill, MP),
                 "ai_off": (e, e.others, "ai"), "one_hit": (e, e.others, "kill"),
                 "no_roll": (self.no_roll, self.no_roll.want, "roll"),
                 "tgt_freeze": (self.target, self.target.want, "freeze"),
                 **{"no_" + name: (self.immunity, self.immunity.want, name) for name in AILMENTS}}
        if name in flags:
            owner, table, key = flags[name]
            if not table[key] and self.console_error and "ONLINE" in self.console_error:
                raise CheatError(self.console_error)
            message = owner.toggle(table, key, label)
            self.next_check = 0.0
            if not self.console_ok:
                self.next_console = 0.0
            elif self.link == "attached":
                if table[key]:
                    self.require_offline()
                self.apply_now()
            return message
        if name in HITBOX_FLAGS:
            return self.hitboxes.toggle(name, label)
        if name in IN_LEVEL_ONLY and not in_level(self.mem):
            return None
        return {"hp_low": lambda: set_hp_crr(self.mem, self.require_offline),
                "hp_full": lambda: set_hp(self.mem, self.require_offline, 100),
                "save_pos": self.position.save, "load_pos": self.position.load,
                "speed": self.speed.toggle, "speed_up": self.speed.faster,
                "speed_down": self.speed.slower, "freeze": self.speed.freeze,
                **{a: self.speeds[a].toggle for a in ("my_speed", "enemy_speed")},
                **{a + end: lambda a=a, by=by: self.speeds[a].step(by) for a in ("my_speed", "enemy_speed")
                   for end, by in (("_up", 1), ("_down", -1))},
                "new_ng": self.new_game.toggle, "inf_items": self.infinite.toggle, "no_wear": self.durability.toggle,
                "repair_right": lambda: self.durability.set("right", True),
                "break_right": lambda: self.durability.set("right", False),
                "repair_left": lambda: self.durability.set("left", True),
                "break_left": lambda: self.durability.set("left", False),
                "noclip": self.noclip.toggle, "new_items": self.new_items.toggle,
                "start_pbwt": lambda: self.start_tendency.toggle("Pure Black"),
                "start_pwwt": lambda: self.start_tendency.toggle("Pure White"),
                "to_title": lambda: return_to_title(self.mem, self.require_offline),
                "body_form": lambda: body_form(self.mem, self.require_offline),
                "skip_tutorial": lambda: skip_tutorial(self.mem, self.require_offline),
                "all_pbwt": lambda: self.set_all("Pure Black"),
                "all_pwwt": lambda: self.set_all("Pure White"),
                "warp": self.go, "open_shop": self.open_shop,
                **{a: lambda s=s: open_page(self.mem, self.require_offline, *s) for a, s in SERVICES.items()},
                "tgt_kill": self.target.kill, "atk_repeat": self.attacks.toggle, "atk_next": self.attacks.next,
                "atk_pick": self.attacks.pick_next,
                "phalanx_door": lambda: self.level_event("phalanx_door"),
                "idol_priest": lambda: self.level_event("idol_priest")}[name]()

    def open_shop(self):
        return open_page(self.mem, self.require_offline, *next(s for s in SHOPS if s[0] == self.shop))

    def go(self):
        """The Warp button: to a place in the list, or to one of your spots."""
        name = self.destination
        spot = self.spots.get(name[len(SPOT):]) if name.startswith(SPOT) else FOG_SPOTS.get(name)
        if spot is None:
            message = warp(self.mem, self.require_offline, name)
            self.pending = None
            return message
        old = warp_to_spot(self.mem, self.require_offline, spot)
        self.pending = {"area": spot["area"], "old": old, "loaded": False,
                        "start": None, "since": None}
        return "Loading at %s" % (name[len(SPOT):] if name.startswith(SPOT) else name)

    def level_event(self, name):
        spot, old = set_level_event(self.mem, self.require_offline, name)
        self.pending = {"area": spot["area"], "old": old, "loaded": False,
                        "start": None, "since": None, "event": name}
        return "%s: flags set, reloading" % LEVEL_EVENTS[name][3]

    def place_off(self):
        """Put the "load me at a place" switch back, so that later loads and deaths are normal."""
        self.pending = None
        try:
            self.mem.poke_byte(game_manager(self.mem) + AT_PLACE, 0)
        except (CheatError, OSError) as e:
            log("place switch not put back: %s" % e)

    def follow_up(self, now):
        """After a warp to a spot: once you have arrived, put the switch back."""
        job = self.pending
        if job is None:
            return
        if self.link != "attached":
            self.pending = None
            return
        if job["start"] is None:
            job["start"] = now
        try:
            player = (self.mem.words(self.mem.words(CHR_MAN, 1)[0] + PLAYER, 1)[0]
                      if in_level(self.mem) else None)
        except (CheatError, OSError):
            player = None
        if player != job["old"]:
            job["loaded"] = True        # the old character is gone: the loading happened
        if not arrived(self.mem, job["area"]):
            job["since"] = None
        elif job["since"] is None:
            job["since"] = now
        elif now - job["since"] >= SPOT_SETTLE and (job["loaded"] or now - job["start"] >= SPOT_NO_LOAD):
            if "event" in job:
                report_level_event(self.mem, job["event"])
            self.place_off()

    def edit_spot(self, command, name):
        try:
            if command == "delete_spot":
                if not name.startswith(SPOT) or name[len(SPOT):] not in self.spots:
                    raise CheatError("choose one of your own spots in the list first")
                name = name[len(SPOT):]
                spots = {n: v for n, v in self.spots.items() if n != name}
                save_spots(spots)
                self.destination = WARPS[0][0]
                message = "Deleted %s" % name
            else:
                name = name.strip()
                if not name:
                    raise CheatError("type a name for the spot first")
                if not in_level(self.mem):
                    return      # at the menu: nothing to save
                spots = dict(self.spots)
                spots[name] = here(self.mem, self.require_offline)
                save_spots(spots)
                self.destination = SPOT + name
                message = "Saved spot %s" % name
            self.spots = spots
            self.spots_changed += 1
            self.say(message)
        except (CheatError, OSError) as e:
            self.say("Error: %s" % e)

    def apply_now(self):
        for job in (self.cheats.update, self.extras.update_refill, self.extras.update_others,
                    self.extras.update_kill, self.target.update, self.no_roll.update, self.immunity.update):
            try:
                job()
            except Refused as e:
                self.say("Error: %s" % e)
            except (CheatError, OSError):
                pass            # no character yet: it is done when there is one

    def run_action(self, name, value=None):
        try:
            message = self.speeds[name].set(value) if name in self.speeds and value else self._action(name)
            if message is None:
                return                  # makes no sense right now: nothing happens
            self.say(message)
        except (CheatError, OSError) as e:
            # (the checkboxes show what is really on, whatever happened)
            self.say("Error: %s" % e)

    def all_off(self):
        if self.pending:
            self.place_off()
        for part in (self.extras, self.cheats, self.target, self.speed, *self.character_speeds(), self.no_roll, self.infinite, self.noclip,
                     self.durability, self.immunity,
                     self.hitboxes, self.attacks):
            try:
                part.off()
            except (CheatError, OSError) as e:
                log("switching off: %s" % e)

    def step(self, now):
        """One pass: commands, hotkeys, then keep the switched-on cheats applied."""
        while not self.commands.empty():
            command, argument = self.commands.get()
            if command == "action":
                self.run_action(*argument)
            elif command == "stats":
                self.apply_stats(argument)
            elif command == "tendency":
                self.apply_tendency(argument)
            elif command == "new_items":
                self.new_items.items = list(argument)
            elif command == "learn_spell":
                self.learn_spell(argument)
            elif command == "my_hp":
                self.my_hp(argument)
            elif command == "noclip_speed":
                self.say(self.noclip.set_speed(argument))
            elif command == "target_hp":
                self.target_hp(argument)
            elif command == "target_hp_pct":
                self.target_hp_pct(argument)
            elif command == "attack":
                self.say(self.attacks.pick(argument))
            elif command == "target_watch":
                self.target_watch = bool(argument)
                self.target_info, self.next_look = None, 0.0
            elif command == "add_item":
                self.add_item(*argument)
            elif command == "destination":
                if argument in WARP or argument[len(SPOT):] in self.spots:
                    self.destination = argument
            elif command == "shop":
                self.shop = argument
            elif command in ("save_spot", "delete_spot"):
                self.edit_spot(command, argument)
            elif command == "capture":
                self.capturing = argument
            elif command == "hotkeys":
                self.hotkeys_on = argument
            elif command == "all_off":
                self.all_off()
                self.say("Everything switched off")
            elif command == "find":
                self.next_link = self.next_console = 0.0
                self.console_ok = False
                self.watch(now)
                self.say(LINKS[self.link][0])
            elif command == "quit":
                self.all_off()
                if self.link == "attached" and self.console_ok:
                    self.noclip.land_now()
                self.running = False
                return
        for combo in self.keyboard.pressed():
            if self.capturing:
                self.assign(self.capturing, combo)
            elif self.hotkeys_on and self.listening(combo):
                for action, key in list(self.keys.items()):
                    if key == combo:
                        self.run_action(action)
        self.watch(now)
        if self.link == "attached":
            try:
                message = self.start.tick(now)
                if message:
                    self.say(message)
            except (CheatError, OSError):
                pass
        self.follow_up(now)
        if now >= self.next_stats:
            self.next_stats = now + 0.5
            self.read_stats()
            self.read_tendency()
        if now >= self.next_look:
            self.next_look = now + 0.25
            self.read_target(now)
        if now >= self.next_hp:
            self.next_hp = now + 0.25
            self.read_hp()
        self.maintain(now)

    def listening(self, combo):
        """Hotkeys work whatever window is in front, unless "Only in the game" is ticked: then the game or this app must be.
        A key typed in one of our own text boxes is not a hotkey."""
        if self.typing and types_text(combo):
            return False
        return not self.only_in_game or self.front() in (os.getpid(), getattr(self.mem, "pid", None))

    def read_hp(self):
        """Your HP and its maximum, for the Player tab (None when there is no character)."""
        try:
            ready = self.link == "attached" and in_level(self.mem)
            player = own_character(self.mem) if ready else None
            self.hp_now = tuple(self.mem.words(player + HP, 2)) if player else None
        except (CheatError, OSError):
            self.hp_now = None

    def read_target(self, now):
        """The locked-on enemy, in full while the Enemies tab or the Target window shows it. Otherwise only what has to
        be known all the time: every enemy's full meters, and for the game mod which enemy it is."""
        character = None
        try:
            ready = self.link == "attached" and in_level(self.mem)
            if ready and (self.target_watch or now >= self.next_learn):
                self.next_learn = now + 1.0
                self.target.learn()
            self.target_info = self.target.read() if ready and self.target_watch else None
            if self.target_info:
                character = self.target_info["character"]
            elif ready and not self.target_watch and (self.attacks.on() or self.hitboxes.running()):
                character = self.target.find()
            for effect in (self.target_info or {}).get("effects", ()):
                if effect[0] not in TARGET_STATUS and effect[0] not in self.seen_effects:
                    self.seen_effects.add(effect[0])      # for finding the bleed id and the like
                    log("target effect %d (state %d) is not named yet" % (effect[0], effect[1]))
        except (CheatError, OSError):
            self.target_info = None
        self.attacks.follow(character)

    def target_hp_pct(self, percent):
        try:
            if in_level(self.mem):
                self.say(self.target.set_hp_percent(percent))
        except (CheatError, OSError, ValueError) as e:
            self.say("Error: %s" % e)

    def target_hp(self, value):
        try:
            if in_level(self.mem):
                self.say(self.target.set_hp(value))
        except (CheatError, OSError, ValueError) as e:
            self.say("Error: %s" % e)

    def assign(self, action, combo):
        key = combo.split("+")[-1]
        if key != "Esc":
            new = "" if key in ("Delete", "Backspace") else combo
            for other in self.keys:
                if new and self.keys[other] == new:
                    self.keys[other] = ""      # one key, one action
            self.keys[action] = new
            save_keys(self.keys)
        self.capturing = None

    def wanted(self):
        """Is there anything to keep applied (or still to undo)?"""
        e = self.extras
        return bool(self.speed.wanted != 1 or self.speed.applied or any(s.active() for s in self.character_speeds()) or self.new_game.armed or self.new_items.armed or self.start_tendency.level
                    or any(e.refill.values()) or any(e.others.values()) or e.changed
                    or self.target.want["freeze"] or self.target.frozen
                    or self.cheats.active() or self.cheats.mine
                    or self.no_roll.want["roll"] or self.no_roll.applied
                    or self.infinite.want or self.noclip.active
                    or self.durability.want or any(self.immunity.want.values()))

    def read_stats(self):
        try:
            self.stats = (self.stat_editor.read()
                          if self.link == "attached" and in_level(self.mem) else None)
        except (CheatError, OSError):
            self.stats = None

    def apply_stats(self, changes):
        try:
            if in_level(self.mem):      # else it makes no sense: nothing happens
                self.say(self.stat_editor.apply(changes))
        except (CheatError, OSError) as e:
            self.say("Error: %s" % e)
        self.read_stats()
        self.stats_done += 1

    def set_all(self, level):
        message = self.tendency_editor.apply({key: level for key, _, _ in WORLDS})
        self.read_tendency()
        return message

    def read_tendency(self):
        try:
            self.tendency = (self.tendency_editor.read()
                             if self.link == "attached" and in_level(self.mem) else None)
        except (CheatError, OSError):
            self.tendency = None

    def add_item(self, item_id, count=1, kind=KIND_WEAPON):
        try:
            if not in_level(self.mem):
                raise CheatError("only in the game")
            self.say(add_weapon(self.mem, self.require_offline, item_id, count, kind))
        except (CheatError, OSError) as e:
            log("add item %08X %s x%s: %s" % (kind, item_id, count, e))
            self.say("Error: %s" % e)

    def my_hp(self, value):
        try:
            if not in_level(self.mem):
                raise CheatError("only in the game")
            self.say(set_hp_value(self.mem, self.require_offline, value))
        except (CheatError, OSError, ValueError) as e:
            self.say("Error: %s" % e)

    def learn_spell(self, spell_id):
        try:
            self.say(learn_spell(self.mem, self.require_offline, spell_id))
        except (CheatError, OSError) as e:
            log("learn spell %s: %s" % (spell_id, e))
            self.say("Error: %s" % e)

    def apply_tendency(self, changes):
        try:
            if in_level(self.mem):
                self.say(self.tendency_editor.apply(changes))
        except (CheatError, OSError) as e:
            self.say("Error: %s" % e)
        self.read_tendency()
        self.tendency_done += 1

    def maintain(self, now):
        # Nothing is written until the game is there and known to be offline.
        if self.link != "attached" or not self.console_ok or not self.wanted():
            return
        try:
            if now >= self.next_check:
                self.next_check = now + 10.0
                self.require_offline()
        except CheatError as e:
            if "ONLINE" in str(e):
                self.say("Error: %s" % e)
                self.all_off()
                self.noclip.stop()          # nothing more is written online, not even to land
                self.console_ok, self.console_error = False, str(e)
            else:
                self.next_check = now + 2.0
            return
        for message in (self.new_game.tick(now), self.new_items.tick(now), self.start_tendency.tick(now)):
            if message:
                self.say(message)
        # Each job on its own, so that one failing (a loading screen) does not stop the others.
        jobs = [self.speed.tick, self.no_roll.update]
        extras = self.extras
        if any(extras.refill.values()):
            jobs.append(extras.update_refill)
        if extras.others["kill"]:
            jobs.append(extras.update_kill)
        if (extras.others["ai"] or extras.changed) and now >= self.next_others:
            self.next_others = now + 0.5
            jobs.append(extras.update_others)
        if self.noclip.active:
            jobs.append(self.noclip.update)
        if self.durability.want:
            jobs.append(self.durability.update)
        if any(self.immunity.want.values()):
            jobs.append(self.immunity.update)
        if self.infinite.want and now >= self.next_items:
            self.next_items = now + InfiniteItems.EVERY
            jobs.append(self.infinite.update)
        if (self.target.want["freeze"] or self.target.frozen) and now >= self.next_target:
            self.next_target = now + 0.2
            jobs.append(self.target.update)
        if now >= self.next_speeds:
            self.next_speeds = now + CharacterSpeed.EVERY
            jobs += [s.update for s in self.character_speeds() if s.active()]
        if (self.cheats.active() or self.cheats.mine) and now >= self.next_cheats:
            self.next_cheats = now + 0.1   # loading screens clear the flags
            jobs.append(self.cheats.update)
        for job in jobs:
            try:
                job()
            except Refused as e:
                self.say("Error: %s" % e)
            except (CheatError, OSError):
                pass

    def loop(self):
        while self.running:
            try:
                self.step(time.monotonic())
            except Exception as e:                      # never die silently
                log("unexpected: %r" % e)
                self.say("Error: %r" % e)
                time.sleep(1.0)
            if self.noclip.active and self.link == "attached":
                PACER.wait(NoClip.PAUSE)
            else:
                time.sleep(0.008 if self.speed.wanted != 1 else 0.03)


# ---------------------------------------------------------------- updates

VERSION = "1.0.0"
UPDATE_REPO = "JeanSansTerre/Demons-Tools-Classic"
UPDATE_API = "https://api.github.com/repos/%s/releases/latest" % UPDATE_REPO
TEST_TAG = "latest-test"                  # the pre-release that every push to main replaces
TEST_API = "https://api.github.com/repos/%s/releases/tags/%s" % (UPDATE_REPO, TEST_TAG)
EXE_NAME = "Demons_Tools_Classic.exe"


class UpdateError(Exception):
    pass


def version_tuple(text):
    """'v1.2.3' (or '1.2.3-beta') -> (1, 2, 3); something with no numbers -> (). A test build, '1.2.3 test 10',
    gives (1, 2, 3, 10): after 1.2.3 and before 1.2.4."""
    return tuple(int(n) for n in re.findall(r"\d+", str(text).split("-")[0]))


def is_newer(latest, current):
    a, b = version_tuple(latest), version_tuple(current)
    if not a:
        return False
    size = max(len(a), len(b), 3)
    return a + (0,) * (size - len(a)) > b + (0,) * (size - len(b))


def parse_release(data):
    """What we need from GitHub's answer about a release: the exe is the only file of a release. The version is the
    tag or, for the test build, the one in brackets in its title."""
    tag = str(data.get("tag_name") or "")
    test = tag == TEST_TAG
    if test:
        found = re.search(r"\((\d[^)]*)\)", str(data.get("name") or ""))
        tag = found.group(1) if found else ""
    assets = data.get("assets") or []
    asset = (next((a for a in assets if str(a.get("name", "")).lower() == EXE_NAME.lower()), None)
             or next((a for a in assets if str(a.get("name", "")).lower().endswith(".exe")), None) or {})
    return {"version": tag.lstrip("vV"), "test": test,
            "notes": (data.get("body") or "").strip(),
            "page": data.get("html_url") or "https://github.com/%s/releases" % UPDATE_REPO,
            "exe_url": asset.get("browser_download_url"), "exe_size": asset.get("size"),
            "digest": asset.get("digest")}


def update_error_text(error):
    """Plain words for what went wrong."""
    import urllib.error
    if isinstance(error, urllib.error.HTTPError):
        if error.code == 404:
            return "No release has been published yet."
        if error.code in (403, 429):
            return "GitHub is limiting requests right now, try again later."
        return "GitHub answered with error %s." % error.code
    if isinstance(error, (urllib.error.URLError, OSError)) and not isinstance(error, UpdateError):
        return "Could not reach GitHub (%s)." % (getattr(error, "reason", None) or error)
    return str(error) or error.__class__.__name__


def fetch_release(url=UPDATE_API):
    import urllib.request
    request = urllib.request.Request(url, headers={
        "Accept": "application/vnd.github+json", "User-Agent": "Demons-Tools-Classic/" + VERSION})
    with urllib.request.urlopen(request, timeout=15) as reply:
        return parse_release(json.loads(reply.read().decode("utf-8")))


def fetch_newest(test_builds=False):
    """The latest release or, with test builds wanted, the latest test build when that is newer."""
    import urllib.error
    release = fetch_release()
    if test_builds:
        try:
            test = fetch_release(TEST_API)
        except urllib.error.HTTPError as e:
            if e.code != 404:                   # none yet, or just being replaced
                raise
        else:
            if is_newer(test["version"], release["version"]):
                return test
    return release


def download_file(url, path, size=None, digest=None):
    """Download one file from this project's GitHub page; check its size and checksum when GitHub gives them."""
    import hashlib
    import urllib.request
    if not str(url).lower().startswith(("https://github.com/%s/" % UPDATE_REPO).lower()):
        raise UpdateError("The download is not from this project's GitHub page.")
    request = urllib.request.Request(url, headers={"User-Agent": "Demons-Tools-Classic/" + VERSION})
    hasher, got = hashlib.sha256(), 0
    with urllib.request.urlopen(request, timeout=60) as reply, open(path, "wb") as out:
        while True:
            chunk = reply.read(65536)
            if not chunk:
                break
            out.write(chunk)
            hasher.update(chunk)
            got += len(chunk)
    if size and got != size:
        raise UpdateError("The download is incomplete (%d of %d bytes)." % (got, size))
    if digest and str(digest).startswith("sha256:") and hasher.hexdigest() != str(digest)[7:].lower():
        raise UpdateError("The download does not match its checksum.")


def old_copy_path(exe_path):
    return exe_path + ".old"


def swap_and_restart(exe_path, staged_path):
    """Put the new exe in place of the running one and start it. Windows lets a running program be renamed (not
    deleted), so: running exe -> .old, new exe -> its name, start it. The new copy waits for this one to close and
    removes the .old file on its next starts."""
    old = old_copy_path(exe_path)
    try:
        os.remove(old)                          # left over from an earlier update
    except OSError:
        pass
    if os.path.exists(old):
        old = "%s.%d.old" % (exe_path, int(time.time()))
    os.replace(exe_path, old)
    try:
        os.replace(staged_path, exe_path)
    except OSError:
        os.replace(old, exe_path)               # put the running one back so nothing is lost
        raise
    env = {k: v for k, v in os.environ.items() if not k.startswith("_PYI") and k != "_MEIPASS2"}
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"   # the new copy unpacks its own files
    flags = getattr(subprocess, "DETACHED_PROCESS", 0x8) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x200)
    subprocess.Popen([exe_path, "--after-update"], env=env, cwd=os.path.dirname(exe_path), creationflags=flags,
                     close_fds=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def remove_old_copies(exe_path):
    """Delete the .old files an update leaves behind (once the old program has closed)."""
    folder, name = os.path.split(exe_path)
    try:
        names = os.listdir(folder)
    except OSError:
        return
    for other in names:
        if other.startswith(name + ".") and other.endswith(".old"):
            try:
                os.remove(os.path.join(folder, other))
            except OSError:
                pass


def install_update(release):
    """Download the new exe next to the running one (as <name>.new), swap it in and start it. Only for the built
    exe: the window closes afterwards."""
    if release.get("test"):                     # it may have been replaced since the check, and its file with it
        import urllib.error
        try:
            release = fetch_release(TEST_API)
        except urllib.error.HTTPError as e:
            if e.code == 404:
                raise UpdateError("The test build is being replaced, try again in a minute.")
            raise
    if not release.get("exe_url"):
        raise UpdateError("The release has no %s to download." % EXE_NAME)
    staged = os.path.join(APP_DIR, EXE_NAME + ".new")
    try:
        download_file(release["exe_url"], staged, release.get("exe_size"), release.get("digest"))
        with open(staged, "rb") as f:
            if f.read(2) != b"MZ":
                raise UpdateError("The download is not a Windows program.")
    except PermissionError:
        raise UpdateError("This folder is not writable. Move the program to a folder you can write to, or run it as administrator.")
    except Exception:
        try:
            os.remove(staged)
        except OSError:
            pass
        raise
    swap_and_restart(sys.executable, staged)
    log("update to %s staged, restarting" % release["version"])


# ---------------------------------------------------------------- window

BANNER_RED = "#6e1c1c"                    # the window's own title bar (Windows 11)
# the window around the tabs is darker than the tabs' contents, so the boxes stand out from the bottom row
COLOURS = {"bg": "#0f0f0f", "card": "#1d1d1b", "panel": "#2e2e2b", "hi": "#44443f", "text": "#f0e5d1",
           "muted": "#8f8878", "red": "#9a2b2b", "underline": "#d03a3a", "gold": "#d9b26a", "field": "#0c0c0c", "line": "#5b574d"}


# the box above the game mod's Install button
MOD_INFO = (("What it is", "A small optional add-on that runs inside the game, through Soulbrandt's own Mods window. "
                           "The game stays offline while it is on."),
            ("Debug tab", "Shows hitboxes, hurtboxes, map collision, navmesh, event triggers, enemy paths, sight and sounds, "
                          "and hides the map, objects, characters or effects."),
            ("Enemies tab", "Makes the locked-on enemy repeat an attack, or do the one you pick."),
            ("Turn it on", "After Install, start Soulbrandt and open Mods (F1). Under Plugins, choose demons_tools_classic.dll, "
                           "then I trust it and Restart now. Soulbrandt asks again when an update changes the mod."))


class PickList:
    """A list box (with a scroll bar) that stands in for a drop-down: configure(values=[...]) fills it, and the
    StringVar follows the clicked line (and the line follows the variable)."""
    def __init__(self, tk, ttk, parent, var, height=10, width=30, on_pick=None, scroll=True):
        self.var, self.on_pick, self.values = var, on_pick, []
        self.frame = ttk.Frame(parent)
        self.box = tk.Listbox(self.frame, height=height, width=width, exportselection=False, activestyle="none")
        self.box.pack(side="left", fill="both", expand=True)
        if scroll:
            bar = ttk.Scrollbar(self.frame, orient="vertical", command=self.box.yview)
            self.box.configure(yscrollcommand=bar.set)
            bar.pack(side="right", fill="y")
        self.box.bind("<<ListboxSelect>>", self.picked)
        var.trace_add("write", lambda *_: self.show())

    def configure(self, values=None, **_):
        if values is not None:
            self.values = list(values)
            self.box.delete(0, "end")
            if self.values:
                self.box.insert("end", *self.values)
            self.show()

    def picked(self, _event=None):
        chosen = self.box.curselection()
        if chosen:
            name = self.values[chosen[0]]
            if name != self.var.get():
                self.var.set(name)
            if self.on_pick:
                self.on_pick()

    def show(self):
        name = self.var.get()
        self.box.selection_clear(0, "end")
        if name in self.values:
            at = self.values.index(name)
            self.box.selection_set(at)
            self.box.see(at)


class Window:
    def __init__(self, tk, ttk, root, engine, choose_file=None, launch=start_game):
        self.tk, self.ttk, self.root, self.engine = tk, ttk, root, engine
        self.choose_file, self.launch = choose_file, launch
        self.settings = load_settings()
        self.started = False
        self.checks, self.closing = {}, False
        self.labels = {a: l for a, l, _, _ in ACTIONS}
        self.key_labels = {a: tk.StringVar() for a in self.labels}
        for old in ("start_ng_on", "start_weapon_on", "start_tendency"):       # the start switches begin off at every launch
            self.settings.pop(old, None)
        root.title("Demon's Tools Classic")
        self.apply_style()
        root.resizable(False, False)
        outer = ttk.Frame(root, padding=(10, 6), style="Outer.TFrame")
        outer.grid()

        # the top, like Tools of P: a large icon and title with the connection under it, version and updates at the right
        head = ttk.Frame(outer, style="Outer.TFrame")
        head.grid(row=0, column=0, sticky="ew")
        head.columnconfigure(1, weight=1)
        scale = root.winfo_fpixels("1i") / 96 if self.title_font else 1
        try:
            size = min((36, 45, 54, 72), key=lambda n: abs(n - 36 * scale))
            self.header_icon = tk.PhotoImage(file=header_file("icon%d.png" % size))
            tk.Label(head, image=self.header_icon, bg=COLOURS["bg"], bd=0).grid(row=0, column=0, rowspan=2, padx=(0, 10))
        except Exception as e:
            log("header icon not shown: %s" % e)
        title = tk.Label(head, text="Demon's Tools Classic", bg=COLOURS["bg"], fg=COLOURS["gold"], bd=0, padx=0, pady=0)
        if self.title_font:
            title.configure(font=(self.title_font, -round(25 * scale)))          # below 0: pixels
        title.grid(row=0, column=1, sticky="w")
        updates = ttk.Frame(head, style="Outer.TFrame")
        updates.grid(row=0, column=2, sticky="e")
        self.build_updater(updates)
        state = ttk.Frame(head, style="Outer.TFrame")
        state.grid(row=1, column=1, columnspan=2, sticky="w")
        self.link = tk.StringVar(value=LINKS[engine.link][0])
        self.link_label = ttk.Label(state, textvariable=self.link, foreground=LINKS[engine.link][1], style="Outer.TLabel")
        self.link_label.pack(side="left", padx=(0, 10))
        self.info = tk.StringVar(value=engine.info)
        self.info_label = ttk.Label(state, textvariable=self.info, wraplength=300, foreground=COLOURS["muted"], style="Outer.TLabel")
        self.info_label.pack(side="left")
        self.head = head
        bar = ttk.Frame(outer, style="Outer.TFrame")
        bar.grid(row=2, column=0, sticky="ew", pady=(6, 4))
        ttk.Button(bar, text="Start game", command=self.start).pack(side="left", padx=(0, 6))
        self.action_button(bar, "to_title", width=None).pack(side="left", padx=(0, 6))
        self.on_top = tk.BooleanVar(value=bool(self.settings.get("on_top")))
        ttk.Checkbutton(bar, text="Always on top", variable=self.on_top, style="Outer.TCheckbutton",
                        command=self.on_top_picked).pack(side="left", padx=(6, 0))
        if self.on_top.get():
            root.attributes("-topmost", True)
        ttk.Button(bar, text="Disable all", command=lambda: self.send("all_off", None)).pack(side="right")

        holder = ttk.Frame(outer, style="Outer.TFrame")
        holder.grid(row=3, column=0, sticky="ew")
        holder.columnconfigure(0, weight=1)
        tab_bar = ttk.Frame(holder, style="Outer.TFrame")
        tab_bar.grid(row=0, column=0, sticky="w")
        book = self.book = ttk.Notebook(holder)
        book.grid(row=1, column=0, sticky="ew")
        try:
            ttk.Style().layout("TNotebook.Tab", [])          # the tab buttons are drawn below instead: framed, equal, a gap apart
        except Exception:
            pass
        self.tabs = {}
        for name in TABS:
            frame = ttk.Frame(book, padding=(8, 6))
            frame.columnconfigure(0, weight=1)               # the boxes fill the tab's width
            book.add(frame, text=name)
            self.tabs[name] = frame
        self.catalogs = item_catalogs()
        self.owner = dict((name, group) for group, names in self.catalogs.items() for name in names)
        self.base_ids = dict(self.catalogs["Weapon"], **self.catalogs["Arrow / Bolt"])
        self.speed_boxes, self.shown_speeds = {}, {}            # by action: the number typed, the one shown
        self.build_cheats(self.tabs["Cheats"])
        self.build_player(self.tabs["Player"])
        self.build_enemies(self.tabs["Enemies"])
        self.build_world(self.tabs["World"])
        self.build_warps(self.tabs["Warps"])
        self.build_items(self.tabs["Items"])
        self.build_menus(self.tabs["Menus"])
        self.build_debug(self.tabs["Debug"])
        self.build_hotkeys(self.tabs["Hotkeys"])
        self.build_settings(self.tabs["Settings"])
        self.show_hitboxes()
        self.tab_buttons = {}
        for index, name in enumerate(TABS):
            self.tab_buttons[name] = self.tab_button(
                tab_bar, name, lambda i=index: book.select(i), lambda hover=None: self.paint_tabs(book, hover), COLOURS["bg"], 9, 3)
        book.bind("<<NotebookTabChanged>>", lambda e: self.paint_tabs(book))
        self.paint_tabs(book)

        self.message = tk.StringVar(value="")                # the bottom: what just happened
        ttk.Label(outer, textvariable=self.message, wraplength=600, justify="left",
                  foreground="#8a8a8a", style="Outer.TLabel").grid(
            row=4, column=0, sticky="w", pady=(4, 0))
        root.bind_all("<FocusIn>", self.focus_moved, add="+")
        root.bind_all("<FocusOut>", self.focus_moved, add="+")
        root.bind_all("<Button-1>", self.clicked, add="+")
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.pos_seen = {}
        self.place_window(root, "main_position")
        root.after(100, lambda: self.style_title_bar(root))         # once the window exists
        root.after(700, lambda: self.style_title_bar(root))
        self.started = True
        self.target_shown = False
        self.refresh()
        if self.update_start.get() and getattr(sys, "frozen", False):
            root.after(1500, lambda: self.update_busy or self.update_found or self.update_job("startup", ""))

    def on_top_picked(self):
        self.root.attributes("-topmost", self.on_top.get())
        self.keep_setting("on_top", self.on_top.get())

    def keep_setting(self, name, value):
        self.settings[name] = value
        save_settings(self.settings)

    def focus_moved(self, event):
        """Tells the engine when you are typing in one of our text boxes, so that those keys aren't hotkeys."""
        try:
            field = event.widget.winfo_class() in ("TEntry", "TSpinbox", "Entry", "Spinbox")
        except Exception:               # a drop-down list's own window has no object
            field = False
        self.engine.typing = field and str(event.type) == "FocusIn"

    def clicked(self, event):
        """A click outside the text boxes leaves the one you were typing in: hotkeys work again."""
        try:
            if event.widget.winfo_class() in ("Frame", "Label", "TFrame", "TLabel", "TLabelframe", "TButton", "TCheckbutton"):
                event.widget.winfo_toplevel().focus_set()
        except Exception:
            pass

    # ------------------------------------------------------------ the tabs

    def action_row(self, parent, row, action, pady=0):
        """One action on its own line: a tick (with the number it applies, for speed and no clip) or a button.
        Hotkeys are set on the Hotkeys tab."""
        tk, ttk = self.tk, self.ttk
        label = self.labels[action]
        if action in self.engine.speeds or action == "noclip":
            box = ttk.Frame(parent)
            box.grid(row=row, column=0, columnspan=3, sticky="w", pady=pady)
            self.checks[action] = tk.BooleanVar(value=False)
            ttk.Checkbutton(box, text=label, variable=self.checks[action],
                            command=lambda a=action: self.send("action", (a,))).pack(side="left")
            if action != "noclip":
                self.speed_boxes[action] = tk.StringVar(value="%.2f" % self.engine.speeds[action].chosen)
                picked = lambda event=None, a=action: self.speed_picked(a)
                spin = ttk.Spinbox(box, textvariable=self.speed_boxes[action], width=6, justify="center",
                                   values=["%.2f" % v for v in SPEED_CHOICES], command=picked)
                spin.pack(side="left", padx=6)
                spin.bind("<Return>", picked)
                spin.bind("<FocusOut>", picked)
            else:
                self.noclip_speed, self.shown_noclip = tk.StringVar(value="%g" % self.engine.noclip.speed), None
                spin = ttk.Spinbox(box, textvariable=self.noclip_speed, width=4, justify="center",
                                   from_=NoClip.SPEED_RANGE[0], to=NoClip.SPEED_RANGE[1], increment=1,
                                   command=self.noclip_speed_picked)
                spin.pack(side="left", padx=(6, 2))
                ttk.Label(box, text="m/s").pack(side="left")
                spin.bind("<Return>", self.noclip_speed_picked)
                spin.bind("<FocusOut>", self.noclip_speed_picked)
        elif action in CHECKS:
            self.checks[action] = tk.BooleanVar(value=False)
            ttk.Checkbutton(parent, text=label, variable=self.checks[action],
                            command=lambda a=action: self.send("action", (a,))).grid(
                row=row, column=0, columnspan=3, sticky="w", pady=pady)
        else:
            ttk.Button(parent, text=label, width=28, command=lambda a=action: self.send("action", (a,))).grid(
                row=row, column=0, columnspan=3, sticky="w", pady=pady)

    def box(self, parent, title, top=8):
        """A group: its heading with a line after it, as wide as its column, below what is already there. No frame, so that
        it takes little room, like the two other tools."""
        ttk = self.ttk
        group = ttk.Frame(parent)
        group.pack(fill="x", pady=(top if parent.pack_slaves() else 0, 0))
        head = ttk.Frame(group)
        head.pack(fill="x", pady=(0, 2))
        ttk.Label(head, text=title, style="Heading.TLabel").pack(side="left")
        ttk.Frame(head, height=1, style="Line.TFrame").pack(side="left", fill="x", expand=True, padx=(8, 0), pady=(3, 0))
        box = ttk.Frame(group)
        box.pack(fill="x")
        return box

    def two_columns(self, frame):
        """Two equal columns side by side."""
        columns = []
        for place in (0, 1):
            frame.columnconfigure(place, weight=1, uniform="half")
            columns.append(self.ttk.Frame(frame))
            columns[-1].grid(row=0, column=place, sticky="new", padx=(14 * place, 0))
        return columns

    def ticks(self, parent, actions, columns=1, texts={}):
        """Tick boxes, filled row by row."""
        for index, action in enumerate(actions):
            self.checks[action] = self.tk.BooleanVar(value=False)
            self.ttk.Checkbutton(parent, text=texts.get(action, self.labels[action]), variable=self.checks[action],
                                 command=lambda a=action: self.send("action", (a,))).grid(
                row=index // columns, column=index % columns, sticky="w", padx=(0, 12))

    def note(self, parent, text, wrap=600):
        return self.ttk.Label(parent, text=text, foreground="#8a8a8a", wraplength=wrap, justify="left")

    def action_button(self, parent, action, width=8, text=None):
        text = text or {"tgt_kill": "Kill"}.get(action, self.labels[action])
        return self.ttk.Button(parent, text=text, width=width, command=lambda: self.send("action", (action,)))

    def build_hotkeys(self, frame):
        """Every action with its key on a button: click it to choose another. The one place where keys are chosen. One
        small tab per page (KEY_PAGES), drawn like the main tabs; a long page has two columns."""
        tk, ttk = self.tk, self.ttk
        top = ttk.Frame(frame)
        top.grid(row=0, column=0, sticky="w")
        self.hotkeys = tk.BooleanVar(value=True)
        ttk.Checkbutton(top, text="Hotkeys enabled", variable=self.hotkeys,
                        command=lambda: self.send("hotkeys", self.hotkeys.get())).pack(side="left", padx=(0, 16))
        self.only_in_game = tk.BooleanVar(value=self.engine.only_in_game)
        ttk.Checkbutton(top, text="Only in the game", variable=self.only_in_game,
                        command=self.only_in_game_picked).pack(side="left", padx=(0, 16))
        self.note(frame, "Click a key to change it, then press the new one. Esc cancels, Backspace or Delete clears it.", 660).grid(
            row=1, column=0, sticky="w", pady=(4, 0))
        bar = ttk.Frame(frame)
        bar.grid(row=2, column=0, sticky="w", pady=(4, 0))
        stack = ttk.Frame(frame, padding=(0, 6, 0, 0))
        stack.grid(row=3, column=0, sticky="nsew")
        groups = [g for g in KEY_PAGES if any(grp == g for _, _, grp, _ in ACTIONS)]
        self.key_pages, self.key_tab_buttons = {}, {}
        for group in groups:
            page = ttk.Frame(stack)
            page.grid(row=0, column=0, sticky="nw")
            actions = [a for a, _, g, _ in ACTIONS if g == group]
            lines = (len(actions) + 1) // 2 if len(actions) > 10 else len(actions)       # top to bottom, then the next column
            for index, action in enumerate(actions):
                line, side = index % lines, 2 * (index // lines)
                ttk.Label(page, text=self.labels[action], width=23).grid(row=line, column=side, sticky="w", padx=(20 if side else 0, 0))
                ttk.Button(page, textvariable=self.key_labels[action], width=14, takefocus=False, style="Key.TButton",
                           command=lambda a=action: self.send("capture", a)).grid(row=line, column=side + 1, pady=(0, 1))
            self.key_pages[group] = page
        for group in groups:
            self.key_tab_buttons[group] = self.tab_button(
                bar, group, lambda g=group: self.show_key_page(g), self.paint_key_tabs, COLOURS["card"], 9, 3)
        self.show_key_page(groups[0] if groups else None)

    def only_in_game_picked(self):
        self.engine.only_in_game = self.only_in_game.get()
        self.keep_setting("hotkeys_only_in_game", self.only_in_game.get())

    def show_key_page(self, group):
        """Show one page only: the others are taken off the screen (a shorter page would not cover a longer one)."""
        self.key_page = group
        for name, page in self.key_pages.items():
            if name == group:
                page.grid(row=0, column=0, sticky="nw")
            else:
                page.grid_remove()
        self.paint_key_tabs()

    def paint_key_tabs(self, hover=None):
        self.paint_tab_row(self.key_tab_buttons, self.key_page, hover)

    def tab_button(self, parent, text, click, paint, back, padx, pady):
        """One tab: its name and a line under it, drawn by paint_tab_row. Gives back both."""
        tk = self.tk
        tab = tk.Frame(parent, bg=back, cursor="hand2")
        tab.pack(side="left")
        label = tk.Label(tab, text=text, padx=padx, pady=pady, bg=back, font=self.tab_font)
        label.pack()
        line = tk.Frame(tab, height=3, bg=back)
        line.pack(fill="x", padx=max(0, padx - 4))
        for part in (tab, label, line):
            part.bind("<Button-1>", lambda e: click())
        tab.bind("<Enter>", lambda e: paint(hover=text))
        tab.bind("<Leave>", lambda e: paint())
        return label, line

    def paint_tab_row(self, tabs, chosen, hover=None):
        """The chosen tab is bright, with a red line under it; the one pointed at is bright; the others are dim."""
        for name, (label, line) in tabs.items():
            label.configure(fg="#ffffff" if name == chosen else COLOURS["text"] if name == hover else COLOURS["muted"])
            line.configure(bg=COLOURS["underline"] if name == chosen else label.cget("bg"))

    def build_cheats(self, frame):
        """What you tick and leave on."""
        left, right = self.two_columns(frame)
        self.ticks(self.box(left, "You"), ("no_death", "no_damage", "one_hit", "no_roll", "stamina", "mp", "inf_items", "no_wear", "poise"))
        self.ticks(self.box(left, "Everyone (you and enemies)"), ("all_death", "all_damage"))
        self.ticks(self.box(left, "Enemies"), ("ai_off",))
        box = self.box(right, "Movement and speed")
        self.action_row(box, 0, "noclip")
        self.note(box, "Left stick to fly, right trigger up, left trigger down.", 300).grid(row=1, column=0, sticky="w", pady=(0, 2))
        for line, action in enumerate(("speed", "my_speed", "enemy_speed", "freeze"), 2):
            self.action_row(box, line, action, pady=1)
        self.ticks(self.box(right, "Status immunity"), ["no_" + name for name in AILMENTS], columns=3,
                   texts={"no_" + name: name.capitalize() for name in AILMENTS})
        self.build_new_game(self.box(right, "New game"))

    def build_player(self, frame):
        tk, ttk = self.tk, self.ttk
        page = ttk.Frame(frame)
        page.grid(row=0, column=0, sticky="ew")
        box = self.box(page, "Status")
        ttk.Label(box, text="HP").grid(row=0, column=0, sticky="w", padx=(0, 10))
        row = ttk.Frame(box)
        row.grid(row=0, column=1, sticky="w")
        self.my_hp = tk.StringVar(value="")
        self.hp_hold = self.hp_editing = 0
        self.hp_field = ttk.Spinbox(row, textvariable=self.my_hp, width=8, justify="right", from_=1, to=9999,
                                    command=self.set_my_hp)            # the arrows, like the stats
        self.hp_field.pack(side="left", padx=(0, 4))
        self.hp_field.bind("<Return>", self.set_my_hp)
        self.hp_field.bind("<FocusOut>", self.set_my_hp)
        self.hp_field.bind("<Key>", lambda e: setattr(self, "hp_editing", 1))
        self.hp_max = tk.StringVar(value="")
        ttk.Label(row, textvariable=self.hp_max, width=7).pack(side="left")                              # "/ 659"
        self.action_button(row, "hp_full").pack(side="left", padx=(8, 4))
        self.action_button(row, "hp_low").pack(side="left", padx=(0, 4))
        self.action_button(row, "body_form", width=12).pack(side="left")
        self.stat_vars, self.stat_shown = {}, {}
        self.stats_sent = 0
        ttk.Label(box, text="Souls").grid(row=1, column=0, sticky="w", padx=(0, 10), pady=(6, 0))
        self.stat_vars["souls"], self.stat_shown["souls"] = tk.StringVar(value=""), ""
        field = ttk.Entry(box, textvariable=self.stat_vars["souls"], width=12, justify="right")
        field.grid(row=1, column=1, sticky="w", pady=(6, 0))
        field.bind("<Return>", self.apply_stats)
        field.bind("<FocusOut>", self.apply_stats)

        box = self.box(page, "Stats")
        self.level = tk.StringVar(value="Load a character to see its stats")
        ttk.Label(box, textvariable=self.level).grid(row=0, column=0, columnspan=4, sticky="w", pady=(0, 4))
        for index, (key, label, _) in enumerate(STATS):
            line, col = 1 + index % 4, 0 if index < 4 else 2
            ttk.Label(box, text=label).grid(row=line, column=col, sticky="w", padx=(0, 10))
            self.stat_vars[key], self.stat_shown[key] = tk.StringVar(value=""), ""
            field = ttk.Spinbox(box, textvariable=self.stat_vars[key], width=8, justify="right",
                                from_=1, to=99, command=self.apply_stats)    # the arrows
            field.grid(row=line, column=col + 1, sticky="w", pady=1, padx=(0, 28))
            field.bind("<Return>", self.apply_stats)
            field.bind("<FocusOut>", self.apply_stats)

        box = self.box(page, "Equipment")
        for line, hand in enumerate(("right", "left")):
            ttk.Label(box, text="%s hand" % hand.capitalize()).grid(row=line, column=0, sticky="w", padx=(0, 12))
            for place, what in enumerate(("repair", "break"), 1):
                self.action_button(box, "%s_%s" % (what, hand), text=what.capitalize(), width=10).grid(
                    row=line, column=place, padx=(0, 6), pady=1)
        box = self.box(page, "Position")
        for action in ("save_pos", "load_pos"):
            self.action_button(box, action, width=16).pack(side="left", padx=(0, 6))
        self.note(page, "Changes are saved by the game: back up your save first.").pack(anchor="w", pady=(6, 0))

    def build_enemies(self, frame):
        tk, ttk = self.tk, self.ttk
        page = ttk.Frame(frame)
        page.grid(row=0, column=0, sticky="ew")
        box = self.box(page, "Locked-on target")
        box.columnconfigure(1, weight=1)                 # each bar beside its number, so the tab stays short
        self.main_text = tk.StringVar(value="Not locked on")
        top = ttk.Frame(box)
        top.grid(row=0, column=0, columnspan=2, sticky="ew")
        ttk.Label(top, textvariable=self.main_text).pack(side="left", padx=(0, 16))
        self.main_fx = {}
        for name in dict.fromkeys(TARGET_STATUS.values()):
            shown = tk.StringVar(value="")
            ttk.Label(top, textvariable=shown, font=("Segoe UI", 10, "bold"), foreground=STATUS_COLOURS[name], width=10).pack(side="left")
            self.main_fx[name] = shown
        self.main_bars = {}
        for row, name in enumerate(TARGET_BARS):
            label = tk.StringVar(value=name)
            ttk.Label(box, textvariable=label, width=60 if name == "Poise" else 26).grid(
                row=1 + row, column=0, columnspan=2 if name == "Poise" else 1, sticky="w")
            if name == "Poise":         # text only
                self.main_bars[name] = (label, None, None)
                continue
            bar = tk.Canvas(box, width=BAR_WIDTH, height=12, bg="#2b2b2b", highlightthickness=0)
            bar.grid(row=1 + row, column=1, sticky="ew")          # stretches with the window
            fill = bar.create_rectangle(0, 0, 0, 12, width=0, fill=BAR_COLOURS[name])
            self.main_bars[name] = (label, bar, fill)
        self.target_window = None

        box = self.box(page, "Set its HP")
        steps = ttk.Frame(box)
        steps.pack(fill="x")
        for text, percent in (("Full", 100), ("75%", 75), ("50%", 50), ("25%", 25)):
            ttk.Button(steps, text=text, width=4,
                       command=lambda p=percent: self.send("target_hp_pct", p)).pack(side="left", fill="x", expand=True, padx=(0, 4))
        self.action_button(steps, "tgt_kill", width=4).pack(side="left", fill="x", expand=True)
        hp = ttk.Frame(box)
        hp.pack(fill="x", pady=(6, 0))
        self.target_hp = tk.StringVar()
        entry = ttk.Spinbox(hp, textvariable=self.target_hp, width=10, justify="right", from_=0, to=9999999,
                            command=self.target_set_hp)                       # the arrows, like the stats
        entry.pack(side="left", padx=(0, 4))
        ttk.Button(hp, text="Set HP", width=8, command=self.target_set_hp).pack(side="left")
        entry.bind("<Return>", lambda e: self.target_set_hp())
        self.checks["tgt_freeze"] = tk.BooleanVar(value=False)
        ttk.Checkbutton(hp, text=self.labels["tgt_freeze"], variable=self.checks["tgt_freeze"],
                        command=lambda: self.send("action", ("tgt_freeze",))).pack(side="right")

        box = self.box(page, "Repeat last action")
        box.columnconfigure(1, weight=1)
        self.action_row(box, 0, "atk_repeat")
        self.action_button(box, "atk_pick", width=16).grid(row=0, column=2, sticky="e")
        ttk.Label(box, text="Attack").grid(row=1, column=0, sticky="w", pady=(6, 0))
        self.attack, self.attack_ids, self.attack_names = tk.StringVar(value=OWN_CHOICE), [0], [OWN_CHOICE]
        self.attack_list = ttk.Combobox(box, textvariable=self.attack, state="readonly", values=[OWN_CHOICE])
        self.attack_list.grid(row=1, column=1, columnspan=2, sticky="ew", padx=(6, 0), pady=(6, 0))
        self.attack_list.bind("<<ComboboxSelected>>", self.attack_picked)
        self.attack_text = tk.StringVar(value="")
        ttk.Label(box, textvariable=self.attack_text, foreground="#8a8a8a", wraplength=560, justify="left").grid(
            row=2, column=0, columnspan=3, sticky="w", pady=(6, 0))
        box = self.box(page, "Target window")
        ttk.Button(box, text="Show or hide", width=16, command=self.open_target).pack(side="left", padx=(0, 10))
        self.note(box, "These bars in a small window that stays on top of the game.").pack(side="left")

    def attack_picked(self, event=None):
        self.send("attack", self.attack_ids[max(0, self.attack_list.current())])

    def show_attacks(self):
        """The attacks seen on the locked-on enemy, and the one it was told to do."""
        attacks = self.engine.attacks
        self.attack_text.set(attacks.text())
        if not self.engine.commands.empty():
            return                                  # your pick is still under way
        known = attacks.told["attacks"] if attacks.told else {}
        ids, names = [0] + list(known), [OWN_CHOICE] + list(known.values())
        if (ids, names) != (self.attack_ids, self.attack_names):
            self.attack_ids, self.attack_names = ids, names
            self.attack_list.configure(values=names)
        name = known.get(attacks.current(), OWN_CHOICE)
        if self.attack.get() != name:
            self.attack.set(name)

    def build_warps(self, frame):
        """Worlds on the left, their places on the right."""
        tk, ttk = self.tk, self.ttk
        engine = self.engine
        self.destination = tk.StringVar(value=engine.destination)
        self.shown_spots, self.shown_destination = engine.spots_changed, engine.destination
        self.warp_group = tk.StringVar(value=self.group_of(engine.destination))
        lists = ttk.Frame(frame)
        lists.grid(row=0, column=0, sticky="ew")
        groups = PickList(tk, ttk, lists, self.warp_group, height=14, width=26, on_pick=self.show_places, scroll=False)
        groups.frame.pack(side="left", padx=(0, 8))
        groups.configure(values=[name for name, _ in WARP_GROUPS] + [OWN_SPOTS])
        self.places = PickList(tk, ttk, lists, self.destination, height=14, width=40,
                               on_pick=lambda: self.send("destination", self.destination.get()))
        self.places.frame.pack(side="left", fill="both", expand=True)
        self.places.box.bind("<Double-Button-1>", self.place_double_clicked)
        self.show_places()
        row = ttk.Frame(frame)
        row.grid(row=1, column=0, sticky="ew", pady=(8, 0))
        self.action_button(row, "warp", width=12).pack(side="left", padx=(0, 8))
        ttk.Label(row, text="to").pack(side="left", padx=(0, 4))
        ttk.Label(row, textvariable=self.destination, foreground=COLOURS["gold"]).pack(side="left")
        self.note(frame, "Or double-click a place. Boss and story progress stay as they are.").grid(
            row=2, column=0, sticky="w", pady=(4, 0))
        page = ttk.Frame(frame)
        page.grid(row=3, column=0, sticky="ew", pady=(8, 0))
        box = self.box(page, OWN_SPOTS)
        self.spot_name = tk.StringVar(value="")
        ttk.Entry(box, textvariable=self.spot_name, width=34).grid(row=0, column=0, padx=(0, 6))
        ttk.Button(box, text="Save here", width=10,
                   command=lambda: self.send("save_spot", self.spot_name.get())).grid(row=0, column=1, padx=(0, 6))
        ttk.Button(box, text="Delete", width=8,
                   command=lambda: self.send("delete_spot", self.destination.get())).grid(row=0, column=2)
        self.note(box, "Stand where you want to come back to, type a name and save. Delete removes the chosen spot.").grid(
            row=1, column=0, columnspan=3, sticky="w", pady=(4, 0))

    def group_of(self, name):
        """The line of the left list a place belongs to."""
        return next((group for group, starts in WARP_GROUPS if name.startswith(starts)), OWN_SPOTS)

    def show_places(self):
        self.places.configure(values=[name for name in self.place_names() if self.group_of(name) == self.warp_group.get()])

    def place_double_clicked(self, event=None):
        if self.places.values:                      # an empty list has nothing under the mouse
            self.send("destination", self.destination.get())
            self.send("action", ("warp",))

    def build_items(self, frame):
        tk, ttk = self.tk, self.ttk
        self.kind = tk.StringVar(value=KIND_NAMES[0][0])
        self.weapon = tk.StringVar(value=next(iter(self.catalogs["Weapon"])))
        self.infusion, self.upgrade = tk.StringVar(), tk.StringVar()
        self.amount, self.weapon_filter = tk.StringVar(value="1"), tk.StringVar(value="")
        frame.columnconfigure(0, weight=0)
        frame.columnconfigure(1, weight=1)
        left = ttk.Frame(frame)
        left.grid(row=0, column=0, sticky="nw", padx=(0, 10))
        right = ttk.Frame(frame)
        right.grid(row=0, column=1, sticky="nw")
        top = ttk.Frame(left)
        top.pack(anchor="w")
        search = ttk.Entry(top, textvariable=self.weapon_filter, width=16)
        search.pack(side="left")
        search.bind("<KeyRelease>", self.weapon_filtered)
        ttk.Button(top, text="Clear", width=6, command=self.search_cleared).pack(side="left", padx=(4, 0))
        ttk.Label(left, text="Search everything", foreground="#8a8a8a").pack(anchor="w")
        self.kinds = PickList(tk, ttk, left, self.kind, height=16, width=22, on_pick=self.kind_chosen, scroll=False)
        self.kinds.frame.pack(anchor="w", pady=(6, 0))
        self.kinds.configure(values=[name for name, _ in KIND_NAMES])
        self.weapon_box = PickList(tk, ttk, right, self.weapon, height=19, width=40, on_pick=self.weapon_chosen)
        self.weapon_box.frame.pack(anchor="w")
        self.weapon_box.configure(values=list(self.catalogs["Weapon"]))
        low = ttk.Frame(frame)
        low.grid(row=1, column=0, columnspan=2, sticky="w", pady=(8, 0))
        ttk.Label(low, text="Infusion").grid(row=0, column=0, sticky="w")
        self.infusion_box = ttk.Combobox(low, textvariable=self.infusion, state="readonly", width=14)
        self.infusion_box.grid(row=0, column=1, sticky="w", padx=(4, 12))
        self.infusion_box.bind("<<ComboboxSelected>>", self.infusion_chosen)
        ttk.Label(low, text="Upgrade").grid(row=0, column=2, sticky="w")
        self.upgrade_box = ttk.Combobox(low, textvariable=self.upgrade, state="readonly", width=5)
        self.upgrade_box.grid(row=0, column=3, sticky="w", padx=(4, 0))
        row = ttk.Frame(frame)
        row.grid(row=2, column=0, columnspan=2, sticky="w", pady=(6, 0))
        ttk.Label(row, text="Amount").pack(side="left")
        ttk.Spinbox(row, textvariable=self.amount, width=8, justify="right", from_=1, to=MAX_AMMO).pack(side="left", padx=(6, 12))
        ttk.Button(row, text="Give", width=12, command=self.weapon_picked).pack(side="left")
        ttk.Label(frame, text="Offline only. Back up your save first.",
                  foreground="#8a8a8a").grid(row=3, column=0, columnspan=2, sticky="w", pady=(6, 0))
        self.weapon_chosen()

    def build_menus(self, frame):
        tk, ttk = self.tk, self.ttk
        page = ttk.Frame(frame)
        page.grid(row=0, column=0, sticky="ew")
        self.shop = tk.StringVar(value=self.engine.shop)
        shops = self.box(page, "Shops and teachers")
        self.shop_box = PickList(tk, ttk, shops, self.shop, height=len(SHOPS), width=40, scroll=False,
                                 on_pick=lambda: self.send("shop", self.shop.get()))
        self.shop_box.frame.pack(fill="x")
        self.shop_box.configure(values=[name for name, _, _ in SHOPS])
        self.shop_box.box.bind("<Double-Button-1>", lambda e: self.send("action", ("open_shop",)))
        self.action_button(shops, "open_shop", width=17, text="Open").pack(anchor="w", pady=(6, 0))
        for title, actions in (("Storage", ("take_items", "store_items")),
                               ("Blacksmith", ("repair_menu", "upgrade_boldwin", "upgrade_ed")),
                               ("Level up, spells and miracles", ("level_up", "memorize_spells", "memorize_miracles"))):
            box = self.box(page, title)
            for action in actions:
                self.action_button(box, action, width=17).pack(side="left", padx=(0, 6))
        self.note(page, "Opens the game's own menu, wherever you are, with everything a merchant ever sells.").pack(anchor="w", pady=(6, 0))

    def build_world(self, frame):
        tk, ttk = self.tk, self.ttk
        page = ttk.Frame(frame)
        page.grid(row=0, column=0, sticky="ew")
        box = self.box(page, "World tendency")
        self.world_vars, self.world_values, self.tendency_sent = {}, {}, 0
        for line, (key, name, _) in enumerate(WORLDS):
            ttk.Label(box, text="%s. %s" % (key, name)).grid(row=line, column=0, sticky="w", padx=(0, 20))
            self.world_vars[key], self.world_values[key] = tk.StringVar(value=""), tk.StringVar(value="")
            combo = ttk.Combobox(box, textvariable=self.world_vars[key], state="readonly", width=14,
                                 values=[level for level, _ in TENDENCIES])
            combo.grid(row=line, column=1, sticky="w", pady=1)
            combo.bind("<<ComboboxSelected>>", lambda event, k=key: self.tendency_picked(k))
            ttk.Label(box, textvariable=self.world_values[key], foreground="#8a8a8a", width=5).grid(row=line, column=2, sticky="e")
        both = ttk.Frame(box)                                   # on the right of the boxes, one above the other
        both.grid(row=0, column=3, rowspan=len(WORLDS), sticky="n", padx=(16, 0))
        self.action_button(both, "all_pbwt", width=16).pack()
        self.action_button(both, "all_pwwt", width=16).pack(pady=(4, 0))
        self.note(box, "Set it in the Nexus: a world takes it when you next enter.").grid(
            row=len(WORLDS), column=0, columnspan=4, sticky="w", pady=(4, 0))
        box = self.box(page, "Shortcuts")
        for action in ("phalanx_door", "idol_priest", "skip_tutorial"):
            self.action_button(box, action, width=None).pack(side="left", padx=(0, 6))

    def build_debug(self, frame):
        """What the game mod can make the game show."""
        tk, ttk = self.tk, self.ttk
        self.views_text = tk.StringVar(value="")
        self.views_note = ttk.Label(frame, textvariable=self.views_text, wraplength=600, justify="left")
        self.views_note.grid(row=0, column=0, sticky="w", pady=(0, 8))
        page = ttk.Frame(frame)
        page.grid(row=1, column=0, sticky="ew")
        left, right = self.two_columns(page)
        self.ticks(self.box(left, "Show"), ("hit_chars", "hit_attacks", "view_hurt", "view_solid", "view_navmesh",
                                            "view_areas", "view_paths", "view_sight", "view_sound"))
        self.ticks(self.box(right, "Hide"), ("hide_map", "hide_objects", "hide_chars", "hide_effects"),
                   texts={"hide_map": "Map", "hide_objects": "Objects", "hide_chars": "Characters", "hide_effects": "Effects"})
        self.ticks(self.box(right, "Options"), ("hit_through", "hit_filled", "view_3d"))

    def build_mod(self, setup):
        """What the plugin does, and its install button. More than one tab needs it: the views, and the enemies' attacks."""
        tk, ttk = self.tk, self.ttk
        info = ttk.Frame(setup, padding=(10, 8), style="Info.TFrame")
        info.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 8))
        setup.columnconfigure(1, weight=1)
        for line, (what, text) in enumerate(MOD_INFO):
            ttk.Label(info, text=what, foreground=COLOURS["gold"], style="Info.TLabel").grid(
                row=line, column=0, sticky="nw", padx=(0, 12), pady=1)
            ttk.Label(info, text=text, wraplength=480, justify="left", style="Info.TLabel").grid(
                row=line, column=1, sticky="w", pady=1)
        self.hitbox_button = ttk.Button(setup, text="Install", width=12, command=self.hitbox_clicked)
        self.hitbox_button.grid(row=1, column=0, sticky="nw", padx=(0, 10))
        self.hitbox_text = tk.StringVar(value="")
        ttk.Label(setup, textvariable=self.hitbox_text, wraplength=460, justify="left").grid(row=1, column=1, sticky="w")
        self.hitbox_state, self.hitbox_updated, self.hitbox_tick = None, False, 0

    def hitbox_plugin(self):
        folder = soulbrandt_data_dir(self.settings.get("game"))
        return HitboxPlugin(folder) if folder else None

    def show_hitboxes(self):
        """Where the hitbox plugin stands. One that is installed is brought up to date by itself: a new version of the
        app may come with a new version of it."""
        try:
            plugin = self.hitbox_plugin()
            state = plugin.state() if plugin else "unknown"
            if state == "old":
                try:
                    plugin.install()
                    self.hitbox_updated, state = True, plugin.state()
                    log("hitbox plugin updated")
                except CheatError as e:
                    if str(e) != plugin.LOCKED:
                        raise
            text = {"unknown": "Start Soulbrandt once first: its folder was not found.",
                    "missing": "This copy of the app came without the game mod.",
                    "absent": "Not installed. Close the game, then press Install.",
                    "old": "A new version is ready. It installs itself once the game is closed.",
                    "new": "%s Now turn it on in Soulbrandt, as described above." % ("Updated." if self.hitbox_updated else "Installed."),
                    "allowed": "Running in the game." if self.engine.hitboxes.running()
                               else "Installed and allowed. It starts with the game."}[state]
        except (CheatError, OSError) as e:
            state, text = "error", str(e)
        self.hitbox_state = state
        self.hitbox_text.set(text)
        ready = state == "allowed"
        self.views_text.set("" if ready else "These need the game mod: see the Settings tab.")
        self.views_note.grid() if not ready else self.views_note.grid_remove()
        self.hitbox_button.configure(text="Remove" if state in ("old", "new", "allowed") else "Install",
                                     state="normal" if state in ("absent", "old", "new", "allowed") else "disabled")

    def hitbox_clicked(self):
        try:
            plugin = self.hitbox_plugin()
            if self.hitbox_state == "absent":
                moved = plugin.install()
                self.message.set("Game mod installed. Allow it in Soulbrandt's Mods window (F1).%s" % (
                    " Your mods stay on; to turn one on or off there, remove the game mod first." if moved else ""))
            else:
                plugin.remove()
                self.message.set("Game mod removed.")
            self.hitbox_updated = False
        except (CheatError, OSError) as e:
            self.message.set("Error: %s" % e)
        self.show_hitboxes()

    def build_new_game(self, box):
        """What a new character starts with."""
        tk, ttk = self.tk, self.ttk
        saved = self.settings.get("start_weapon") if isinstance(self.settings.get("start_weapon"), dict) else {}
        weapons = list(self.catalogs["Weapon"])
        self.sw_name = tk.StringVar(value=saved.get("name") if saved.get("name") in weapons else weapons[0])
        self.sw_infusion, self.sw_upgrade = tk.StringVar(value="None"), tk.StringVar(value="0")   # the start weapon is plain
        self.sw_filter = tk.StringVar(value="")
        self.ticks(box, ("new_items",))
        top = ttk.Frame(box)
        top.grid(row=1, column=0, sticky="w", pady=(2, 0))
        ttk.Label(top, text="Search").pack(side="left")
        search = ttk.Entry(top, textvariable=self.sw_filter, width=14)
        search.pack(side="left", padx=(6, 4))
        search.bind("<KeyRelease>", self.sw_filtered)
        ttk.Button(top, text="Clear", width=6, command=self.sw_cleared).pack(side="left")
        self.sw_box = ttk.Combobox(box, textvariable=self.sw_name, state="readonly", width=30, values=weapons, height=22)
        self.sw_box.grid(row=2, column=0, sticky="ew", pady=(4, 2))
        self.sw_box.bind("<<ComboboxSelected>>", self.sw_weapon_chosen)
        for line, action in enumerate(("new_ng", "start_pbwt", "start_pwwt"), start=3):
            self.checks[action] = tk.BooleanVar(value=False)
            widget = ttk.Checkbutton(box, text=self.labels[action], variable=self.checks[action],
                                     command=lambda a=action: self.send("action", (a,)))
            widget.grid(row=line, column=0, sticky="w", pady=(2, 0))
        self.start_text = tk.StringVar(value="")
        ttk.Label(box, textvariable=self.start_text, foreground="#8a8a8a").grid(row=6, column=0, sticky="w", pady=(4, 0))
        self.sw_weapon_chosen()

    def build_settings(self, frame):
        tk, ttk = self.tk, self.ttk
        page = ttk.Frame(frame)
        page.grid(row=0, column=0, sticky="ew")
        box = self.box(page, "Game")
        self.path = tk.StringVar(value=self.settings.get("game") or "Game program: not chosen yet")
        ttk.Label(box, textvariable=self.path, wraplength=600).grid(row=0, column=0, columnspan=3, sticky="w", pady=(0, 6))
        ttk.Button(box, text="Choose Soulbrandt.exe...", command=self.choose).grid(row=1, column=0, padx=(0, 6))
        ttk.Button(box, text="Find game", command=lambda: self.send("find", None)).grid(row=1, column=1, padx=(0, 10))
        self.note(box, "Find game looks again for a game that is running.").grid(row=1, column=2, sticky="w")
        self.build_mod(self.box(page, "Game mod"))
        box = self.box(page, "Updates")
        self.test_builds = tk.BooleanVar(value=bool(self.settings.get("test_builds")))
        self.test_check = ttk.Checkbutton(box, text="Get test builds", variable=self.test_builds, command=self.test_builds_picked)
        ttk.Checkbutton(box, text="Check for updates when the app starts", variable=self.update_start,
                        command=lambda: self.keep_setting("update_check", self.update_start.get())).pack(anchor="w")
        self.test_check.pack(anchor="w")
        self.note(box, "With test builds, you are also offered changes that are not released yet.").pack(anchor="w", pady=(2, 0))

    def paint_tabs(self, book, hover=None):
        try:
            chosen = TABS[book.index("current")]
        except Exception:
            chosen = TABS[0]
        self.paint_tab_row(self.tab_buttons, chosen, hover)

    def style_title_bar(self, win, caption=BANNER_RED, text="#f0e6d2", border="#2b0a0a"):
        """The window's own title bar in red with cream lettering (Windows 11; Windows 10 only gets its dark mode).
        Does nothing where the system does not offer it."""
        try:
            import ctypes
            win.update_idletasks()
            hwnd = ctypes.windll.user32.GetParent(win.winfo_id()) or win.winfo_id()
            dwm = ctypes.windll.dwmapi

            def put(attribute, value):
                number = ctypes.c_int(value)
                dwm.DwmSetWindowAttribute(hwnd, attribute, ctypes.byref(number), 4)

            colour = lambda h: int(h[1:3], 16) | int(h[3:5], 16) << 8 | int(h[5:7], 16) << 16      # 0x00BBGGRR
            put(20, 1)                                   # dark title bar
            put(35, colour(caption))                     # caption colour
            put(36, colour(text))                        # title text colour
            put(34, colour(border))                      # window border
        except Exception:
            pass

    def apply_style(self):
        """Dark, grey and red, after the game's own menus, in a plain sans-serif face. The tabs' contents sit on a
        slightly lighter, framed card; the window around them is darker. Every field, button and frame shows one
        line only (clam's inner light and dark lines are set to the fill colour). Never allowed to stop the app."""
        ttk, root = self.ttk, self.root
        self.tab_font, self.title_font = None, None
        try:
            style = ttk.Style()
            style.theme_use("clam")
            try:
                from tkinter import font as tkfont
                families = set(tkfont.families())
                face = next((f for f in ("Segoe UI", "Tahoma", "Verdana", "Arial") if f in families), None)
                if face:
                    self.tab_font = (face, 10)                   # the tabs stay a little bigger
                    self.title_font = next((f for f in TITLE_FONTS if f in families), face)
                    for name in ("TkDefaultFont", "TkTextFont", "TkMenuFont", "TkHeadingFont"):
                        tkfont.nametofont(name).configure(family=face, size=9)          # as in the two other tools
            except Exception:
                face = None
            c = COLOURS
            BG, CARD, PANEL, HI, TEXT, MUTED, RED, GOLD, FIELD, LINE = (
                c["bg"], c["card"], c["panel"], c["hi"], c["text"], c["muted"], c["red"], c["gold"], c["field"], c["line"])
            root.configure(background=BG)
            style.configure(".", background=CARD, foreground=TEXT, fieldbackground=FIELD, bordercolor=LINE,
                            lightcolor=CARD, darkcolor=CARD, troughcolor=FIELD, focuscolor=CARD, insertcolor=TEXT)
            style.configure("TFrame", background=CARD)
            style.configure("TLabel", background=CARD, foreground=TEXT)
            style.configure("Outer.TFrame", background=BG)
            style.configure("Outer.TLabel", background=BG, foreground=TEXT)
            style.configure("Info.TFrame", background=PANEL)
            style.configure("Info.TLabel", background=PANEL, foreground=TEXT)
            style.configure("Line.TFrame", background=LINE)
            style.configure("Heading.TLabel", background=CARD, foreground=GOLD, font=(face or "TkDefaultFont", 10, "bold"))
            style.configure("TNotebook", background=BG, bordercolor=LINE, lightcolor=CARD, darkcolor=CARD,
                            borderwidth=1, tabmargins=(0, 0, 0, 0))
            style.configure("TButton", background=PANEL, foreground=TEXT, bordercolor=LINE, lightcolor=PANEL,
                            darkcolor=PANEL, padding=(8, 2))
            style.configure("Key.TButton", padding=(4, 0))
            style.map("TButton", background=[("pressed", "#6e1a1a"), ("active", RED)],
                      lightcolor=[("pressed", "#6e1a1a"), ("active", RED)], darkcolor=[("pressed", "#6e1a1a"), ("active", RED)],
                      foreground=[("active", "#ffffff")])
            for name, back in (("TCheckbutton", CARD), ("Outer.TCheckbutton", BG)):
                style.configure(name, background=back, foreground=TEXT, indicatorbackground=FIELD, indicatorforeground=GOLD,
                                upperbordercolor=LINE, lowerbordercolor=LINE)
                style.map(name, background=[("active", PANEL)], indicatorbackground=[("selected", RED), ("active", PANEL)],
                          foreground=[("disabled", "#5c574c"), ("active", "#ffffff")])
            for name in ("TEntry", "TSpinbox", "TCombobox"):
                style.configure(name, fieldbackground=FIELD, foreground=TEXT, background=PANEL, arrowcolor=GOLD,
                                bordercolor=LINE, lightcolor=FIELD, darkcolor=FIELD, insertcolor=TEXT)
                style.map(name, fieldbackground=[("readonly", FIELD)], foreground=[("readonly", TEXT)],
                          selectbackground=[("readonly", FIELD)], selectforeground=[("readonly", TEXT)],
                          lightcolor=[("focus", FIELD)], darkcolor=[("focus", FIELD)], bordercolor=[("focus", GOLD)])
            style.configure("Vertical.TScrollbar", background=PANEL, troughcolor=FIELD, arrowcolor=GOLD, bordercolor=LINE,
                            lightcolor=PANEL, darkcolor=PANEL)
            style.map("Vertical.TScrollbar", background=[("active", HI)], lightcolor=[("active", HI)], darkcolor=[("active", HI)])
            for pattern, value in (("*Listbox.background", FIELD), ("*Listbox.foreground", TEXT), ("*Listbox.selectBackground", RED),
                                   ("*Listbox.selectForeground", "#ffffff"), ("*Listbox.highlightThickness", 0),
                                   ("*Listbox.relief", "flat"), ("*Toplevel.background", CARD), ("*TCombobox*Listbox.background", FIELD),
                                   ("*TCombobox*Listbox.foreground", TEXT), ("*TCombobox*Listbox.selectBackground", RED),
                                   ("*TCombobox*Listbox.selectForeground", "#ffffff"), ("*Canvas.background", CARD)):
                root.option_add(pattern, value)
            if face:
                root.option_add("*Listbox.font", (face, 9))
        except Exception as e:
            log("style not applied: %s" % e)

    def place_window(self, win, key, default=None):
        """Put a window where you left it, if that spot is still on the screen."""
        pos = self.settings.get(key)
        try:
            x, y = int(pos[0]), int(pos[1])
            if not (0 <= x < win.winfo_screenwidth() - 60 and 0 <= y < win.winfo_screenheight() - 60):
                raise ValueError
        except (TypeError, ValueError, IndexError):
            x, y = default if default else (None, None)
        if x is not None:
            win.geometry("+%d+%d" % (x, y))

    def remember_window(self, win, key):
        """Save a window's position once it has stopped moving."""
        try:
            here = [int(win.winfo_x()), int(win.winfo_y())]
        except (TypeError, ValueError):
            return
        if here[0] < -5000 or here[1] < -5000:          # minimised
            return
        if self.pos_seen.get(key) == here and self.settings.get(key) != here:
            self.settings[key] = here
            save_settings(self.settings)
        self.pos_seen[key] = here

    def speed_picked(self, action):
        """A speed chosen with the arrows, or typed (with a point or a comma)."""
        try:
            value = float(self.speed_boxes[action].get().replace(",", ".").strip().rstrip("x"))
        except ValueError:
            value = float("nan")
        self.shown_speeds.pop(action, None)         # show what the engine settles on
        if math.isfinite(value) and snap_speed(value) != self.engine.speeds[action].chosen:
            self.send("action", (action, value))

    def noclip_speed_picked(self, event=None):
        """The fly speed, chosen with the arrows or typed."""
        try:
            value = float(self.noclip_speed.get().replace(",", ".").strip())
        except ValueError:
            value = float("nan")
        self.shown_noclip = None            # show what the engine settles on
        if math.isfinite(value) and min(max(value, NoClip.SPEED_RANGE[0]), NoClip.SPEED_RANGE[1]) != self.engine.noclip.speed:
            self.send("noclip_speed", value)

    def apply_stats(self, event=None):
        """Send only the boxes you changed."""
        changes = {}
        for key, var in self.stat_vars.items():
            text = var.get().replace(" ", "")
            if text == self.stat_shown[key] or not text:
                continue
            try:
                changes[key] = int(text)
            except ValueError:
                return self.message.set("Error: %r is not a whole number" % var.get())
        if changes:
            for key in changes:         # show what the game ends up with
                self.stat_shown[key] = self.stat_vars[key].get()
            self.stats_sent += 1
            self.send("stats", changes)

    def place_names(self):
        return [name for name, _, _ in WARPS] + [SPOT + name for name in self.engine.spots]

    def tendency_picked(self, key):
        level = self.world_vars[key].get()
        if level in TENDENCY:
            self.tendency_sent += 1
            self.send("tendency", {key: level})

    def show_tendency(self, values):
        for key, var in self.world_vars.items():
            new = "" if values is None else tendency_name(values[key])
            number = "" if values is None else "%+d" % round(values[key]) if values[key] else "0"
            if var.get() != new:
                var.set(new)
            self.world_values[key].set(number)

    def show_stats(self, stats):
        game = getattr(self, "stat_game", None)
        if game is None:
            game = self.stat_game = {}
        for key, var in self.stat_vars.items():
            new = "" if stats is None else str(stats[key])
            # leaves your typing alone, unless the character's own number changed under it (another character,
            # a level up): then what was typed belonged to the old one and must never be written to the new one
            if stats is None or var.get() == self.stat_shown[key] or game.get(key) != new:
                if var.get() != new:
                    var.set(new)
                self.stat_shown[key] = new
            game[key] = new
        self.level.set("Load a character to see its stats" if stats is None else
                       "Soul level %d" % max(0, sum(stats[k] for k, _, _ in STATS) - 80))

    def remember(self, path):
        self.settings["game"] = path
        save_settings(self.settings)
        self.path.set(path)

    def choose(self):
        path = self.choose_file() if self.choose_file else None
        if path:
            self.remember(os.path.normpath(path))
        return path

    def start(self):
        if self.engine.link != "closed":
            return self.message.set("The game is already running.")
        path = self.settings.get("game")
        if not (path and os.path.isfile(path)):
            path = find_game(search_places())
            if path:
                self.remember(path)
            else:
                path = self.choose()
        if not path:
            return self.message.set("No game chosen. Use \"Choose Soulbrandt.exe...\" on the Settings tab.")
        self.show_hitboxes()                        # brings an older hitbox plugin up to date before the game loads it
        try:
            self.launch(path)
            self.message.set("Starting %s" % path)
        except CheatError as e:
            self.message.set("Error: %s" % e)

    def send(self, command, argument):
        self.engine.commands.put((command, argument))

    def kind_value(self):
        return dict(KIND_NAMES)[self.kind.get()]

    def catalog(self):
        return self.catalogs[self.kind.get()]

    def kind_chosen(self, *_):
        self.weapon_filter.set("")
        names = list(self.catalog())
        self.weapon_box.configure(values=names)
        self.weapon.set(names[0])
        self.weapon_chosen()

    def weapon_filtered(self, *_):
        words = self.weapon_filter.get().lower().split()
        if not words:                                    # nothing typed: the chosen type again
            names = list(self.catalog())
            self.weapon_box.configure(values=names)
            if self.weapon.get() not in names:
                self.weapon.set(names[0])
                self.weapon_chosen()
            return
        names = [name for group in ITEM_GROUPS for name in self.catalogs[group]
                 if all(w in name.lower() or w in group.lower() for w in words)]
        self.weapon_box.configure(values=names or list(self.catalog()))
        if names:
            self.weapon.set(names[0])
            self.weapon_chosen()

    def search_cleared(self):
        self.weapon_filter.set("")
        self.weapon_filtered()

    def weapon_chosen(self, *_):
        group = self.owner.get(self.weapon.get())       # an item found by the search can be of another type
        if group and group != self.kind.get():
            self.kind.set(group)
        weapon = self.kind.get() in FAMILY_TYPES
        state = "readonly" if weapon else "disabled"
        self.infusion_box.configure(state=state)
        self.upgrade_box.configure(state=state)
        if not weapon:
            self.infusion.set("")
            self.upgrade.set("")
            return
        base = self.base_ids.get(self.weapon.get())
        infusions = FAMILIES[base][1] if base in FAMILIES else {"None": {0: base or 0}}
        names = sorted(infusions, key=lambda n: (n != "None", n))
        self.infusion_box.configure(values=names)
        if self.infusion.get() not in infusions:
            self.infusion.set(names[0])
        self.infusion_chosen()

    def infusion_chosen(self, *_):
        base = self.base_ids.get(self.weapon.get())
        levels = sorted(FAMILIES[base][1].get(self.infusion.get(), {0: base})) if base in FAMILIES else [0]
        self.upgrade_box.configure(values=[str(n) for n in levels])
        if self.upgrade.get() not in [str(n) for n in levels]:
            self.upgrade.set(str(levels[0]))

    def chosen_amount(self):
        text = self.amount.get().strip()
        if not text.isdigit() or not 1 <= int(text) <= MAX_AMMO:
            self.engine.say("Error: the amount goes from 1 to %d (less for most items: goods 99, others %d)"
                            % (MAX_AMMO, MAX_COPIES))
            return None
        return int(text)

    def weapon_picked(self):
        group = self.owner.get(self.weapon.get())
        if group:
            self.kind.set(group)
        kind = self.kind_value()
        base = self.catalog().get(self.weapon.get())
        if kind == KIND_SPELL:                           # learned, not added: no amount
            log("items tab: learn %s -> id %s" % (self.weapon.get(), base))
            self.send("learn_spell", base)
            return
        amount = self.chosen_amount()
        if amount is None:
            return
        try:
            ident = (FAMILIES[base][1][self.infusion.get()][int(self.upgrade.get())]
                     if self.kind.get() in FAMILY_TYPES else base)
            if ident is None:
                raise KeyError(base)
        except (KeyError, ValueError):
            self.engine.say("Error: pick the item (and infusion and upgrade for a weapon)")
            return
        log("items tab: %s, infusion %s, upgrade %s, amount %d -> id %d"
            % (self.weapon.get(), self.infusion.get(), self.upgrade.get(), amount, ident))
        self.send("add_item", (ident, amount, kind))

    def sw_filtered(self, *_):
        words = self.sw_filter.get().lower().split()
        every = list(self.catalogs["Weapon"])
        names = [n for n in every if all(w in n.lower() for w in words)] if words else every
        self.sw_box.configure(values=names or every)
        if names and self.sw_name.get() not in names:
            self.sw_name.set(names[0])
            self.sw_weapon_chosen()

    def sw_cleared(self):
        self.sw_filter.set("")
        self.sw_filtered()

    def sw_weapon_chosen(self, *_):
        self.sw_infusion.set("None")                 # the start weapon is the plain one
        self.sw_upgrade.set("0")
        self.sw_save()

    def sw_infusion_chosen(self, *_):
        self.sw_save()

    def sw_save(self, *_):
        """Remember the weapon for a new game and hand it to the engine."""
        base = self.base_ids.get(self.sw_name.get())
        try:
            ident = FAMILIES[base][1][self.sw_infusion.get()][int(self.sw_upgrade.get())]
        except (KeyError, ValueError, TypeError):
            ident = None
        self.settings["start_weapon"] = {"name": self.sw_name.get(), "infusion": self.sw_infusion.get(),
                                         "upgrade": self.sw_upgrade.get()}
        save_settings(self.settings)
        label = self.sw_name.get() + (", " + self.sw_infusion.get() if self.sw_infusion.get() not in ("", "None") else "") \
            + (" +" + self.sw_upgrade.get() if self.sw_upgrade.get() not in ("", "0") else "")
        items = [(ident, 1, KIND_WEAPON, label)] if ident else []
        if self.started:
            self.send("new_items", items)
        else:
            self.engine.new_items.items = items         # the engine has not started yet

    def open_target(self):
        """A small see-through window that stays on top and shows the enemy you are locked on to."""
        if self.target_window is not None:       # the button works as a switch: there is no title bar
            self.close_target()
            return
        tk, ttk = self.tk, self.ttk
        win = self.target_window = tk.Toplevel(self.root)
        win.title("Target")
        try:
            win.overrideredirect(True)           # no title bar; drag it with the mouse, right-click closes it
        except Exception:
            pass
        win.attributes("-topmost", True)
        try:
            win.attributes("-alpha", 0.7)
        except Exception:
            pass
        box = ttk.Frame(win, padding=8)
        box.grid()
        self.target_text = tk.StringVar(value="Not locked on")
        ttk.Label(box, textvariable=self.target_text, width=30, justify="left", font=("Segoe UI", 10)).grid(
            row=0, column=0, sticky="w")
        row = ttk.Frame(box)
        row.grid(row=20, column=0, sticky="w", pady=(6, 0))
        self.target_fx = {}
        for name in dict.fromkeys(TARGET_STATUS.values()):
            shown = tk.StringVar(value="")
            ttk.Label(row, textvariable=shown, font=("Segoe UI", 10, "bold"),
                      foreground=STATUS_COLOURS[name]).pack(side="left", padx=(0, 8))
            self.target_fx[name] = shown
        self.target_bars = {}
        for row, name in enumerate(TARGET_BARS, start=1):
            label = tk.StringVar(value=name)
            ttk.Label(box, textvariable=label, width=30, font=("Segoe UI", 10)).grid(row=2 * row - 1, column=0, sticky="w", pady=(4, 0))
            if name == "Poise":         # text only
                self.target_bars[name] = (label, None, None)
                continue
            bar = tk.Canvas(box, width=BAR_WIDTH, height=12, bg="#2b2b2b", highlightthickness=0)
            bar.grid(row=2 * row, column=0, sticky="w")
            fill = bar.create_rectangle(0, 0, 0, 12, width=0, fill=BAR_COLOURS[name])
            self.target_bars[name] = (label, bar, fill)
        grab = {}

        def press(event):
            grab["x"], grab["y"] = event.x_root - win.winfo_x(), event.y_root - win.winfo_y()

        def drag(event):
            if grab:
                win.geometry("+%d+%d" % (event.x_root - grab["x"], event.y_root - grab["y"]))

        for widget in (win, box) + tuple(box.winfo_children() or ()):
            widget.bind("<ButtonPress-1>", press)
            widget.bind("<B1-Motion>", drag)
            widget.bind("<Button-3>", lambda e: self.close_target())
        self.place_window(win, "target_position", (40, 40))
        win.protocol("WM_DELETE_WINDOW", self.close_target)
        self.watch_target()

    def close_target(self):
        if self.target_window is not None:
            self.target_window.destroy()
            self.target_window = None
            self.watch_target()

    def watch_target(self):
        """The locked-on enemy is only read in full while something shows it: the Target window or the Enemies tab."""
        shown = self.target_window is not None or (
            self.root.state() != "iconic" and self.book.index("current") == TABS.index("Enemies"))
        if shown != self.target_shown:
            self.target_shown = shown
            self.send("target_watch", shown)

    def set_my_hp(self, event=None):
        """Your HP from the box (the arrows, Enter, or leaving the box). Only when it is not what the game has."""
        if event is not None and not self.hp_editing:    # leaving the box without typing must not write an old HP
            return
        self.hp_editing = 0
        now = self.engine.hp_now
        try:
            value = int(str(self.my_hp.get()).strip())
        except (ValueError, TypeError):
            return
        if now and value != now[0]:
            self.hp_hold = 6                       # leave the box alone while the game catches up
            self.send("my_hp", value)

    def show_my_hp(self):
        """HP and maximum like the stats: the box follows the game unless you are typing in it."""
        now = self.engine.hp_now
        if not now or now[1] <= 0:
            for var in (self.my_hp, self.hp_max):
                var.set("")
            return
        hp, max_hp = now
        self.hp_max.set("/ %d" % max_hp)
        if self.hp_hold:
            self.hp_hold -= 1
        elif not self.hp_editing:
            self.my_hp.set(str(hp))
        self.hp_field.configure(to=max_hp)

    def target_set_hp(self):
        try:
            self.send("target_hp", int(self.target_hp.get()))
        except (ValueError, TypeError):
            self.message.set("Type a number for the HP")

    def set_bar(self, name, fraction, bars=None):
        _, bar, fill = (bars or self.target_bars)[name]
        if bar is None:
            return
        width = bar.winfo_width()
        width = width if isinstance(width, int) and width > 20 else BAR_WIDTH
        bar.coords(fill, 0, 0, round(width * max(0.0, min(1.0, fraction))), 12)

    def show_target(self):
        """The locked-on enemy's state, in the Target window (if open) and on the Enemies tab."""
        panels = [(self.main_text, self.main_fx, self.main_bars)]
        if self.target_window is not None:
            panels.append((self.target_text, self.target_fx, self.target_bars))
        info = self.engine.target_info
        for text, fx, bars in panels:
            if info is None:
                text.set("Not locked on")
                for shown in fx.values():
                    shown.set("")
                for name in bars:
                    self.set_bar(name, 0, bars)
                bars["Poise"][0].set("Poise")
                continue
            ai = {True: "on", False: "off", None: "?"}[info["ai"]]
            text.set("AI %s%s" % (ai, "  (frozen)" if info["frozen"] else ""))
            active = {TARGET_STATUS[e[0]] for e in info["effects"] if e[0] in TARGET_STATUS}
            for name, shown in fx.items():
                shown.set(name.upper() if name in active else "")
            for name, (value, top) in info["bars"].items():
                label = bars[name][0]
                if name == "Poise":
                    label.set("Poise  %s" % (
                        "can't be staggered now" if top is None else "every hit staggers" if not top else
                        "hits don't stagger" if top >= POISE_GIANT else "staggers after %d more damage" % value))
                    continue
                if name in METERS and value >= IMMUNE:
                    label.set("%s  immune" % name)
                    self.set_bar(name, 1.0, bars)
                    continue
                label.set("%s  %d / %d" % (name, value, top))
                self.set_bar(name, value / top if top else 0, bars)

    def refresh(self):
        engine = self.engine
        self.remember_window(self.root, "main_position")
        kind = engine.start.kind
        self.start_text.set("Character: %s" % kind if kind else "Character: none yet")
        self.watch_target()
        self.show_target()
        self.show_attacks()
        if self.target_window is not None:
            self.remember_window(self.target_window, "target_position")
        self.show_my_hp()
        self.hitbox_tick += 1
        if self.hitbox_tick % 20 == 0:              # every 2 seconds: allowed, or the game closed, in the meantime
            self.show_hitboxes()
        # Only show what the engine really has on. While a click is still queued, leave the boxes alone.
        if engine.commands.empty():
            for action, on in engine.state().items():
                self.checks[action].set(on)
            for action, speed in engine.speeds.items():
                if speed.chosen != self.shown_speeds.get(action):       # leaves your typing alone
                    self.shown_speeds[action] = speed.chosen
                    self.speed_boxes[action].set("%.2f" % speed.chosen)
        if engine.noclip.speed != self.shown_noclip and engine.commands.empty():
            self.shown_noclip = engine.noclip.speed
            self.noclip_speed.set("%g" % self.shown_noclip)
        if self.settings.get("noclip_speed") != engine.noclip.speed:
            self.settings["noclip_speed"] = engine.noclip.speed
            save_settings(self.settings)
        for action, speed in engine.speeds.items():
            if self.settings.get(action) != speed.chosen:
                self.settings[action] = speed.chosen
                save_settings(self.settings)
        if engine.position.saved and self.settings.get("position") != list(engine.position.saved):
            self.keep_setting("position", list(engine.position.saved))
        if self.shown_spots != engine.spots_changed:
            self.shown_spots = engine.spots_changed
            self.show_places()
        if self.shown_destination != engine.destination:     # not while your pick is still queued
            self.shown_destination = engine.destination
            self.destination.set(engine.destination)
            self.warp_group.set(self.group_of(engine.destination))      # a spot just saved: show it
            self.show_places()
        if self.settings.get("shop") != engine.shop:
            self.settings["shop"] = engine.shop
            save_settings(self.settings)
        if self.settings.get("warp") != engine.destination:
            self.settings["warp"] = engine.destination
            save_settings(self.settings)
        for action, var in self.key_labels.items():
            if engine.capturing == action:
                var.set("press a key...")
                self.message.set("Press the new hotkey. Esc cancels, Backspace or Delete clears it.")
            else:
                var.set(engine.keys[action] or "-")
        self.info.set(engine.info)
        if engine.stats_done >= self.stats_sent:
            self.show_stats(engine.stats)
        if engine.tendency_done >= self.tendency_sent:
            self.show_tendency(engine.tendency)
        text, colour = LINKS[engine.link]
        self.link.set("\u25cf " + text)
        self.link_label.configure(foreground=colour)
        room = self.head.winfo_width() - self.link_label.winfo_reqwidth()       # a long message wraps, the window stays as wide
        if room > 300:
            self.info_label.configure(wraplength=room - 100)
        while not engine.messages.empty():
            self.message.set(engine.messages.get())
        self.root.after(100, self.refresh)

    # ------------------------------------------------------------ updates

    def build_updater(self, bar):
        """The version, and a button that looks for a newer one on GitHub. The app also looks once when it starts, unless
        that is unticked on the Settings tab. What it finds is said at the bottom of the window."""
        self.update_button = self.ttk.Button(bar, text="Check for updates", command=self.update_clicked)
        self.update_button.pack(side="right")
        self.ttk.Label(bar, text="v%s" % VERSION, foreground="#8f8878", style="Outer.TLabel").pack(side="right", padx=(10, 8))
        self.update_found, self.update_busy = None, False
        self.update_events = queue.Queue()
        self.update_start = self.tk.BooleanVar(value=self.settings.get("update_check") is not False)

    def test_builds_picked(self):
        """Also offer the test build made after every change. What was found before the tick changed no longer counts."""
        self.settings["test_builds"] = self.test_builds.get()
        save_settings(self.settings)
        self.update_found = None
        self.update_button.configure(text="Check for updates")
        self.message.set("")

    def update_clicked(self):
        if self.update_busy:
            return
        if self.update_found is None:
            self.update_job("check", "Looking for a new version...")
        elif getattr(sys, "frozen", False):
            self.update_job("install", "Downloading version %s..." % self.update_found["version"])
        else:                                            # run from the .pyw: no exe to swap, so open the page instead
            import webbrowser
            webbrowser.open(self.update_found["page"])
            self.message.set("Opened the download page.")

    def update_job(self, kind, text):
        self.update_busy = True
        self.update_button.configure(state="disabled")
        self.test_check.configure(state="disabled")
        if text:
            self.message.set(text)
        release, test_builds = self.update_found, self.test_builds.get()

        def work(release=release):
            try:
                if kind in ("check", "startup"):
                    release = fetch_newest(test_builds)
                    self.update_events.put(("quiet" if kind == "startup" and not is_newer(release["version"], VERSION)
                                            else "found", release))
                else:
                    install_update(release)
                    self.update_events.put(("restart", None))
            except Exception as e:                       # shown in the window; the details go to the log
                log("update %s failed: %r" % (kind, e))
                self.update_events.put(("quiet" if kind == "startup" else "error", update_error_text(e)))
        threading.Thread(target=work, daemon=True).start()
        self.root.after(150, self.update_poll)

    def update_poll(self):
        if self.update_events.empty():
            self.root.after(150, self.update_poll)
            return
        kind, value = self.update_events.get()
        self.update_busy = False
        self.update_button.configure(state="normal")
        self.test_check.configure(state="normal")
        if kind == "found":
            if is_newer(value["version"], VERSION):
                self.update_found = value
                self.message.set("Version %s is available." % value["version"])
                self.update_button.configure(text="Update to %s" % value["version"] if getattr(sys, "frozen", False)
                                             else "Open download page")
            else:
                self.message.set("You have the latest version.")
        elif kind == "quiet":                            # looked by itself, and there is nothing to say
            pass
        elif kind == "restart":
            self.message.set("Restarting...")
            self.root.after(300, self.close)
        else:
            self.message.set(value)

    def close(self):
        if self.closing:
            return
        self.closing = True
        self.send("quit", None)
        self._wait(80)

    def _wait(self, tries):
        if self.engine.running and tries:
            self.root.after(100, self._wait, tries - 1)
        else:
            self.root.destroy()


def main():
    import tkinter as tk
    from tkinter import filedialog, ttk

    def fail(text):         # a message box would make a Windows sound
        root = tk.Tk()
        root.title("Demon's Tools Classic")
        ttk.Label(root, text=text, wraplength=360, padding=14).pack()
        ttk.Button(root, text="Close", command=root.destroy).pack(pady=(0, 12))
        root.mainloop()

    if sys.platform != "win32":
        return fail("Windows only.")
    import ctypes
    if sys.maxsize < 2 ** 32:
        return fail("Please install the 64-bit version of Python.")
    # Two copies would fight over the flags and the console.
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    mutex = kernel32.CreateMutexW(None, False, "SoulbrandtNoDamage")   # held until exit
    taken = ctypes.get_last_error() == 183                              # ERROR_ALREADY_EXISTS
    if taken and "--after-update" in sys.argv:   # started by an update: the old copy is still closing, give it time
        for _ in range(100):
            kernel32.CloseHandle(mutex)
            time.sleep(0.2)
            mutex = kernel32.CreateMutexW(None, False, "SoulbrandtNoDamage")
            taken = ctypes.get_last_error() == 183
            if not taken:
                break
    if getattr(sys, "frozen", False):            # the copy an update left behind
        threading.Thread(target=lambda: [remove_old_copies(sys.executable), time.sleep(5),
                                         remove_old_copies(sys.executable)], daemon=True).start()
    if taken:
        return fail("The cheats are already running (maybe the old script's black window). Close that first.")
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)    # sharp text on scaled screens
    except (AttributeError, OSError):
        pass

    name_layout_keys(lambda vk: ctypes.windll.user32.MapVirtualKeyW(vk, 2))
    engine = Engine(GameMemory(), Console(CONSOLE_PATH).require_offline,
                    ctypes.windll.user32.GetAsyncKeyState)
    try:    # without this the taskbar shows Python's icon
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("DemonsToolsClassic")
    except (AttributeError, OSError):
        pass
    if header_file("CormorantGaramond_600SemiBold.ttf"):
        try:    # for this program only: nothing is installed
            ctypes.windll.gdi32.AddFontResourceExW(header_file("CormorantGaramond_600SemiBold.ttf"), 0x10, None)
        except (AttributeError, OSError):
            pass
    root = tk.Tk()
    if os.path.isfile(ICON_PATH):
        try:
            root.iconbitmap(default=ICON_PATH)
        except tk.TclError as e:
            log("icon not usable: %s" % e)
    Window(tk, ttk, root, engine,
           choose_file=lambda: filedialog.askopenfilename(
               title="Where is Soulbrandt.exe?", filetypes=[("Soulbrandt", GAME_EXE), ("Programs", "*.exe")]))
    worker = threading.Thread(target=engine.loop, daemon=True)
    worker.start()
    try:
        root.mainloop()
    finally:
        if engine.running:
            engine.commands.put(("quit", None))
            worker.join(8)


if __name__ == "__main__":
    main()
