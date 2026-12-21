"""Exercise the multi-side service's Z80 entries in the PHC-28S mapper."""
import os
import unittest

import support
import build
import gamefile
import msx
from snapshot import Snapshot


# Keyboard matrix masks for rows 6, 7 and 8. Hold a command through twelve
# passes of the release loop so a repeating selector cannot skip a side.
KEYS = {"next": (1, 0, 128), "prev": (1, 0, 16), "graph": (4, 0, 0), "shift_graph": (5, 0, 0),
        "code": (16, 0, 0), "both": (1, 0, 144), "right": (0, 0, 128), "return": (0, 128, 0),
        "abort": (2, 16, 0), "none": (0, 0, 0)}


class MultiSide(unittest.TestCase):
    def test_controls_and_boundaries(self):
        self.controls("multi")

    def test_one_and_two_sides(self):
        self.controls("service")

    def test_compact_controls(self):
        self.controls("t0")

    def controls(self, variant):
        multi, compact = variant == "multi", variant == "t0"
        sy = dict(support.symbols("service"))
        if compact:
            sy.update({k[4:]: v for k, v in sy.items() if k.startswith("t0m.")})
            sy["release"] = sy["tapion.release"]
        com = support.symbols("snapcas")
        svc = support.service()
        work = support.work("multiside-" + variant)
        out = os.path.join(work, "results.txt")
        snap = Snapshot(support.snapshot(support.temp(self), service=True))
        game = gamefile.Game(work)
        game.tape, game.side2 = "A.CAS", "B.CAS"
        if multi:
            game.side3, game.side4 = "C.CAS", "D.CAS"
        if compact:
            game.service = "t0"
            game.capture = "variant"
        image = build.Image(snap, svc, game)
        cases = []
        expected = []

        def case(n, key, target, manual=False, pos=8, after=8, byte=None, stopped=None, count=4, partial=False):
            # Two blocks on each side. The last eight bytes are normally padding.
            sides = [support.cas_file(bytes([0x21 + i]) * 8, bytes([0x31 + i]) * 8) for i in range(count)]
            if partial:
                # The last seven bytes look like a header. A speculative eighth
                # byte must not change sides before the first byte is returned.
                sides[n - 1] += support.CAS_HEADER[:7]
            t0, stream = image.service_segments(sides if count > 1 else sides + [b""])
            if compact:
                # Segment 8 contains both the small test tape at offset zero
                # and the BIOS service at 19DDh. Borrow it in the game's page.
                start = 0
                data = bytearray(t0[:sy["T0_END"]])
                data[:80] = stream[:80]
            else:
                start = sy["D_TABLE"] + (count * 10 + 7) // 8 * 8
                data = bytearray(stream[:start + 40 * count])
                row = sy["D_TABLE"] + 10 * (n - 1)
                for field, offset in (("D_S1REAL", 3), ("D_S1END", 6)):
                    data[sy[field]:sy[field] + 3] = data[row + offset:row + offset + 3]
                data[sy["D_MODE"]] = int(manual)
            at = sy["D_POS"]
            data[at:at + 3] = (start + 40 * (n - 1) + pos).to_bytes(3, "little")
            data[sy["D_SIDE"]] = n - 1
            data[sy["D_SEGS"]] = 8
            data[sy["D_FRAMES"]] = 1
            entry = sy["tapion" if byte is None else "tapin"] if compact else (0xFCE1 if byte is None else 0xFCE4)
            stop = int(manual if stopped is None else stopped)
            cases.append("{" + " ".join(map(str, (data.hex(), stop, entry, *KEYS[key], start))) + "}")
            expected.append((n, key, manual, pos, target, after, byte))

        count = 4 if multi else 2
        for manual in ([False] if compact else [False, True]):
            for n in range(1, count + 1):
                for key, target in (("next", n % count + 1), ("prev", (n - 2) % count + 1), ("graph", n)):
                    case(n, key, target, manual, count=count)
            case(count, "abort", count, manual, count=count)
            if multi:
                case(3, "next", 1, manual, count=3)
                case(1, "prev", 3, manual, count=3)
            else:
                case(1, "graph", 1, manual, count=1)
        for key in ("code", "shift_graph", "right", "both"):
            case(count, key, count, after=24, count=count)
        if not multi:
            for key in ("next", "prev"):
                case(1, key, 1, after=24, count=1)
            if compact:
                case(1, "none", 2, pos=32, count=2)
                case(2, "none", 2, pos=31, after=0, byte=0x32, count=2)
            else:
                case(1, "return", 2, True, pos=40, after=9, byte=0x22, count=2)
                case(1, "none", 2, pos=32, count=2)
                case(2, "none", 2, pos=32, after=0, byte=255, count=2)
                case(1, "none", 1, pos=31, after=0, byte=0x31, count=1)
        else:
            for n in range(1, 5):
                target = 2 if n == 4 else n + 1
                case(n, "none", target, pos=32)
                case(n, "none", target, pos=32, after=0, byte=255)
                case(n, "none", n, pos=32, after=33, byte=support.CAS_HEADER[0], partial=True)
                case(n, "return", n, True, after=9, byte=0x20 + n)
                case(n, "next", n % 4 + 1, True, after=9, byte=0x21 + n % 4)
                if n < 4:
                    case(n, "return", n + 1, True, pos=32, stopped=False)
                    case(n, "return", n + 1, True, pos=32, after=0, byte=255, stopped=False)
                    case(n, "return", n + 1, True, pos=40, after=9, byte=0x21 + n)
            case(4, "next", 1, True, pos=32, stopped=False)
            case(4, "prev", 3, True, pos=32, stopped=False)

        install = "debug write ioports 0xFC $::dos0"
        if compact:
            page = image.mode.borrowed
            install = f"""
    debug write memory {sy["D_PAGE_SLOT"]} [expr {{[debug read ioports 0xA8] & {3 << (2 * page)}}}]
    debug write memory {sy["D_PAGE_SEG"]} [debug read {{MSX Memory Mapper I/O}} {page}]
"""
        # As in test_service's tape edge checks, install the page 3 entries
        # while DOS is mapped and execute CALL FCE1h or CALL FCE4h from C000h.
        script = f"""
set ::stage -1
set ::cases {{ {' '.join(cases)} }}
set ::log [open {msx.tcl_word(out)} w]
proc release_keys {{}} {{
    keymatrixup 6 23
    keymatrixup 7 144
    keymatrixup 8 144
}}
proc next_case {{}} {{
    release_keys
    incr ::stage
    if {{$::stage >= [llength $::cases]}} {{close $::log; stop}}
    lassign [lindex $::cases $::stage] hex stopped entry r6 r7 r8 ::start
    debug write ioports 0xFC 8
    debug write_block memory 0 [binary format H* $hex]
    {install}
    debug write memory {sy["E_STOP"]} $stopped
    debug write ioports 0xAA [expr {{[debug read ioports 0xAA] & ~0x10}}]
    debug write_block memory 0xC000 [binary format H* CDE1FC00]
    debug write memory 0xC001 [expr {{ $entry & 255 }}]
    debug write memory 0xC002 [expr {{ $entry >> 8 }}]
    foreach r {{6 7 8}} b [list $r6 $r7 $r8] {{if {{$b}} {{keymatrixdown $r $b}}}}
    set ::changes 0
    set ::release 0
    set ::colour 0
    reg SP 0xC800
    reg PC 0xC000
}}
debug set_bp {com["check_roms"]} $::snapcas {{safe {{
    if {{$::stage != -1}} return
    set ::dos0 [debug read memory {com["dos_seg0"]}]
    debug write_block memory {sy["E_ENTRY"]} [binary format H* {svc.parts["page3"].hex()}]
    debug write memory {sy["E_SLOT"]} [debug read memory {com["dos_slot"]}]
    debug write memory {sy["E_T0"]} $::dos0
    debug write memory {sy["E_CODE"]} 8
    debug write memory {sy["E_FC"]} $::dos0
    next_case
}}}}
set here {{$::stage >= 0 && [debug read {{MSX Memory Mapper I/O}} 0] == 8}}
debug set_bp {sy["select_side"]} $here {{safe {{incr ::changes}}}}
debug set_bp {sy["mark"]} $here {{safe {{set ::colour [reg E]}}}}
debug set_bp {sy["release"]} $here {{safe {{if {{[incr ::release] == 12}} release_keys}}}}
debug set_bp 0xC003 {{$::stage >= 0}} {{safe {{
    debug write ioports 0xFC 8
    set n [expr {{1+[debug read memory {sy["D_SIDE"]}]}}]
    set off [expr {{[word_at {sy["D_POS"]}]-$::start-40*($n-1)}}]
    debug write ioports 0xFC $::dos0
    puts $::log "$n $off [expr {{[reg F]&1}}] [reg A] [reg B] $::changes $::colour $::release"
    next_case
}}}}
"""
        support.restorer_run(support.PHC28S, support.NEXTOR, work, {"E.SNP": support.synthetic_image((0, 0), [])},
                             ["SNAPCAS E"], script)
        with open(out) as f:
            results = f.readlines()
        self.assertEqual(len(results), len(expected))
        for args, result in zip(expected, results):
            n, key, manual, pos, target, after, byte = args
            with self.subTest(side=n, key=key, manual=manual, position=pos, byte=byte):
                side, offset, carry, a, b, changes, colour, polls = map(int, result.split())
                self.assertEqual((side, offset, carry), (target, after, int(key == "abort")))
                if byte is not None:
                    self.assertEqual((a, b), (byte, 0))
                selected = key == "graph" or (key in ("next", "prev") and target != n)
                self.assertEqual(changes, int(selected or target != n or after == 0))
                if changes:
                    self.assertEqual(colour, (3, 9, 7, 13)[target - 1])
                if selected:
                    self.assertGreaterEqual(polls, 12)
