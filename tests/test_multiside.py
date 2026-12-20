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
KEYS = {"next": (1, 0, 128), "prev": (1, 0, 16), "graph": (4, 0, 0), "rewind": (5, 0, 0),
        "code": (16, 0, 0), "both": (1, 0, 144), "right": (0, 0, 128), "return": (0, 128, 0),
        "abort": (2, 16, 0), "none": (0, 0, 0)}


class MultiSide(unittest.TestCase):
    def test_controls_and_boundaries(self):
        sy = support.symbols("multi")
        com = support.symbols("snapcas")
        svc = build.read_service(build.MULTI_SERVICE)
        work = support.work("multiside")
        out = os.path.join(work, "results.txt")
        snap = Snapshot(support.snapshot(support.temp(self), service=True))
        game = gamefile.Game(work)
        game.tape, game.side2, game.side3, game.side4 = ("A.CAS", "B.CAS", "C.CAS", "D.CAS")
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
            start = sy["D_TABLE"] + (count * 10 + 7) // 8 * 8
            data = bytearray(image.service_segments(sides)[1][:start + 40 * count])
            row = sy["D_TABLE"] + 10 * (n - 1)
            for field, offset in (("D_S1REAL", 3), ("D_S1END", 6)):
                data[sy[field]:sy[field] + 3] = data[row + offset:row + offset + 3]
            data[:3] = (start + 40 * (n - 1) + pos).to_bytes(3, "little")
            data[sy["D_SIDE"]] = n - 1
            data[sy["D_SEGS"]] = 8
            data[sy["D_MODE"]] = int(manual)
            data[sy["D_FRAMES"]] = 1
            entry = 0xE1 if byte is None else 0xE4
            stop = int(manual if stopped is None else stopped)
            cases.append("{" + " ".join(map(str, (data.hex(), stop, entry, *KEYS[key], start))) + "}")
            expected.append((n, key, manual, pos, target, after, byte))

        for manual in (False, True):
            for n in range(1, 5):
                for key, target in (("next", n % 4 + 1), ("prev", (n - 2) % 4 + 1),
                                    ("graph", 1), ("code", 2), ("rewind", n)):
                    case(n, key, target, manual)
            case(3, "abort", 3, manual)
            case(3, "next", 1, manual, count=3)
            case(1, "prev", 3, manual, count=3)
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
        case(3, "right", 3, after=24)
        case(4, "both", 4, after=24)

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
    debug write ioports 0xFC $::dos0
    debug write memory {sy["E_STOP"]} $stopped
    debug write ioports 0xAA [expr {{[debug read ioports 0xAA] & ~0x10}}]
    debug write_block memory 0xC000 [binary format H* CDE1FC00]
    debug write memory 0xC001 $entry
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
    set off [expr {{[word_at 0]-$::start-40*($n-1)}}]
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
                selected = key in ("next", "prev", "graph", "rewind", "code")
                self.assertEqual(changes, int(selected or target != n))
                if changes:
                    self.assertEqual(colour, (3, 9, 7, 13)[target - 1])
                if selected:
                    self.assertGreaterEqual(polls, 12)
