"""The check on games (docs/internals/restorer-and-check.md, Check): point 3, which fails a reboot,
a crash into RST 38h or a stalled tape read, point 4, which fails a game that stops at a
BASIC error, what check.tcl leaves in the report when one of its own
callbacks fails, and point 1's limit for the restore. check.py's reading of a report is in tests/test_gate.py, and
point 2's guard in tests/test_service.py. Emulator tier."""
import concurrent.futures
import os
import unittest

import support
import check
import gamefile
import msx

WORK = support.work("check")
PHC28S = support.PHC28S

# The game files that Reboots checks, as name: the shipped game file's folder
# below games/, the machine, whether to omit the machine file and, optionally,
# whether to omit the shared patches.
GAMES = {
    # Reboots to the boot screen on the PHC-28S without its machine's game file,
    # whose capture without the Carnivore2 fixes it.
    "s16-aliens": ("SUPERMSX/ALIENS", "phc28s-ram64k-carnivore2", True),
    # Reboots into DOS on the VG-8020, whose AUTOEXEC.BAT runs SNAPCAS.COM again,
    # without its machine's game file, whose capture without the Carnivore2 fixes it.
    "s16-konami-vg": ("KONAMI", "vg8020-carnivore2", True),
    # The original capture resets the VG-8020 and starts its ROM copy. The
    # shipped override avoids the reset and makes page 2 available for the
    # sound patches. Omit both to exercise the reset check.
    "s16-japan": ("SUPERMSX/JAPAN", "vg8020-carnivore2", True, True),
    # Passes the tail's jump address again with its own code.
    "s16-enchante": ("ENCHANTE", "phc28s-ram64k-carnivore2", False),
    # Keeps BASIC's banner on its restored screen.
    "s16-robe": ("016-ROBE", "phc28s-ram64k-carnivore2", False),
    # Never reaches the reset that its capture shows 8.7 seconds after the
    # snapshot, without its machine's game file.
    "s16-konami": ("KONAMI", "phc28s-ram64k-carnivore2", True),
    # Resets the PHC-28S on purpose after the restore, and starts its game.
    "s16-bumper": ("BUMPER", "phc28s-ram64k-carnivore2", False),
    # Resets the VG-8020 on purpose after the restore, and one savestate catches
    # the boot screen before the game starts.
    "s16-raider": ("SUPERMSX/RAIDER18", "vg8020-carnivore2", False),
    # Without the machine's capture override, the loader leaves page 2 in
    # empty slot 2 and the CPU runs FFh bytes there (RST 38h).
    "s16-miner": ("SUPERMSX/MINER", "vg8020-carnivore2", True),
}


def check_copy(name, shipped, machine, without_machine=False, without_patches=False):
    """Captures, builds and checks a copy of a shipped game file in WORK,
    without its machine's game file or without its patch lines."""
    folder = support.shipped_copy(os.path.join(WORK, "games", name), shipped)
    if without_machine:
        os.remove(gamefile.machine_file(folder, machine))
    if without_patches:
        path = os.path.join(folder, "game.txt")
        with open(path, encoding="utf-8") as f:
            lines = [line for line in f if not line.startswith("patch ")]
        with open(path, "w", encoding="utf-8") as f:
            f.writelines(lines)
    game = gamefile.read_game(folder, machine)
    for tape in (game.tape, game.side2):
        if tape:
            support.tape(tape)
    return support.restore(folder, machine)


class Reboots(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with concurrent.futures.ThreadPoolExecutor(len(GAMES)) as pool:
            cls.restored = dict(zip(GAMES, pool.map(lambda name: check_copy(name, *GAMES[name]), GAMES)))

    def passes_with_note(self, name, note):
        """The game passes the check, and point 3 holds a line with the note."""
        restored = self.restored[name]
        support.assert_passes(self, restored)
        self.assertTrue(any(note in line for line in restored.lines(3)), restored)

    def test_a_reboot_to_the_boot_screen_fails_point_3(self):
        support.assert_fails(self, self.restored["s16-aliens"], 3, "the screen shows the BIOS's boot screen")

    def test_a_reboot_into_dos_fails_point_3(self):
        support.assert_fails(self, self.restored["s16-konami-vg"], 3, "SNAPCAS.COM starts again")

    def test_a_reset_that_starts_the_game_passes_point_3(self):
        self.passes_with_note("s16-japan", "the machine resets")

    def test_a_game_that_passes_the_tails_jump_again_passes_point_3(self):
        support.assert_passes(self, self.restored["s16-enchante"])

    def test_a_restored_screen_with_basics_banner_passes_point_3(self):
        support.assert_passes(self, self.restored["s16-robe"])

    def test_a_reset_whose_boot_screen_one_savestate_catches_passes_point_3(self):
        self.passes_with_note("s16-raider", "the screen shows the BIOS's boot screen")

    def test_a_restore_that_skips_the_captures_reset_fails_point_3(self):
        support.assert_fails(self, self.restored["s16-konami"], 3, "the restored game does not")

    def test_a_crash_into_rst_38h_fails_point_3(self):
        support.assert_fails(self, self.restored["s16-miner"], 3, "the CPU runs FFh bytes")

    def test_a_reset_on_the_phc28s_is_noted(self):
        self.passes_with_note("s16-bumper", "the machine resets")


# The game files that BasicErrors checks: Field Master without its patch line,
# which stops at "Overflow in 130", and Aritmo, from Turbo Pack A, which runs its
# BASIC program without an error.
BASIC_GAMES = ("FIELD-MA", "001-ARIO")


class BasicErrors(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with concurrent.futures.ThreadPoolExecutor(len(BASIC_GAMES)) as pool:
            cls.restored = dict(zip(BASIC_GAMES, pool.map(
                lambda name: check_copy(name, name, PHC28S, without_patches=True), BASIC_GAMES)))

    def test_a_stop_at_a_basic_error_fails_point_4(self):
        support.assert_fails(self, self.restored["FIELD-MA"], 4, "the screen shows Overflow in 130")

    def test_a_basic_program_without_an_error_passes_point_4(self):
        support.assert_passes(self, self.restored["001-ARIO"])


class Script(unittest.TestCase):
    """check.tcl's procedures in openMSX's C-BIOS machine, which needs no
    system ROMs: what it leaves in the report when it cannot go on."""

    def report(self, start, restore=120):
        """The report of check.tcl with the Tcl start after it, in the C-BIOS
        machine. restore is the seconds that the restore may take."""
        folder = support.temp(self)
        report = os.path.join(folder, "report.txt")
        settings = {"report": msx.tcl_word(report), "restore": str(restore), "snap": msx.tcl_word(folder),
                    "pages": "0",
                    "kv": "{pc 0000 a8 00}", "capreset": "{}", "state": "snapcas-test", "name": "TEST",
                    "com": "{0 0 0}", "stop": "{}", "tail": "{0 25 3 21}", "free": "{}", "service": "0",
                    "patched": "{}", "part": "{}", "partcode": "{}", "moved": "{}", "cpos": "{}", "ended": "{}"}
        script = ("".join(f"set ::C({k}) {v}\n" for k, v in settings.items())
                  + msx.tcl("tcl/memory.tcl") + msx.tcl("tcl/check.tcl") + start)
        support.cbios(script)
        with open(report) as f:
            return f.read()

    def test_an_error_of_a_callback_fails_its_point_in_the_report(self):
        first = self.report("later 1 {error boom}\n")
        self.assertEqual(first, "point 1: fail\n  check: boom\n")
        after_point_1 = "write_report\nset ::point 2\nlater 1 {for_point 3 {error boom}}\n"
        later = self.report(after_point_1)
        self.assertEqual(later, "point 1: pass\npoint 3: fail\n  check: boom\n")
        # check.py takes both for a check that fails, and not for a run that
        # broke.
        self.assertEqual((check.verdict(first), check.verdict(later)), (3, 3))

    def test_a_check_that_never_ends_stops_at_its_deadline(self):
        report = self.report("")
        self.assertEqual(report, "point 1: fail\n  check: the check did not end within 600 seconds\n")
        self.assertEqual(check.verdict(report), 3)
        # The deadline grows with the seconds that the restore may take.
        self.assertEqual(self.report("", restore=150),
                         "point 1: fail\n  check: the check did not end within 630 seconds\n")

    def test_a_restore_that_never_reaches_the_tail_fails_point_1_at_its_limit(self):
        report = self.report("safe start_check\n", restore=7)
        self.assertEqual(report.splitlines()[:2], ["point 1: fail", "  the tail's jump did not run within 7 seconds"])
        self.assertEqual(check.verdict(report), 3)

    def test_a_large_image_gets_the_seconds_to_read_it_from_a_slow_disk(self):
        # An image up to 184 KB keeps the 120 seconds. Altered Beast's 364,544
        # bytes take about 125 seconds from the HB-F700P's floppy drive.
        self.assertEqual([check.restore_seconds(size) for size in (0, 16384, 184320, 364544, 700000)],
                         [120, 120, 120, 208, 371])

    def test_a_wait_in_a_bios_helper_needs_six_samples_without_progress(self):
        # A helper with a direct return to the reader. A deeper stack
        # word may match by coincidence, as can an address in another ROM.
        report = self.report("""
proc motor_on {} { return 1 }
proc page0_selects {slot sub} { return $::main_rom }
proc reg {name} { return $::regs($name) }
proc word_at {address} { return $::words([hex 4 $address]) }
array set ::regs {PC 0x0475 SP 0xD000 IFF 0}
set ::words(D002) 0x1ADE
set ::n 6
foreach test {clock service rom stack interrupts stuck} {
    set ::tape_wait {}
    set ::C(service) [expr {$test eq "service"}]
    set ::main_rom [expr {$test ne "rom"}]
    for {set i 0} {$i < $::n} {incr i} {
        set ::words(FC9E) [expr {$test eq "clock" ? $i : 0}]
        set ::words(D000) [expr {$test eq "stack" && !$i ? 0x4000 : 0x1ADE}]
        set ::regs(IFF) [expr {$test eq "interrupts" && !$i}]
        lappend ::tape_wait [tape_wait_jiffy [reg PC]]
    }
    set ::tape_at_restore [tape_wait_jiffy 0x1A7B]
    write_point3
}
stop
""")
        self.assertEqual(report.splitlines()[:6], ["point 3: pass"] * 5 + ["point 3: fail"])
        self.assertIn("the BIOS is waiting for tape data at all 6 samples", report)

    def test_first_difference_and_tape_read_guards(self):
        report = self.report("""
set ::C(cpos) {}
set d1 [first_difference [binary format H* 0102] [binary format H* 010203]]
set d2 [tape_read]
set ::K(a8) [format %02X [debug read ioports 0xA8]]
set p3ps [expr {([want a8] >> 6) & 3}]
set ::K(sub$p3ps) 55
set ::K(fc) 03
set ::C(part) {0xFCE1 0xFD7E 0xFCF8 0}
set ::dosslot 0x83
proc page0_selects {slot sub} { return 1 }
proc subslot_reg {ps} { return 0x95 }
set p3_bad [p3_selected]
proc subslot_reg {ps} { return 0x55 }
set p3_ok [p3_selected]
set s_other 0; set s_t0 0; set s_code 0
rename debug _real_debug
proc debug {args} {
    if {[lindex $args 0] eq "read" && [lindex $args 1] eq "MSX Memory Mapper I/O"} { return $::fake_fc }
    if {[lindex $args 0] eq "read" && [lindex $args 1] eq "memory"} {
        if {[lindex $args 2] == 0xFCF7} { return 0x05 }
        if {[lindex $args 2] == 0xFCF8} { return 0x06 }
    }
    _real_debug {*}$args
}
set ::fake_fc 0x07; set s_other [in_service_segment]
set ::fake_fc 0x05; set s_t0 [in_service_segment]
set ::fake_fc 0x06; set s_code [in_service_segment]
rename debug {}; rename _real_debug debug
note "d1=$d1 d2=$d2 p3=$p3_bad,$p3_ok svc=$s_other,$s_t0,$s_code"
write_report
stop
""")
        self.assertIn("d1=2 d2=0 p3=0,1 svc=0,1,1", report)


if __name__ == "__main__":
    unittest.main()
