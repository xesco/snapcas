"""The tape service in restored games (docs/internals/service-and-resident.md, Tape service, The
manual tape and Without a part in page 3): games that load during play, each
captured, built and checked on the PHC-28S and then played to its next load,
the contracts of the service's entries, the manual tape of /M, the place of
the service's part of page 3, and the check's guard of that part. Emulator
tier.

A play starts from the check's savestate at 10 seconds, with the inputs that
reach the game's next load. It reads the tape position in the code segment,
which it finds in DOS's mapper by its CAS header. The addresses in the service
come from out/service.sym, and those of the test games from their own symbols.
"""
import collections
import concurrent.futures
import hashlib
import os
import struct
import unittest

import support
from cas import HEADER as CAS_HEADER
import msx

MACHINE = support.PHC28S
MAPPER_RAM = "Carnivore2 ram"  # the openMSX debuggable of DOS's mapper on it
WORK = support.work("service")
GAMES_DIR = os.path.join(WORK, "games")
T0_TABLE, PART = 0x00E1, 0xFCE1  # TAPION's entry in T0's jump table and in page 3


def sym(name):
    """A label's address in SERVICE.BIN, from out/service.sym."""
    return support.symbols("service")[name]


def game(name, text):
    """Writes a game folder of this module, and returns it."""
    return support.game_folder(os.path.join(GAMES_DIR, name), text)


# A play of a restored game: the game's folder, the inputs, 4 seconds apart,
# the seconds of play, the breakpoints to count, as {name: address}, and
# whether the image has the tape service without a part in page 3, where T0
# holds the data and the routines. An input is a key name, a digit, keys
# joined by +, which are held for 3 seconds with space in them for 0.5, or
# fire, the joystick's button, which the play gives by clearing bit 4 of A
# after the game reads PSG register 14 for port 1. The game reads it in the
# BIOS's RDPSG, at 1112h, or in its own code.
Play = collections.namedtuple("Play", "folder inputs seconds counts t0", defaults=({}, False))
JOYSTICK_READS = (0x1112, 0xB3FD)


def play_script(play, out):
    names = ("pos", "s1end", "total", "start", "header")
    if play.t0:
        fields = {k: sym(f"t0m.D_{k.upper()}") & 0x3FFF for k in names}
        here = f"[debug read_block memory {sym('t0m.D_HEADER')} 8] eq [binary format H* {CAS_HEADER.hex()}]"
        entries = {"tapion": sym("t0m.tapion"), "tapin": sym("t0m.tapin")}
    else:
        # Read the first side's fixed padded end from its table entry.
        # The cached end follows the active side as play advances.
        # The code segment's routines, which T0's stubs and the entries in
        # page 3 both call, while mapper register FCh selects that segment.
        fields = {k: sym(f"D_{k.upper()}") for k in names}
        fields["s1end"] = sym("D_TABLE") + 6
        here = f"[debug read {{MSX Memory Mapper I/O}} 0] == [debug read memory {sym('E_CODE')}]"
        entries = {"tapion": sym("tapion"), "tapin": sym("tapin")}
    entries = {name: (address, here) for name, address in entries.items()}
    presses = []
    for n, name in enumerate(play.inputs):
        if name == "fire":
            action = "set ::fire 1; later 0.3 {set ::fire 0}"
        elif "+" in name:
            action = "; ".join(msx.press(key, 0.5 if key == "space" else 3) for key in name.split("+"))
        elif name.isdigit():
            # The digits are not key names, because their place depends on the
            # layout. 1 is row 0, bit 1, on this machine.
            action = f"keymatrixdown 0 {1 << int(name)}; later 0.5 {{keymatrixup 0 {1 << int(name)}}}"
        else:
            action = msx.press(name, 0.5)
        presses.append(f"later {2 + 4 * n} {{{action}}}")
    state = os.path.join(play.folder, MACHINE, "check", "10s")
    bps = "\n".join(f'set ::n({name}) 0\ndebug set_bp {address} {{{condition}}} {{safe {{incr ::n({name})}}}}'
                    for name, (address, condition) in {**entries,
                                                       **{k: (a, "") for k, a in play.counts.items()}}.items())
    joy = "\n".join(f"debug set_bp {a} {{}} {{safe fire}}" for a in JOYSTICK_READS)
    return f"""
loadstate {msx.tcl_word(state)}
later {play.seconds + 60} {{ error "the play did not write its values within {play.seconds + 60} seconds" }}
proc base {{}} {{
    for {{set a 0}} {{$a < [debug size "{MAPPER_RAM}"]}} {{incr a 16384}} {{
        if {{[debug read_block "{MAPPER_RAM}" [expr {{$a + {fields["header"]}}}] 8] eq [binary format H* {CAS_HEADER.hex()}]}} {{ return $a }}
    }}
    error "no code segment or T0"
}}
proc word3 {{offset}} {{
    binary scan [debug read_block "{MAPPER_RAM}" [expr {{$::base + $offset}}] 3] cu3 b
    expr {{[lindex $b 0] | ([lindex $b 1] << 8) | ([lindex $b 2] << 16)}}
}}
set ::base [base]
set ::pos0 [word3 {fields["pos"]}]
set ::fire 0
proc fire {{}} {{
    if {{$::fire && ([debug read {{PSG regs}} 15] & 0x40) == 0}} {{ reg AF [expr {{[reg AF] & ~0x1000}}] }}
}}
{bps}
{joy}
# The flash's colours, from E at the start of mark in the code segment.
set ::colours {{}}
if {{!{int(bool(play.t0))}}} {{
    debug set_bp {sym("mark")} {{[debug read {{MSX Memory Mapper I/O}} 0] == [debug read memory {sym("E_CODE")}]}} {{safe {{ lappend ::colours [expr {{[reg DE] & 255}}] }}}}
}}
{chr(10).join(presses)}
later {play.seconds} {{
    set f [open {msx.tcl_word(out)} w]
    puts $f "pos0 $::pos0"
    foreach {{name offset}} {{pos {fields["pos"]} s1end {fields["s1end"]} total {fields["total"]} start {fields["start"]}}} {{ puts $f "$name [word3 $offset]" }}
    foreach name [array names ::n] {{ puts $f "$name $::n($name)" }}
    foreach c {{3 9}} {{ puts $f "colour$c [llength [lsearch -all $::colours $c]]" }}
    close $f
    stop
}}
"""


def run_play(name, play):
    """Plays a restored game, and returns its tape values and counts. An
    error of the play's Tcl ends openMSX, which fails the test."""
    out = os.path.join(WORK, f"{name}-play.txt")
    if os.path.exists(out):
        os.remove(out)
    machine = msx.read_machine(msx.machine_path(MACHINE))
    disk = os.path.join(play.folder, MACHINE, "check", "disk.dsk")
    stderr = msx.run([*machine.args, f"-{machine.disk}", disk], play_script(play, out), timeout=600)
    if not os.path.exists(out):
        raise AssertionError(f"{name}: openMSX stopped before the play's report{msx.last_output(stderr)}")
    with open(out) as f:
        return {k: int(v) for k, v in (line.split() for line in f)}


def restore_and_play(name, text, inputs, seconds, counts=None, t0=False, tapes=support.TAPES):
    """Captures, builds and checks a game, and plays it when the check
    passes. Returns the Restored and the play's values, or none."""
    restored = support.restore(game(name, text), MACHINE, tapes)
    if restored.step or restored.status:
        return restored, {}
    return restored, run_play(name, Play(restored.folder, inputs, seconds, counts or {}, t0))


GAMES = {
    "computad": "cas COMPUTAD.CAS\n",
    "gauntlet": """cas GAUNTLET.CAS
side2 GAUNTLEB.CAS
sha1 d9aaa5495dd7d507f1cbdd600ad1c216152ad0a5 d48793329d94266ada63d33c4a2897a85d6400b3
# The loaders select the ROM in page 0 from a copy of the slot register. The
# scan patches the one in RAM. The main game's, loaded at 4400h, is in an
# unread block, which ends with a 16-bit sum of its bytes, so the 1F8h that
# the two patches add goes into the sum.
patch side1:AE88 CD E1 00 > CD E1 FC
patch side1:AED4 CD E4 00 > CD E4 FC
patch side1:E2F3 45 F0 > 3D F2
# Its RAM search adds page 0's RAM slot to the slot register's page 0 bits.
rom keep
""",
}

# play: (game, inputs, seconds of play, breakpoints to count).
PLAYS = {
    # The instructions, the menu's theme 1 and RETURN, then the data tape.
    "computad": ("computad", ["space", "space", "1", "return", "space"], 50, {}),
    # The intro, the players and the character, then the side 2 prompt.
    # 958Bh jumps to the level that the level loader read.
    "gauntlet": ("gauntlet", ["space"] * 4 + ["fire"] * 15 + ["space"] * 8, 180,
                 {"level": 0x958B, "joy": 0xB3FD}),
    # The same, with SHIFT and Right held at the side 2 prompt.
    "gauntlet-keys": ("gauntlet", ["space"] * 4 + ["fire"] * 15 + ["shift+right+space"] * 2, 180,
                      {"level": 0x958B}),
}


class Loads(unittest.TestCase):
    """Computad and Gauntlet, which load during play (docs/BUILD.md, step 5)."""

    @classmethod
    def setUpClass(cls):
        for name in ("COMPUTAD.CAS", "GAUNTLET.CAS", "GAUNTLEB.CAS"):
            support.tape(name)
        with concurrent.futures.ThreadPoolExecutor(len(GAMES)) as pool:
            cls.restored = dict(zip(GAMES, pool.map(lambda name: support.restore(game(name, GAMES[name]), MACHINE),
                                                    GAMES)))
        names = [name for name in PLAYS if cls.restored[PLAYS[name][0]].status == 0]
        with concurrent.futures.ThreadPoolExecutor(max(len(names), 1)) as pool:
            played = dict(zip(names, pool.map(
                lambda name: run_play(name, Play(cls.restored[PLAYS[name][0]].folder, *PLAYS[name][1:])), names)))
        cls.plays = {name: played.get(name, {}) for name in PLAYS}

    def test_the_games_pass_the_check_with_the_service(self):
        for name, restored in self.restored.items():
            with self.subTest(game=name):
                support.assert_passes(self, restored)
                self.assertEqual(restored.snapshot.state["service"], "1")

    def test_computad_loads_theme_1(self):
        values = self.plays["computad"]
        # Theme 1's two blocks: a 16-byte name and 256 bytes, which end at
        # offset 7,560 of the CAS file.
        self.assertEqual(values.get("tapion"), 2, values)
        self.assertEqual(values.get("tapin"), 272, values)
        self.assertEqual(values["pos"], values["start"] + 7560)
        self.assertEqual((values.get("colour3"), values.get("colour9")), (0, 0), values)

    def test_gauntlet_loads_its_main_game_then_a_level_from_side_2(self):
        values = self.plays["gauntlet"]
        self.assertGreater(values.get("joy", 0), 0, values)
        # Side 1 ends at 58,101 bytes, padded to 58,104, and side 2 adds
        # 95,157 data bytes plus 3 padding bytes.
        self.assertEqual(values["s1end"], values["start"] + 58104)
        self.assertEqual(values["total"], values["s1end"] + 95160)
        self.assertGreater(values["pos"], values["s1end"], values)
        self.assertLess(values["pos"], values["total"], values)
        self.assertEqual(values.get("level"), 1, values)
        # The turn-over to side 2 shows light red.
        self.assertEqual((values.get("colour3"), values.get("colour9")), (0, 1), values)

    def test_shift_right_selects_side_two_once(self):
        values = self.plays["gauntlet-keys"]
        self.assertEqual(values.get("colour3"), 0, values)
        self.assertEqual(values.get("colour9"), 1, values)
        self.assertEqual(values.get("level"), 1, values)
        self.assertGreater(values["pos"], values["s1end"], values)


# The games whose loader's stub the scan patches, as folder: the game file,
# the inputs that reach the next load from the check's savestate at 10
# seconds, and the seconds of play.
STUBS = {
    "play-tour91": ("cas TOUR-91.CAS\nside2 TOUR-91B.CAS\n", ["0"], 60),         # the menu's 0, COMENZAR
    "play-madmide": ("cas MAD-MIDE.CAS\n", ["space", "space", "0"], 60),          # the title, then the menu's 0, START
    # Its loader selects the ROM in page 0 itself, with IN A,(0A8h) / AND 0FCh /
    # OR 00h / OUT (0A8h),A.
    "play-desperad": ("cas DESPERAD.CAS\n", ["1"], 60),                           # the menu's 1, Fase 1
}


class Stubs(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        for text, _, _ in STUBS.values():
            for line in text.splitlines():
                support.tape(line.split()[1])
        with concurrent.futures.ThreadPoolExecutor(3) as pool:
            cls.plays = dict(zip(STUBS, pool.map(lambda name: restore_and_play(name, *STUBS[name]), STUBS)))

    def test_a_patched_stub_reaches_the_tape_service(self):
        for name, (restored, values) in self.plays.items():
            with self.subTest(game=name):
                support.assert_passes(self, restored)
                # The patched stub calls the entry in page 3, which calls T0's
                # TAPION, and the position moves past its value at the snapshot.
                self.assertGreater(values["tapion"], 0, values)
                self.assertGreater(values["pos"], values["pos0"], values)


# Moonwalker, with the tape service in T0 (docs/internals/service-and-resident.md, Without a part in page
# 3): its game file, and the inputs from the intro to the main game's load. Its
# loader's stub selects the ROM in page 0, so the scan patches it, and the
# restorer writes the value that selects DOS's mapper there.
MOONWALKER = """cas MOONWALK.CAS
sha1 1787776aeef9420ebb35c3ecb879a7c9a556a512
snapshot at 135
service t0
"""


def probe_restore(restored, setup, breakpoint, values):
    """Run a short probe from the check's 10-second state, before the next load."""
    check = os.path.join(restored.out, "check")
    out = os.path.join(check, "probe.txt")
    if os.path.exists(out):
        os.remove(out)
    machine = msx.read_machine(msx.machine_path(restored.machine))
    stderr = msx.run([*machine.args, f"-{machine.disk}", os.path.join(check, "disk.dsk")], f"""
loadstate {msx.tcl_word(os.path.join(check, "10s"))}
set f [open {msx.tcl_word(out)} w]
{setup}
debug set_bp {breakpoint} {{}} {{safe {{
    puts $::f "{values}"
    close $::f
    stop
}}}}
later 0.1 {{ close $::f; stop }}
""", timeout=120)
    if not os.path.exists(out):
        raise AssertionError(f"openMSX stopped before the probe{msx.last_output(stderr)}")
    with open(out) as f:
        return [int(word) for word in f.read().split()]


class WithoutAPartInPage3(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        support.tape("MOONWALK.CAS")
        cls.restored, cls.values = restore_and_play("t0-moonwalk", MOONWALKER, ["space"] * 3, 120, t0=True)

    def test_moonwalker_loads_its_main_game_through_t0(self):
        support.assert_passes(self, self.restored)
        # From the intro to the end of the main game's 22 KB block, as in a
        # load from the tape.
        self.assertGreater(self.values["tapion"], 0, self.values)
        self.assertEqual(self.values["pos"], 60418, self.values)

    def test_moonwalker_keeps_the_stack_slot_until_tapion(self):
        support.assert_passes(self, self.restored)
        # Enter the loader that builds a stub on the stack at FC9Ah. Keep
        # pages 0-2 as at capture, but try both RAM slots for page 3. The
        # stub must still be there after its OUT (C),L selects T0 in page 0.
        for slots in (0xA5, 0x65):
            with self.subTest(slots=slots):
                result = probe_restore(self.restored, f"""
debug write ioports 0xA8 {slots}
reg SP 0x7F00
reg PC 0x389A
""", sym("t0m.tapion"), "[debug read ioports 0xA8]")
                self.assertEqual(result, [slots & 0xFC | 2])

    def test_the_restorer_writes_the_value_of_the_stubs_selection(self):
        # The header lists the value's place, in the record of the game's
        # page 0, and the scan shows no patch that the build did not apply.
        support.assert_passes(self, self.restored)
        scan, header = self.restored.read("scan.txt"), self.restored.header
        self.assertRegex(scan, r"page0:38B7 .* > .*A4 F6 nn")
        self.assertEqual(scan.count(" > "), 1)
        (record, offset), = header.places
        self.assertEqual(offset, 0x8000 | 0x38CD)
        self.assertEqual(header.records[record][2], 0)
        # With the value, the stub reaches T0 at the main game's load: the
        # tape position moves, as the test above checks.
        self.assertGreater(self.values["tapion"], 0, self.values)


def test_game(name):
    """A test game of tests/<name>.asm, as make test assembles it: its code
    and its symbols."""
    path = os.path.join(support.ROOT, "out", name + ".bin")
    if not os.path.isfile(path):
        raise support.SetupError(f"out/{name}.bin is missing: make test assembles it")
    with open(path, "rb") as f:
        return bytearray(f.read()), support.symbols(name)


def write_tape(name, data):
    """Writes a tape of the test's own in the module's tapes folder, and
    returns the folder."""
    tapes = os.path.join(WORK, "tapes")
    os.makedirs(tapes, exist_ok=True)
    with open(os.path.join(tapes, name), "wb") as f:
        f.write(data)
    return tapes


class BorrowedBySlot(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # tests/borrow.asm as a binary file on tape, then a block of the
        # bytes 0 to 255 (FORMATS.md, CAS data).
        code, symbols = test_game("borrow")
        data = support.binary_tape("BORROW", bytes(code), symbols["start"], bytes(range(256)))
        tapes = write_tape("BORROW.CAS", data)
        # The patch selects slot 2 in page 0, DOS's mapper on the PHC-28S
        # with the Carnivore2, in place of the ROM.
        rom = symbols["rom"] - 0xC000
        text = (f"cas BORROW.CAS\nsha1 {hashlib.sha1(data).hexdigest()}\nservice t0\n"
                f"patch page3:{rom:04X} F6 00 > F6 02\n")
        cls.restored, cls.values = restore_and_play(
            "t0-borrow", text, [], 90, {"passed": symbols["passed"], "failed": symbols["failed"]}, True, tapes)

    def test_tapin_borrows_page_2_outside_the_mapper(self):
        support.assert_passes(self, self.restored)
        self.assertEqual(self.restored.header["H_BORROW"], 2)
        self.assertGreaterEqual(self.values["tapin"], 256, self.values)
        self.assertGreater(self.values["passed"], 0, self.values)
        self.assertEqual(self.values["failed"], 0, self.values)


# The contracts of the tape service's entries (docs/internals/service-and-resident.md, Tape service), from
# the BIOS's code: what each routine returns, and what it keeps. Each case is
# the routine, the opcode that sets the interrupts at the call, AF at the call,
# and what must hold after it: the carry flag, the interrupts, on, off or as
# at the call, the registers that must be as at the call, and for TAPIN the
# tape's block and byte in A, and B. tests/contract.asm calls the entries with BC =
# 1122h, DE = 3344h and HL = 5566h.
DI, EI = 0xF3, 0xFB
ENTRIES = ("tapion", "tapin", "tapiof", "tapoon", "tapout", "tapoof", "stmotr")
CONTRACT = [
    # TAPION disables interrupts, and carry is clear without CTRL+STOP.
    ("tapion", EI, 0x5A01, {"carry": 0, "iff": 0}),
    # TAPIN leaves B = 0, as the BIOS's does: Gauntlet's level loader adds BC to
    # its sum after LD C,A.
    *[("tapin", DI, 0x5A01, {"carry": 0, "iff": 0, "byte": (0, n), "b": 0}) for n in range(4)],
    # TAPIOF and TAPOOF keep every register and flag, and enable interrupts.
    ("tapiof", DI, 0x5AC5, {"iff": 1, "keeps": "af bc de hl"}),
    ("tapiof", EI, 0xA500, {"iff": 1, "keeps": "af bc de hl"}),
    # STMOTR changes only AF, whatever A asks: stop, start or the other state.
    ("stmotr", EI, 0x0001, {"iff": 1, "keeps": "bc de hl"}),
    ("stmotr", DI, 0x0100, {"iff": 0, "keeps": "bc de hl"}),
    ("stmotr", EI, 0xFF00, {"iff": 1, "keeps": "bc de hl"}),
    ("stmotr", DI, 0x0000, {"iff": 0, "keeps": "bc de hl"}),
    # The tape cannot be written: TAPOON and TAPOUT return carry, as the
    # BIOS's do for CTRL+STOP. TAPOON has disabled interrupts by then, and
    # TAPOUT leaves them as they are. Neither changes DE.
    ("tapoon", EI, 0x5A00, {"carry": 1, "iff": 0, "keeps": "de"}),
    ("tapout", EI, 0x5A00, {"carry": 1, "iff": 1, "keeps": "de"}),
    ("tapout", DI, 0x5A00, {"carry": 1, "iff": 0, "keeps": "de"}),
    ("tapoof", DI, 0x5AC5, {"iff": 1, "keeps": "af bc de hl"}),
    ("tapoof", EI, 0xA500, {"iff": 1, "keeps": "af bc de hl"}),
    # The next block, after the stops above.
    ("tapion", DI, 0x0000, {"carry": 0, "iff": 0}),
    *[("tapin", DI, 0x0000, {"carry": 0, "iff": 0, "byte": (1, n), "b": 0}) for n in range(2)],
]
CONTRACT_BLOCKS = [bytes((32 * block + n) & 0xFF for n in range(32)) for block in range(4)]

# The manual tape (docs/internals/service-and-resident.md, The manual tape): the cases, and the key that
# the test gives each read that waits, by its case: RETURN plays on, and
# CTRL+STOP ends the read with carry and leaves the tape stopped, where it was.
# The tape is stopped at the snapshot, and TAPIOF stops it again: after 3 bytes
# of the block, where TAPION reads on to a multiple of 8 before it looks for a
# header, and after 8 bytes, where TAPION and TAPIN look for a header at once.
MANUAL = [
    ("tapion", DI, 0x0000, {"carry": 0, "iff": 0}),
    *[("tapin", DI, 0x0000, {"carry": 0, "iff": 0, "byte": (0, n), "b": 0}) for n in range(3)],
    ("tapiof", DI, 0x0000, {"iff": 1, "keeps": "af bc de hl"}),
    ("tapion", DI, 0x0000, {"carry": 1, "iff": 0}),
    *[("tapin", DI, 0x0000, {"carry": 0, "iff": 0, "byte": (0, n), "b": 0}) for n in range(3, 8)],
    ("tapiof", DI, 0x0000, {"iff": 1, "keeps": "af bc de hl"}),
    ("tapion", DI, 0x0000, {"carry": 1, "iff": 0}),
    ("tapin", DI, 0x0000, {"carry": 1, "iff": 0}),
    ("tapin", DI, 0x0000, {"carry": 0, "iff": 0, "byte": (0, 8), "b": 0}),
]
MANUAL_KEYS = {0: "return", 5: "ctrl+stop", 6: "return", 12: "ctrl+stop", 13: "ctrl+stop", 14: "return"}

# The deepest path of the entry code's stack (src/service.asm, e_sp): a flash
# under the header's compare of TAPION. The tape ends with a header and no
# byte after it, so the fifth TAPION reads the tape's last byte as the
# header's last, and the tape goes back to its start with a flash. The TAPIN
# after it reads the first byte of the tape's first block, the type of a
# binary file.
DEEP = [
    *[("tapion", DI, 0x0000, {"carry": 0, "iff": 0}) for _ in range(5)],
    ("tapin", DI, 0x0000, {"carry": 0, "iff": 0, "a": 0xD0, "b": 0}),
]
STACK_USED = 20  # of the stack's 22 bytes
RESULT = 9  # a result's bytes: IFF, F, A, C, B, E, D, L, H


def contract_tape(contract, first, second=0, bare_header=False):
    """tests/contract.asm as a binary file on tape, with the contract's cases
    and TAPION's entry of its first and second run, then CONTRACT_BLOCKS, and
    with bare_header a header that ends the tape."""
    code, symbols = test_game("contract")
    start = symbols["start"]
    cases = b"".join(bytes([3 * ENTRIES.index(name), iff]) + struct.pack("<H", af) for name, iff, af, _ in contract)
    assert len(contract) <= symbols["CASES"]
    code[symbols["cases"] - start:symbols["cases"] - start + len(cases)] = cases
    for name, entry in (("first", first), ("second", second)):
        struct.pack_into("<H", code, symbols[name] - start, entry)
    data = support.binary_tape("CONTRA", bytes(code), start, *CONTRACT_BLOCKS)
    return data + bytes(-len(data) % 8) + (CAS_HEADER if bare_header else b"")


def contract_script(name, armed=""):
    """The Tcl that follows a contract game until it has called every case,
    and the files of its results: the game's results, the cases whose read
    waited, and the entry code's stack, which the Tcl fills with A5h first.
    The Tcl procedure start begins the watch, and armed is Tcl that it runs
    first. Each read that waits gets its case's key of MANUAL_KEYS, once, and
    the keys go up when the next case starts."""
    symbols = support.symbols("contract")
    files = {kind: os.path.join(WORK, f"{name}-{kind}") for kind in ("results.bin", "waits.txt", "stack.bin")}
    for path in files.values():
        if os.path.exists(path):
            os.remove(path)
    # The stack, from after the scratch bytes to E_STACK, at the page of the
    # part's assembly.
    stack_at = sym("e_a8") + 1
    stack_size = sym("E_STACK") - stack_at
    code = f"[debug read {{MSX Memory Mapper I/O}} 0] == [debug read memory {sym('E_CODE')}]"
    # CTRL is row 6's bit 1, STOP row 7's bit 4 and RETURN row 7's bit 7.
    keys = {"return": "keymatrixdown 7 0x80; later 0.3 {keymatrixup 7 0x80}",
            "ctrl+stop": "keymatrixdown 6 0x02; keymatrixdown 7 0x10"}
    script = f"""
proc poll {{}} {{
    if {{[debug read memory {symbols["done"]}] == 1}} {{
        set f [open {msx.tcl_word(files["results.bin"])} wb]
        puts -nonewline $f [debug read_block memory {symbols["results"]} {2 * RESULT * symbols["CASES"]}]
        close $f
        set f [open {msx.tcl_word(files["waits.txt"])} w]
        puts $f $::waited
        close $f
        set f [open {msx.tcl_word(files["stack.bin"])} wb]
        puts -nonewline $f [debug read_block memory {stack_at} {stack_size}]
        close $f
        stop
    }}
    later 2 poll
}}
set ::waited {{}}
set ::case -1
array set ::keys {{{" ".join(f"{case} {{{keys[key]}}}" for case, key in MANUAL_KEYS.items())}}}
proc start {{}} {{
    {armed}
    for {{set a 0}} {{$a < {stack_size}}} {{incr a}} {{ debug write memory [expr {{{stack_at} + $a}}] 0xA5 }}
    debug set_bp {symbols["run.iff"]} {{}} {{safe {{
        incr ::case
        keymatrixup 6 0x02
        keymatrixup 7 0x10
    }}}}
    debug set_bp {sym("wait")} {{{code}}} {{safe {{
        if {{$::case ni $::waited}} {{
            lappend ::waited $::case
            if {{[info exists ::keys($::case)]}} {{ later 0.2 $::keys($::case) }}
        }}
    }}}}
    later 2 poll
    later 150 {{ error "the game did not call every case within 150 seconds" }}
}}
"""
    return script, files, stack_size


def contract_read(files, stack_size):
    """The results that contract_script's Tcl wrote: the game's results, the
    cases whose read waited, and the bytes that the calls used of the entry
    code's stack."""
    with open(files["results.bin"], "rb") as f, open(files["waits.txt"]) as g, open(files["stack.bin"], "rb") as h:
        untouched = h.read()
        return (f.read(), [int(case) for case in g.read().split()],
                stack_size - (len(untouched) - len(untouched.lstrip(b"\xA5"))))


def contract_results(restored, name):
    """Runs a restored contract game from the check's savestate at 10 seconds
    until it has called every case, and returns contract_read's values."""
    script, files, stack_size = contract_script(name)
    check = os.path.join(restored.out, "check")
    machine = msx.read_machine(msx.machine_path(MACHINE))
    msx.run([*machine.args, f"-{machine.disk}", os.path.join(check, "disk.dsk")],
            f"loadstate {msx.tcl_word(os.path.join(check, '10s'))}\n" + script + "start\n", timeout=600)
    return contract_read(files, stack_size)


def manual_results(restored, name):
    """Restores a contract game's image with /M in the restorer's command
    line, and follows the game from the restorer's switch to it. Returns
    contract_read's values, and the code segment's mode byte, C_MODE, when the
    game has called every case."""
    restorer = support.symbols("snapcas")
    mode = os.path.join(WORK, f"{name}-mode.txt")
    # The game's code is in memory once the restorer switches to its worker:
    # until then, DOS's own code runs at the game's addresses.
    armed = f"""
    set header [binary format H* {CAS_HEADER.hex()}]
    for {{set a 0}} {{$a < [debug size "{MAPPER_RAM}"]}} {{incr a 16384}} {{
        if {{[debug read_block "{MAPPER_RAM}" [expr {{$a + {sym("D_HEADER")}}}] 8] eq $header}} {{
            set f [open {msx.tcl_word(mode)} w]
            puts $f [debug read "{MAPPER_RAM}" [expr {{$a + {sym("D_MODE")}}}]]
            close $f
        }}
    }}
"""
    script, files, stack_size = contract_script(name, armed)
    script += f"debug set_bp {restorer['switch']} $::snapcas {{safe start}}\n"
    with open(os.path.join(restored.out, "CONTRACT.SNP"), "rb") as f:
        image = f.read()
    support.restorer_run(MACHINE, support.NEXTOR, os.path.join(WORK, name + "-run"), {"CONTRACT.SNP": image},
                         ["SNAPCAS CONTRACT /M"], script)
    with open(mode) as f:
        return (*contract_read(files, stack_size), int(f.read()))


def contract_failures(results, path, contract=CONTRACT):
    """What the results of the path's cases, 0 for the first set that the game
    ran and 1 for the second, break of the contract, as a list of texts."""
    failures = []
    for n, (name, iff, af, expect) in enumerate(contract):
        r = results[(path * len(contract) + n) * RESULT:][:RESULT]
        if len(r) < RESULT:
            return failures + [f"case {n} {name}: no result"]
        got = {"iff": r[0], "af": r[2] << 8 | r[1], "bc": r[4] << 8 | r[3], "de": r[6] << 8 | r[5],
               "hl": r[8] << 8 | r[7]}
        before = {"af": af, "bc": 0x1122, "de": 0x3344, "hl": 0x5566}
        said = f"case {n} {name} with AF {af:04X} and interrupts {'on' if iff == EI else 'off'}"
        if "carry" in expect and got["af"] & 1 != expect["carry"]:
            failures.append(f"{said}: carry {got['af'] & 1}")
        if got["iff"] != expect["iff"]:
            failures.append(f"{said}: interrupts {'on' if got['iff'] else 'off'} after it")
        for reg in expect.get("keeps", "").split():
            if got[reg] != before[reg]:
                failures.append(f"{said}: {reg.upper()} {got[reg]:04X}")
        if "b" in expect and got["bc"] >> 8 != expect["b"]:
            failures.append(f"{said}: B {got['bc'] >> 8:02X}")
        byte = expect.get("a")
        if "byte" in expect:
            block, at = expect["byte"]
            byte = CONTRACT_BLOCKS[2 * path + block][at]
        if byte is not None and got["af"] >> 8 != byte:
            failures.append(f"{said}: A {got['af'] >> 8:02X}, the tape has {byte:02X}")
    return failures


class Contracts(unittest.TestCase):
    """Each entry of the tape service returns what the BIOS's routine does and
    keeps what it keeps: through T0's jump table and through the entries in
    page 3, and in the mode without a part in page 3."""

    @classmethod
    def setUpClass(cls):
        games = {}
        for name, cas, text, data in (
                ("contract", "CONTRACT.CAS", "", contract_tape(CONTRACT, T0_TABLE, PART)),
                ("contract-t0", "CONTRAT0.CAS", "service t0\n", contract_tape(CONTRACT, T0_TABLE)),
                ("contract-manual", "CONTRAMA.CAS", "", contract_tape(MANUAL, T0_TABLE)),
                ("contract-deep", "CONTRADE.CAS", "", contract_tape(DEEP, PART, bare_header=True))):
            tapes = write_tape(cas, data)
            games[name] = f"cas {cas}\n" + text

        def run(name):
            restored = support.restore(game(name, games[name]), MACHINE, tapes)
            if restored.step or restored.status:
                return restored, b"", [], 0
            if name == "contract-manual":
                return (restored, *manual_results(restored, name))
            return (restored, *contract_results(restored, name))
        with concurrent.futures.ThreadPoolExecutor(len(games)) as pool:
            cls.runs = dict(zip(games, pool.map(run, games)))

    def test_the_game_calls_the_entries_that_the_scan_did_not_patch(self):
        for name, (restored, *_) in self.runs.items():
            with self.subTest(name=name):
                self.assertNotIn(" > ", restored.read("scan.txt"))

    def test_through_t0s_jump_table(self):
        restored, results, _, _ = self.runs["contract"]
        support.assert_passes(self, restored)
        self.assertEqual(contract_failures(results, 0), [])

    def test_through_the_entries_in_page_3(self):
        restored, results, _, _ = self.runs["contract"]
        # The part is at FCE1h, where the game calls it, and T0 is not the
        # only place of the service.
        header = restored.header
        self.assertEqual((header["H_FLAGS"] & header.service["FLAG_T0"], header["H_P3"]), (0, PART >> 8))
        self.assertEqual(contract_failures(results, 1), [])

    def test_without_a_part_in_page_3(self):
        restored, results, _, _ = self.runs["contract-t0"]
        support.assert_passes(self, restored)
        header = restored.header
        self.assertEqual(header["H_FLAGS"] & header.service["FLAG_T0"], header.service["FLAG_T0"])
        self.assertEqual(contract_failures(results, 0), [])

    def test_ctrl_stop_ends_a_read_that_waits_on_the_stopped_manual_tape(self):
        restored, results, waited, _, mode = self.runs["contract-manual"]
        support.assert_passes(self, restored)
        # The restorer's /M made the tape the manual tape.
        self.assertEqual(mode, 1)
        self.assertEqual(contract_failures(results, 0, MANUAL), [])
        # The reads that waited: after CTRL+STOP the tape is still stopped, so
        # the next read waits too.
        self.assertEqual(waited, sorted(MANUAL_KEYS))

    def test_the_deepest_path_fits_the_entry_codes_stack(self):
        restored, results, _, used = self.runs["contract-deep"]
        support.assert_passes(self, restored)
        self.assertEqual(restored.header["H_P3"], PART >> 8)
        self.assertEqual(contract_failures(results, 0, DEEP), [])
        self.assertEqual(used, STACK_USED)


def guard_tape(loads, reads, writes, target=None):
    """tests/guard.asm as a binary file on tape, for a game that reads so many
    bytes of the tape before its wait and after it, and then writes the
    service's part of page 3, at target or at its first byte, or not."""
    code, symbols = test_game("guard")
    start = symbols["start"]
    for name, value in (("loads", loads), ("reads", reads), ("writes", int(writes))):
        code[symbols[name] - start] = value
    if target is not None:
        struct.pack_into("<H", code, symbols["target"] - start, target)
    return support.binary_tape("GUARD ", bytes(code), start)


GUARD_BLOCK = bytes(range(1, 33))
# The games of Guard, as name: the bytes that the game reads from the tape
# before its wait, those that it reads after it, whether it then writes the
# part, and the tape's side 2. The tape's next block, of 32 bytes, follows the
# game on side 1. With "block", it is side 2 instead. A game that reads it
# before its wait makes the capture turn the tape over, and the snapshot's tape
# is at its end. With "more", side 2 holds another block, which the game never
# reads.
GUARDS = {
    "guard-writes": (0, 8, True, None),
    "guard-reads": (0, 8, False, None),
    "guard-end": (32, 0, True, "block"),
    "guard-last": (0, 32, True, None),
    "guard-side1": (0, 32, True, "more"),
    "guard-side2": (0, 32, True, "block"),
    "guard-on-side2": (0, 8, True, "block"),
    "guard-one-left": (0, 31, True, None),
}


class Guard(unittest.TestCase):
    """The check's guard of the tape service's part of page 3 (docs/internals/service-and-resident.md,
    Check, point 2, and docs/BUILD.md, step 13), on a game that reads the tape and
    writes the part within the check's 60 seconds."""

    @classmethod
    def setUpClass(cls):
        games = {}
        for number, (name, (loads, reads, writes, side2)) in enumerate(GUARDS.items(), 1):
            cas = f"GUARD{number}"
            side1, block = guard_tape(loads, reads, writes), support.cas_file(GUARD_BLOCK)
            if side2 != "block":
                side1 += bytes(-len(side1) % 8) + block
            if side2:
                write_tape(cas + "B.CAS", block if side2 == "block" else support.cas_file(bytes(range(33, 65))))
            games[name] = f"cas {cas}.CAS\n" + (f"side2 {cas}B.CAS\n" if side2 else "")
            tapes = write_tape(cas + ".CAS", side1)
        with concurrent.futures.ThreadPoolExecutor(len(games)) as pool:
            cls.restored = dict(zip(games, pool.map(
                lambda name: support.restore(game(name, games[name]), MACHINE, tapes), games)))

    def test_the_images_have_the_part_where_the_game_writes(self):
        for name, restored in self.restored.items():
            with self.subTest(game=name):
                self.assertIsNone(restored.step, restored)
                header = restored.header
                self.assertEqual((header["H_FLAGS"] & header.service["FLAG_T0"], header["H_P3"]), (0, PART >> 8))
                # The game calls the entries in page 3: the scan sent its calls there.
                self.assertIn("CD E1 00 > CD E1 FC  call of TAPION\n", restored.read("scan.txt"))
                self.assertEqual(restored.snapshot.state["service"], "1")

    def test_a_game_that_writes_the_part_fails_point_2(self):
        restored = self.restored["guard-writes"]
        support.assert_fails(self, restored, 2, "the game writes FCE1h, in the tape service's part of page 3, from C0")
        self.assertEqual(len(restored.lines(2)), 1)

    def test_a_write_after_the_service_has_read_the_tape_to_its_end_does_not_count(self):
        # The game writes the part as guard-writes does, and its tape is at
        # side 2's end at the snapshot: 7 Card Stud's case.
        restored = self.restored["guard-end"]
        support.assert_passes(self, restored)
        self.assertIn("side 2 inserted", restored.read("snap/log.txt"))
        side1 = len(guard_tape(*GUARDS["guard-end"][:3]))
        self.assertEqual(restored.snapshot.num("tapepos"), side1 + -side1 % 8 + 8 + len(GUARD_BLOCK))

    def test_a_write_after_the_game_has_read_the_tapes_last_byte_does_not_count(self):
        # The game reads the tape's last block after the restore, and then
        # writes the part. The automatic tape is back at its start by then, so
        # the check notes the end where the service leaves it.
        restored = self.restored["guard-last"]
        support.assert_passes(self, restored)
        self.assertLess(restored.snapshot.num("tapepos"), len(guard_tape(0, 32, True)) + 8)

    def test_a_write_after_the_last_byte_of_side_2_does_not_count(self):
        # The game's tape is at side 1's end at the snapshot. After the
        # restore the game reads side 2, which is one block, and then writes
        # the part.
        restored = self.restored["guard-side2"]
        support.assert_passes(self, restored)
        self.assertNotIn("side 2 inserted", restored.read("snap/log.txt"))

    def test_side_1s_end_of_a_tape_with_two_sides_is_not_the_tapes_end(self):
        # The same game, whose tape has a side 2 that it has not read.
        support.assert_fails(self, self.restored["guard-side1"], 2,
                             "the game writes FCE1h, in the tape service's part of page 3, from C0")

    def test_a_write_before_the_last_byte_of_side_2_fails_point_2(self):
        # The game reads 8 bytes of side 2's block of 32, and then writes.
        support.assert_fails(self, self.restored["guard-on-side2"], 2,
                             "the game writes FCE1h, in the tape service's part of page 3, from C0")

    def test_one_unread_byte_is_not_padding(self):
        support.assert_fails(self, self.restored["guard-one-left"], 2,
                             "the game writes FCE1h, in the tape service's part of page 3, from C0")

    def test_the_services_own_writes_during_the_games_tape_calls_do_not_count(self):
        support.assert_passes(self, self.restored["guard-reads"])


class TapeEnd(unittest.TestCase):
    """7 Card Stud, as shipped (docs/BUILD.md, step 13). Its snapshot is in the
    middle of its load. The restored game loads the rest of its tape through
    the tape service, and then keeps its own values in the service's part of
    page 3. Those writes do not count for point 2, because the service has
    read the tape to its end."""

    @classmethod
    def setUpClass(cls):
        support.tape("7-CARD.CAS")
        cls.restored = support.restore(support.shipped_copy(os.path.join(GAMES_DIR, "tape-end-7card"), "7-CARD"),
                                       MACHINE)
        cls.values, cls.part = {}, b""
        if cls.restored.step or cls.restored.status:
            return
        # At the check's last savestate, 60 seconds after the restore: the
        # service's tape position, the tape's end and its start, from the code
        # segment, and the part's bytes in the game's memory.
        check = os.path.join(cls.restored.out, "check")
        out = os.path.join(WORK, "tape-end.txt")
        if os.path.exists(out):
            os.remove(out)
        fields = " ".join(f"{name} {sym('D_' + name.upper())}" for name in ("pos", "total", "start"))
        machine = msx.read_machine(msx.machine_path(MACHINE))
        msx.run([*machine.args, f"-{machine.disk}", os.path.join(check, "disk.dsk")], f"""
loadstate {msx.tcl_word(os.path.join(check, "60s"))}
set f [open {msx.tcl_word(out)} w]
for {{set a 0}} {{$a < [debug size "{MAPPER_RAM}"]}} {{incr a 16384}} {{
    if {{[debug read_block "{MAPPER_RAM}" [expr {{$a + {sym("D_HEADER")}}}] 8] eq [binary format H* {CAS_HEADER.hex()}]}} {{
        foreach {{name offset}} {{{fields}}} {{
            binary scan [debug read_block "{MAPPER_RAM}" [expr {{$a + $offset}}] 3] cu3 b
            puts $f "$name [expr {{[lindex $b 0] | ([lindex $b 1] << 8) | ([lindex $b 2] << 16)}}]"
        }}
    }}
}}
binary scan [debug read_block memory {PART} {sym("e_sp") - PART}] H* part
puts $f "part $part"
close $f
stop
""", timeout=120)
        with open(out) as f:
            cls.values = dict(line.split() for line in f)
        cls.part = bytes.fromhex(cls.values.pop("part"))

    def test_the_image_passes_the_check_with_the_part_in_page_3(self):
        support.assert_passes(self, self.restored)
        header = self.restored.header
        self.assertEqual((header["H_FLAGS"] & header.service["FLAG_T0"], header["H_P3"]), (0, PART >> 8))

    def test_the_restored_game_reads_its_tape_to_its_end(self):
        tape = len(support.read_tape("7-CARD.CAS"))
        total = tape + -tape % 8
        # The snapshot is at a TAPION call in the middle of the tape.
        self.assertEqual(self.restored.snapshot.state["service"], "1")
        self.assertLess(self.restored.snapshot.num("tapepos"), total // 2)
        # After 60 seconds the position is at the tape's last byte, with only
        # the file's padding left, and the tape has not gone back to its start.
        start, pos, end = (int(self.values[name]) for name in ("start", "pos", "total"))
        self.assertEqual((end - start, end - pos), (total, total - tape))
        self.assertLessEqual(end - pos, 7)

    def test_the_game_writes_the_part(self):
        support.assert_passes(self, self.restored)
        # The part's code after E_STOP is the service's until the game writes
        # over it.
        code = sym("E_STOP") + 1 - PART
        built = support.service().parts["page3"][:len(self.part)]
        self.assertEqual(self.part[:7 * 3], built[:7 * 3])
        self.assertNotEqual(self.part[code:], built[code:])


# The game files that Parts builds, as name: the shipped game file's folder
# below games/ and the lines added to its game.txt.
PARTS = {
    # Athletic Land's page 3 also has room for the part at F9E1h.
    "s17-at": ("ENGESOFT/ATHLETIC", ["service at F9E1"]),
    # Chase H.Q.'s page 3 has no room for the part, so build.py takes the mode
    # without a part in page 3 itself.
    "s17-romkeep": ("CHASE-H", ["rom keep"]),
}


def build_part(name):
    """Captures, builds and checks a copy of a shipped game file with lines
    added to its game.txt."""
    shipped, extra = PARTS[name]
    folder = support.shipped_copy(os.path.join(GAMES_DIR, name), shipped)
    with open(os.path.join(folder, "game.txt"), "a") as f:
        f.writelines(line + "\n" for line in extra)
    return support.restore(folder, MACHINE)


class Parts(unittest.TestCase):
    """The place of the service's part of page 3 by the game file's lines
    (docs/BUILD.md, step 17)."""

    @classmethod
    def setUpClass(cls):
        for name in ("ENGESO06.CAS", "CHASE-H.CAS", "CHASEB.CAS"):
            support.tape(name)
        with concurrent.futures.ThreadPoolExecutor(len(PARTS)) as pool:
            cls.restored = dict(zip(PARTS, pool.map(build_part, PARTS)))

    def test_service_at_places_the_part_there(self):
        restored = self.restored["s17-at"]
        support.assert_passes(self, restored)
        self.assertIn(f"moved {0xF9E1} ", restored.read("build.txt"))
        self.assertEqual(restored.header["H_P3"], 0xF9)

    def test_rom_keep_stops_the_build_without_room_in_page_3(self):
        restored = self.restored["s17-romkeep"]
        self.assertEqual((restored.step, restored.status), ("build.py", 1), restored)
        self.assertIn("rom keep needs it", restored.error)


if __name__ == "__main__":
    unittest.main()


# The machine of SubRom: an NMS 8250 with only its own mapper, in slot 3-2,
# under Nextor. Its sub-ROM is in slot 3-0.
ONE_SLOT = "test/nms8250-512k-sunriseide"


def memory_at_the_checks_end(restored, address):
    """The byte at an address of a restored game, 60 seconds after the
    restore, from the check's last savestate."""
    out = os.path.join(restored.out, "byte.txt")
    if os.path.exists(out):
        os.remove(out)
    machine = msx.read_machine(msx.machine_path(restored.machine))
    script = f"""
loadstate {msx.tcl_word(os.path.join(restored.out, "check", "60s"))}
later 0.1 {{
    set f [open {msx.tcl_word(out)} w]
    puts $f [debug read memory {address}]
    close $f
    stop
}}
"""
    stderr = msx.run([*machine.args, f"-{machine.disk}", os.path.join(restored.out, "check", "disk.dsk")], script,
                     timeout=120)
    if not os.path.exists(out):
        raise AssertionError(f"openMSX stopped before it read the byte{msx.last_output(stderr)}")
    with open(out) as f:
        return int(f.read())


class SubRom(unittest.TestCase):
    """T0's calls of the sub-ROM on a machine that has the sub-ROM in the slot
    of DOS's mapper (docs/internals/service-and-resident.md, T0 and the sub-ROM in one slot), on a game
    that calls the sub-ROM through the BIOS and then reads the tape, within
    the check's 60 seconds."""

    NAME, LINES, COMPACT = "subrom", "", False

    @classmethod
    def setUpClass(cls):
        # tests/subrom.asm as a binary file on tape, then a block of the bytes
        # 1 to 32 (FORMATS.md, CAS data).
        code, cls.symbols = test_game("subrom")
        data = support.binary_tape("SUBROM", bytes(code), cls.symbols["start"])
        data += bytes(-len(data) % 8) + support.cas_file(GUARD_BLOCK)
        tape = cls.NAME.upper() + ".CAS"
        tapes = write_tape(tape, data)
        cls.restored = support.restore(game(cls.NAME, f"cas {tape}\n" + cls.LINES), ONE_SLOT, tapes)

    def test_t0_replaces_the_rom_in_the_sub_roms_slot(self):
        support.assert_passes(self, self.restored)
        header = self.restored.header
        self.assertEqual(header["H_FLAGS"], header.service["FLAG_T0"] if self.COMPACT else 0)
        state = self.restored.snapshot.state
        self.assertEqual(state["service"], "1")
        # Page 0 selects the main ROM in slot 0, so T0 replaces it, and page 3
        # the RAM in slot 3, where the sub-ROM is.
        self.assertEqual(int(state["a8"], 16) & 0xC3, 0xC0)

    def test_the_tape_serves_after_the_bios_has_called_the_sub_rom(self):
        # Before, CALSLT's write of slot 3's subslot register took T0 from
        # under its own code, and the tape's entries were the ROM's.
        self.assertIsNone(self.restored.step, self.restored)
        self.assertEqual(memory_at_the_checks_end(self.restored, self.symbols["result"]), 1)
        # t_fix must restore SLTTBL[3]'s page-0 bits to T0's subslot (2), not sub-ROM (0).
        self.assertEqual(memory_at_the_checks_end(self.restored, 0xFCC8) & 3, 2)

    def test_tapin_keeps_the_callers_mapper_segment(self):
        support.assert_passes(self, self.restored)
        # TAPION through T0. Then select segment 9 in the borrowed page
        # and call TAPIN from page 3, with the stack also in page 3.
        # The standard service uses its FCE4h entry when T0 is hidden.
        page = self.restored.header["H_BORROW"]
        entry = T0_TABLE if page else PART
        # Only five bits select a bank on this 512 KB machine.
        bank = f"[expr {{[debug read {{MSX Memory Mapper I/O}} {page}] & 31}}]"
        values = probe_restore(self.restored, f"""
reg BC {0xFC + page}
reg HL {entry + 3}
reg PC {self.symbols["mapper_test"]}
""", self.symbols["mapper_done"], f"[expr {{[reg AF] >> 8}}] {bank}")
        self.assertEqual(values, [1, 9])


class CompactSubRom(SubRom):
    NAME, LINES = "subrom-t0", "\n# Exercise the compact service.\nservice t0\n"
    COMPACT = True

    # Compact T0 has no page 3 trampoline for a shared-slot sub-ROM call.
    @unittest.expectedFailure
    def test_the_tape_serves_after_the_bios_has_called_the_sub_rom(self):
        super().test_the_tape_serves_after_the_bios_has_called_the_sub_rom()


class TapeServiceEdgeCases(unittest.TestCase):
    """Direct checks of tape.inc fixes: .pad after an empty 0-byte block,
    CTRL+STOP during tapin.header in /M mode, and GRAPH rewind on tapion
    with the motor already running in /M mode."""

    def test_pad_ctrl_stop_and_tapion_graph_with_motor_on(self):
        svc = support.service()
        sy = support.symbols("service")
        code = svc.parts["code"] + bytes(24)  # two side records, aligned
        start = len(code)
        seg = 8
        out = os.path.join(WORK, "tape_edges.txt")
        if os.path.exists(out):
            os.remove(out)
        # Put code segment in mapper segment 8, page 3 part at FCE1h, and run
        # three short calls via a stub at C000h..C004h (CALL FCE4h/FCE1h; NOP).
        # Case A tape: empty header right before side-1 padding (D_S1REAL = start+8, D_S1END = start+16).
        tape_a = CAS_HEADER + bytes(8) + b"\x55" * 8
        # Case B tape: header + data (D_S1REAL = start+64, D_S1END = start+72).
        tape_b = CAS_HEADER + b"\x11" * 8
        # Case C tape: header + filler + header (tapion from start+24 with GRAPH held rewinds to start+8).
        tape_c = CAS_HEADER + b"\xAA" * 8 + b"\xBB" * 8 + CAS_HEADER + b"\xCC" * 8

        script = f"""
proc setup_tape {{tape_hex pos s1real s1end total mode stop_flag}} {{
    debug write ioports 0xFC {seg}
    set img [binary format H* {code.hex()}$tape_hex]
    debug write_block memory 0x0000 $img
    # D_POS..D_START are little-endian 24-bit values.
    debug write_block memory {sy["D_POS"]} [binary format H* [format %02X%02X%02X [expr {{$pos & 0xFF}}] [expr {{($pos >> 8) & 0xFF}}] [expr {{($pos >> 16) & 0xFF}}]]]
    debug write_block memory {sy["D_S1END"]} [binary format H* [format %02X%02X%02X [expr {{$s1end & 0xFF}}] [expr {{($s1end >> 8) & 0xFF}}] [expr {{($s1end >> 16) & 0xFF}}]]]
    debug write_block memory {sy["D_TOTAL"]} [binary format H* [format %02X%02X%02X [expr {{$total & 0xFF}}] [expr {{($total >> 8) & 0xFF}}] [expr {{($total >> 16) & 0xFF}}]]]
    debug write_block memory {sy["D_START"]} [binary format H* [format %02X%02X%02X [expr {{{start} & 0xFF}}] [expr {{({start} >> 8) & 0xFF}}] [expr {{({start} >> 16) & 0xFF}}]]]
    debug write_block memory {sy["D_S1REAL"]} [binary format H* [format %02X%02X%02X [expr {{$s1real & 0xFF}}] [expr {{($s1real >> 8) & 0xFF}}] [expr {{($s1real >> 16) & 0xFF}}]]]
    debug write memory {sy["D_SEGS"]} {seg}
    debug write memory {sy["D_MODE"]} $mode
    debug write memory {sy["D_FRAMES"]} 1
    debug write memory {sy["D_COUNT"]} 2
    # Fill in the start, data end, padded end and colour for each side.
    set row {sy["D_TABLE"]}
    foreach value [list {start} $s1real $s1end 3 $s1end $total $total 9] size {{3 3 3 1 3 3 3 1}} {{
        debug write_block memory $row [string range [binary format i $value] 0 [expr {{$size - 1}}]]
        incr row $size
    }}
    debug write memory {sy["D_SIDE"]} 0
    debug write_block memory {sy["D_BORDER"]} [binary format s {sy["D_VDP7"]}]
    debug write_block memory {sy["D_SCREEN"]} [binary format s {sy["D_VDP1"]}]
    debug write memory {sy["E_STOP"]} $stop_flag
    debug write ioports 0xFC $::dos0
}}
proc code_pos24 {{}} {{
    debug write ioports 0xFD {seg}
    binary scan [debug read_block memory [expr {{0x4000 + {sy["D_POS"]}}}] 3] cu* b
    debug write ioports 0xFD $::dos1
    expr {{[lindex $b 0] | ([lindex $b 1] << 8) | ([lindex $b 2] << 16)}}
}}
set ::stage 0
set ::waits 0
set ::side_a_calls 0
set ::results {{}}
debug set_bp {support.symbols("snapcas")["check_roms"]} $::snapcas {{safe {{
    if {{$::stage != 0}} return
    set ::dosslot [debug read memory {support.symbols("snapcas")["dos_slot"]}]
    set ::dos0 [debug read memory {support.symbols("snapcas")["dos_seg0"]}]
    set ::dos1 [debug read memory {support.symbols("snapcas")["dos_seg1"]}]
    debug write_block memory {sy["E_ENTRY"]} [binary format H* {svc.parts["page3"].hex()}]
    debug write memory {sy["E_SLOT"]} $::dosslot
    debug write memory {sy["E_T0"]} $::dos0
    debug write memory {sy["E_CODE"]} {seg}
    debug write memory {sy["E_FC"]} $::dos0
    # Stub at C000h: CALL E_TAPIN (FCE4h) or E_TAPION (FCE1h), return to C003h.
    debug write_block memory 0xC000 [binary format H* CDE4FC00]
    reg SP 0xC800
    set ::stage 1
    setup_tape {tape_a.hex()} {start} {start + 8} {start + 16} {start + 24} 0 0
    reg PC 0xC000
}}}}
debug set_bp 0xC003 {{$::stage > 0}} {{safe {{
    if {{$::stage == 1}} {{
        lappend ::results "pad=[format %02X [expr {{([reg AF] >> 8) & 0xFF}}]],[expr {{[reg AF] & 1}}],[code_pos24]"
        set ::stage 2
        set ::waits 0
        setup_tape {tape_b.hex()} {start} {start + 64} {start + 72} {start + 72} 1 0
        reg PC 0xC000
    }} elseif {{$::stage == 2}} {{
        lappend ::results "stopc=[expr {{[reg AF] & 1}}],[code_pos24],$::waits"
        keymatrixup 6 0x02; keymatrixup 7 0x10
        set ::stage 3
        set ::side_a_calls 0
        debug write_block memory 0xC000 [binary format H* CDE1FC00]
        # Manual mode stopped by TAPIOF (E_STOP=1, PPI port C bit 4=0) with GRAPH held:
        # must rewind via wait once (not double-rewind through .auto).
        debug write ioports 0xAA [expr {{[debug read ioports 0xAA] & ~0x10}}]
        keymatrixdown 6 0x04
        setup_tape {tape_c.hex()} {start + 24} {start + 64} {start + 72} {start + 72} 1 1
        reg PC 0xC000
    }} elseif {{$::stage == 3}} {{
        keymatrixup 6 0x04
        lappend ::results "graph=[code_pos24],$::side_a_calls"
        set f [open {msx.tcl_word(out)} w]
        puts $f [join $::results " "]
        close $f
        stop
    }}
}}}}
debug set_bp {sy["tapin.header"]} {{$::stage == 2 && [debug read {{MSX Memory Mapper I/O}} 0] == {seg}}} {{safe {{
    # Trigger CTRL+STOP after entering tapin.header so next_byte hits .stop_c.
    debug write memory {sy["E_STOP"]} 1
    keymatrixdown 6 0x02; keymatrixdown 7 0x10
}}}}
debug set_bp {sy["wait"]} {{$::stage == 2 && [debug read {{MSX Memory Mapper I/O}} 0] == {seg}}} {{safe {{
    incr ::waits
}}}}
debug set_bp {sy["tapin.stop_c"]} {{$::stage == 2 && [debug read {{MSX Memory Mapper I/O}} 0] == {seg}}} {{safe {{
    keymatrixup 6 0x02; keymatrixup 7 0x10
}}}}
debug set_bp {sy["select_side"]} {{$::stage == 3 && [debug read {{MSX Memory Mapper I/O}} 0] == {seg}}} {{safe {{
    incr ::side_a_calls
}}}}
debug set_bp {sy["release"]} {{$::stage == 3 && [debug read {{MSX Memory Mapper I/O}} 0] == {seg}}} {{safe {{
    keymatrixup 6 0x04
}}}}
"""
        support.restorer_run(support.PHC28S, support.NEXTOR, os.path.join(WORK, "tape_edges"),
                             {"E.SNP": support.synthetic_image((0, 0), [])}, ["SNAPCAS E"], script)
        with open(out) as f:
            got = f.read().strip()
        self.assertEqual(got, f"pad=FF,0,{start + 16} stopc=1,{start},1 graph={start + 8},1")


class SplitGuard(unittest.TestCase):
    """The check's guard of a part whose code block a game file's service at
    puts apart (docs/internals/service-and-resident.md, Build), on the guard game: a write into the code
    block fails point 2, and the service's own code there, which reads the
    tape and writes its scratch bytes, does not."""

    CODE = 0xC100

    @classmethod
    def setUpClass(cls):
        games = {}
        for name, (reads, target) in {"split-writes": (8, cls.CODE), "split-reads": (8, None)}.items():
            cas = name.upper().replace("-", "")[:8]
            side1 = guard_tape(0, reads, target is not None, target)
            side1 += bytes(-len(side1) % 8) + support.cas_file(GUARD_BLOCK)
            tapes = write_tape(cas + ".CAS", side1)
            games[name] = f"cas {cas}.CAS\nservice at FCE1 {cls.CODE:04X}\n"
        with concurrent.futures.ThreadPoolExecutor(len(games)) as pool:
            cls.restored = dict(zip(games, pool.map(
                lambda name: support.restore(game(name, games[name]), MACHINE, tapes), games)))

    def test_a_game_that_writes_the_code_block_fails_point_2(self):
        restored = self.restored["split-writes"]
        self.assertIn(f"partcode {self.CODE}", restored.read("build.txt"))
        support.assert_fails(self, restored, 2, f"the game writes {self.CODE:04X}h, in the tape service's part")

    def test_the_service_runs_from_its_code_block_and_its_own_writes_do_not_count(self):
        support.assert_passes(self, self.restored["split-reads"])


class SubRomSplit(SubRom):
    """The same on a part whose code block a game file's service at puts
    apart, so that T0's stubs and its call of the sub-ROM run the code block's
    moved addresses (docs/internals/service-and-resident.md, Build)."""

    NAME, LINES = "subrom-split", "service at FCE1 C480\n"

    def test_the_part_is_split(self):
        self.assertIn(f"partcode {0xC480}", self.restored.read("build.txt"))

