"""The gate: what makes an image pass (docs/internals/restorer-and-check.md, Check). check.py
passes an image only when its report holds all four points as passed, and it
tells a check that fails from a run that broke. The tests give check.py the
reports and the ends of openMSX, on a game whose snapshot they write, and
start no openMSX. The check's Tcl runs in tests/test_check.py. Pure tier."""
import contextlib
import hashlib
import io
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest import mock

import support
import build
import check
import gamefile
import msx
import pipeline
import snapcas
from snapshot import Snapshot

MACHINE = support.VG8020
PASSES = "point 1: pass\npoint 2: pass\npoint 3: pass\npoint 4: pass\n"


class Report(unittest.TestCase):
    """check.py's reading of a report's text."""

    def test_a_report_gives_the_exit_status(self):
        self.assertEqual(check.verdict("point 1: pass\npoint 2: pass\npoint 3: pass\npoint 4: pass\n"), 0)
        self.assertEqual(check.verdict("point 1: fail\n  RAM 1-x-2 differs at 8000\n"), 3)
        self.assertEqual(check.verdict("point 1: pass\npoint 2: pass\npoint 3: fail\npoint 4: pass\n"), 3)
        # openMSX left the report after point 1.
        self.assertEqual(check.verdict("point 1: pass\n"), 2)
        # An error of check.tcl ended it at point 3.
        self.assertEqual(check.verdict("point 1: pass\npoint 3: fail\n  check: no such variable\n"), 3)

    def test_only_a_report_with_all_four_points_passes(self):
        for report in ("", "point 1: pass\n", "point 1: pass\npoint 2: pass\n",
                       "point 1: pass\npoint 2: pass\npoint 3: pass\n",
                       "point 2: pass\npoint 3: pass\npoint 4: pass\n",
                       "point 1: pass\npoint 2: pass\npoint 3: pass\npoint 4: fail\n",
                       # A passed point in a failed point's lines is no point.
                       "point 1: fail\n  point 1: pass\npoint 2: pass\npoint 3: pass\npoint 4: pass\n",
                       "point 1: pass point 2: pass point 3: pass point 4: pass\n"):
            with self.subTest(report=report):
                self.assertNotEqual(check.verdict(report), 0)
        for point in (1, 2, 3, 4):
            failed = PASSES.replace(f"point {point}: pass", f"point {point}: fail\n  why")
            self.assertEqual(check.verdict(failed), 3, failed)
        # A point that passes can hold notes, as point 3 does for a reset.
        self.assertEqual(check.verdict(PASSES.replace("point 3: pass\n", "point 3: pass\n  the machine resets\n")), 0)

    def test_a_report_gives_its_points_with_what_failed_them(self):
        report = ("point 1: pass\npoint 2: fail\n  the game writes FCE1h\n  the game writes FCE2h\n"
                  "point 3: pass\npoint 4: pass\n")
        self.assertEqual(check.points(report), [(1, True, []), (2, False, ["  the game writes FCE1h",
                                                                           "  the game writes FCE2h"]),
                                                (3, True, []), (4, True, [])])
        # A line before the first point belongs to no point.
        self.assertEqual(check.points("a note\npoint 1: fail\n"), [(None, False, ["a note"]), (1, False, [])])
        self.assertEqual(check.points(""), [])

    def test_the_stop_address_needs_the_symbols_of_this_snapcas_com(self):
        com = bytes(16) + bytes([0xCD, 0x00, 0x02]) + bytes(8)
        folder = support.temp(self)
        symbols = os.path.join(folder, "snapcas.sym")
        with open(symbols, "w") as f:
            f.write("print: EQU 0x00000200\nstart: EQU 0x00000100\nstop_message: EQU 0x00000110\n")
        self.assertEqual(check.stop_address(com, symbols), "272 205 0 2")
        # Another assembly's symbols, and no symbols.
        self.assertEqual(check.stop_address(bytes(32), symbols), "")
        self.assertEqual(check.stop_address(com, os.path.join(folder, "none.sym")), "")

    def test_the_stop_address_of_this_build_is_found(self):
        with open(support.COM, "rb") as f:
            com = f.read()
        restorer = support.symbols("snapcas")
        address, *code = check.stop_address(com, check.SYMBOLS).split()
        self.assertEqual(int(address), restorer["stop_message"])
        self.assertEqual([int(b) for b in code], [0xCD, restorer["print"] & 0xFF, restorer["print"] >> 8])

    def test_the_captures_reset_after_the_snapshot_is_read_from_its_log(self):
        folder = support.snapshot(support.temp(self))

        def reset(log):
            with open(os.path.join(folder, "log.txt"), "w") as f:
                f.write(log)
            return check.capture_reset(Snapshot(folder))
        self.assertEqual(reset("0.00 typed RUN\n45.92 snapshot at an interrupt's entry\n"), "")
        self.assertEqual(reset("3.10 the game reset the machine\n45.92 snapshot at an interrupt's entry\n"), "")
        self.assertEqual(reset("45.92 snapshot at an interrupt's entry\n54.62 the game reset the machine\n"
                               "60.00 the game reset the machine\n"), "8.7")
        # A reset after the check's 60 seconds does not count.
        self.assertEqual(reset("10.00 snapshot at TAPION's entry\n70.00 the game reset the machine\n"), "")

    def test_the_builds_facts_are_read_under_their_names(self):
        folder = support.temp(self)
        with open(os.path.join(folder, "build.txt"), "w") as f:
            f.write("# What the check takes from the build.\nservice 1\ntail 61414 25 3 21\nfree 64713 64904\n"
                    "patched 3-x-2 16 17\npatched 3-x-3 0 1\npart 64737 64769 64760 0\ncpos 16384 16390\nended 456 464\n")
        self.assertEqual(check.read_facts(folder), {
            "service": "1", "tail": "61414 25 3 21", "free": "64713 64904", "patched": "3-x-2 16 17 3-x-3 0 1",
            "part": "64737 64769 64760 0", "partcode": "", "moved": "", "cpos": "16384 16390", "ended": "456 464",
            "rescall": "", "resvector": "", "rescode": "", "resstack": "", "sub0": ""})
        # A part whose code block a game file puts apart.
        with open(os.path.join(folder, "build.txt"), "w") as f:
            f.write("service 1\ntail 61414 25 3 21\npart 55777 55802 55800 0\npartcode 55880 56015\n"
                    "moved 55777 55802 55880 56037\n")
        facts = check.read_facts(folder)
        self.assertEqual((facts["partcode"], facts["moved"]), ("55880 56015", "55777 55802 55880 56037"))
        # A build.txt without the tape service, or of an older build.
        with open(os.path.join(folder, "build.txt"), "w") as f:
            f.write("service 0\ntail 61414 25 3 21\n")
        self.assertEqual(check.read_facts(folder)["ended"], "")


class Gate(unittest.TestCase):
    """check.py on a built image, with openMSX's run replaced by its end: the
    report that it leaves, its exit status, or its error."""

    def setUp(self):
        # A custom game and its work and publication folders, all in this test's tree.
        root = support.temp(self)
        project = mock.patch.multiple(gamefile, ROOT=root, CUSTOM=os.path.join(root, "custom"),
                                      IMAGES=os.path.join(root, "images"))
        project.start()
        self.addCleanup(project.stop)
        self.folder = support.snapshot_game(os.path.join(gamefile.CUSTOM, "GAME"), MACHINE)
        build.write_image(self.folder, MACHINE, self.folder)
        self.out = gamefile.out_folder(MACHINE, self.folder)
        self.report = os.path.join(self.out, "check", "report.txt")
        self.dos = support.temp(self)
        open(os.path.join(self.dos, "NEXTOR.SYS"), "w").close()
        # A home of the test's own, for the check's savestates.
        self.home = support.temp(self)
        os.makedirs(os.path.join(self.home, "savestates"))
        for patch in (mock.patch.dict(os.environ, OPENMSX_HOME=self.home, SNAPCAS_KEYS=""),
                      mock.patch.object(msx, "make_disk")):
            patch.start()
            self.addCleanup(patch.stop)

    def left(self, report, stderr="", savestates=()):
        """A run of openMSX that leaves a report, or none, and savestates,
        and ends with status 0."""
        def run(args, script, timeout):
            if report is not None:
                with open(self.report, "w") as f:
                    f.write(report)
            for name in savestates:
                open(os.path.join(self.home, "savestates", f"snapcas-check-{os.getpid()}-{name}.oms"), "w").close()
            return stderr
        return mock.patch.object(msx, "run", side_effect=run)

    def check(self):
        return check.check(self.folder, MACHINE, self.dos)

    def main(self):
        """check.py as a program: its exit status, and what it prints."""
        out, err = io.StringIO(), io.StringIO()
        argv = ["check.py", self.folder, MACHINE, "--dos", self.dos]
        with mock.patch.object(sys, "argv", argv), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            status = check.main()
        return status, out.getvalue(), err.getvalue()

    def test_a_report_whose_four_points_pass_passes(self):
        with self.left(PASSES):
            self.assertEqual(self.check(), (0, PASSES))
            self.assertEqual(self.main(), (0, PASSES, ""))

    def publish(self):
        """Publish the unchecked image, then build it again for a check."""
        self.card = support.temp(self)
        published = gamefile.publish(MACHINE, self.folder)
        build.write_image(self.folder, MACHINE, self.folder)
        return Path(published)

    def sync(self, machine=MACHINE, game=None, status=0):
        out, err = io.StringIO(), io.StringIO()
        argv = ["snapcas.py", "sync", machine, self.card]
        if game is not None:
            argv.append(game)
        with mock.patch.object(sys, "argv", argv), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.assertEqual(snapcas.main(), status, err.getvalue())
        return out.getvalue(), err.getvalue()

    def test_sync_selects_a_built_folder_without_a_catalogue_entry(self):
        self.publish()
        image = Path(gamefile.IMAGES, MACHINE, "PACK", "LEVEL", "PART2.SNP")
        image.parent.mkdir(parents=True)
        image.write_bytes(b"second part")
        out, err = self.sync(game="pack/Level")
        self.assertEqual(err, "")
        self.assertIn("copied 2, unchanged 0", out)
        target = Path(self.card, "SNAPCAS", "P", "PACK", "PART2.SNP")
        self.assertEqual(target.read_bytes(), image.read_bytes())
        self.assertTrue(Path(self.card, "BIN", "SNAPCAS.COM").is_file())
        self.assertFalse(Path(self.card, "SNAPCAS", "CUSTOM").exists())
        self.assertIn("unchanged 2", self.sync(game="PACK/LEVEL")[0])

    def test_sync_missing_game_copies_nothing(self):
        self.publish()
        self.assertIn("no built image", self.sync(game="custom/GAM", status=1)[1])
        self.assertEqual(os.listdir(self.card), [])

    def test_sync_warns_for_the_exact_failed_image_even_after_other_variant_trials(self):
        published = self.publish()
        original = published.read_bytes()
        self.assertEqual(self.sync()[1], "")
        with self.left("point 1: fail\n"):
            self.assertEqual(self.check()[0], 3)
            # A different variant overwrites both the work image and check/report.txt.
            (Path(self.out) / "GAME.SNP").write_bytes(b"variant")
            self.assertEqual(self.check()[0], 3)
        target = Path(self.card) / "SNAPCAS" / "CUSTOM" / "GAME.SNP"
        target.write_bytes(b"old")
        out, err = self.sync()
        self.assertIn("warning", err)
        self.assertIn("GAME.SNP", err)
        self.assertIn("--check", err)
        self.assertIn("copied 1, unchanged 1", out)
        self.assertEqual(target.read_bytes(), original)
        self.assertEqual(self.sync(game="custom/game")[1], err)
        # Rechecking the original clears only its own warning.
        build.write_image(self.folder, MACHINE, self.folder)
        with self.left(PASSES):
            self.assertEqual(self.check()[0], 0)
        self.assertEqual(self.sync()[1], "")
        published.write_bytes(b"variant")
        self.assertIn("warning", self.sync()[1])

    def test_a_failed_replacement_does_not_flag_an_older_image_or_another_machine(self):
        published = self.publish()
        other = Path(gamefile.published_path(support.PHC28S, self.folder, "GAME"))
        other.parent.mkdir(parents=True)
        other.write_bytes(b"replacement")
        (Path(self.out) / "GAME.SNP").write_bytes(b"replacement")
        with self.left("point 1: fail\n"):
            self.assertEqual(self.check()[0], 3)
        self.assertEqual(self.sync()[1], "")
        self.assertEqual(self.sync(support.PHC28S)[1], "")
        published.write_bytes(b"replacement")
        self.assertIn("warning", self.sync()[1])

    def test_a_broken_check_neither_sets_nor_clears_a_warning(self):
        self.publish()
        with self.left(None), self.assertRaises(msx.Failure):
            self.check()
        # A report can exist but still have no verdict from the emulator.
        with self.left(""):
            self.check()
        self.assertEqual(self.sync()[1], "")
        with mock.patch.dict(os.environ, SNAPCAS_KEYS="1"), self.left("point 1: pass\npoint 4: fail\n"):
            self.assertEqual(self.check()[0], 3)
        with self.left("point 1: pass\n"), self.assertRaises(msx.Failure):
            self.check()
        self.assertIn("SNAPCAS_KEYS=1", self.sync()[1])
        with self.left(PASSES):
            self.check()
            self.assertIn("SNAPCAS_KEYS=1", self.sync()[1])
            with mock.patch.dict(os.environ, SNAPCAS_KEYS="1"):
                self.check()
        self.assertEqual(self.sync()[1], "")

    def test_the_disk_and_warning_use_the_same_bytes_when_the_work_image_changes(self):
        published = self.publish()
        original = published.read_bytes()
        work = Path(self.out) / "GAME.SNP"

        def import_files(disk, files, size):
            work.write_bytes(b"next build")
            image = next(Path(p) for p in files if os.path.basename(p) == "GAME.SNP")
            self.assertEqual(image.read_bytes(), original)

        with mock.patch.object(msx, "make_disk", side_effect=import_files), self.left("point 1: fail\n"):
            self.assertEqual(self.check()[0], 3)
        self.assertIn("warning", self.sync()[1])
        published.write_bytes(work.read_bytes())
        self.assertEqual(self.sync()[1], "")

        # A pass must give the batch runner that same imported image's digest.
        work.write_bytes(original)
        with mock.patch.object(msx, "make_disk", side_effect=import_files), self.left(PASSES):
            self.assertEqual(check.check_image(self.folder, MACHINE, self.dos),
                             (0, PASSES, hashlib.sha256(original).hexdigest()))

    def test_a_warning_file_error_does_not_change_the_check_result(self):
        self.publish()
        (Path(self.out) / "failed-checks").write_bytes(b"occupied")
        with self.left("point 1: fail\n"):
            status, out, err = self.main()
        self.assertEqual((status, out), (3, "point 1: fail\n"))
        self.assertIn("warning", err)
        self.assertEqual((Path(self.out) / "failed-checks").read_bytes(), b"occupied")

    def test_a_new_build_during_a_check_cannot_replace_the_previous_published_image(self):
        published = self.publish()
        published.write_bytes(b"previous image")
        work = Path(self.out) / "GAME.SNP"

        def new_build(step):
            if step.name == "check":
                work.write_bytes(b"later build")

        with self.left(PASSES), self.assertRaisesRegex(gamefile.GameFileError, "changed during the check"):
            pipeline.run(self.folder, MACHINE, self.dos, skip_capture=True, show=new_build)
        self.assertEqual(published.read_bytes(), b"previous image")
        self.assertEqual(work.read_bytes(), b"later build")

    def test_publication_checks_and_moves_the_same_file(self):
        published = self.publish()
        published.write_bytes(b"previous image")
        work = Path(self.out) / "GAME.SNP"
        checked = work.read_bytes()
        image_digest = gamefile.image_digest

        def next_build(path):
            digest = image_digest(path)
            work.write_bytes(b"later build")
            return digest

        with mock.patch.object(gamefile, "image_digest", side_effect=next_build):
            gamefile.publish(MACHINE, self.folder, hashlib.sha256(checked).hexdigest())
        self.assertEqual(published.read_bytes(), checked)
        self.assertEqual(work.read_bytes(), b"later build")

    def test_a_failed_publish_keeps_both_the_work_and_previous_images(self):
        published = self.publish()
        published.write_bytes(b"previous image")
        work = Path(self.out) / "GAME.SNP"
        original = work.read_bytes()
        replace = os.replace

        def fail_publish(source, target):
            if Path(target) == published:
                raise OSError("cannot publish")
            replace(source, target)

        with mock.patch.object(os, "replace", side_effect=fail_publish), self.assertRaises(OSError):
            gamefile.publish(MACHINE, self.folder, hashlib.sha256(original).hexdigest())
        self.assertEqual(published.read_bytes(), b"previous image")
        self.assertEqual(work.read_bytes(), original)

    def test_a_point_that_fails_gives_exit_status_3(self):
        for point in (1, 2, 3, 4):
            report = PASSES.replace(f"point {point}: pass\n", f"point {point}: fail\n  what failed it\n")
            with self.subTest(point=point), self.left(report):
                self.assertEqual(self.check(), (3, report))
                self.assertEqual(self.main(), (3, report, ""))
        # The restorer refused the image: point 1 fails, and no point follows.
        refused = "point 1: fail\n  the restorer stopped: GAME.SNP: made for another machine\n"
        with self.left(refused):
            self.assertEqual(self.main(), (3, refused, ""))

    def test_a_report_with_only_point_1_does_not_pass(self):
        # openMSX ended after the restore, before the 60 seconds of points 2
        # to 4: the run broke, and the image is not checked.
        for report in ("point 1: pass\n", "point 1: pass\npoint 2: pass\n", "point 1: pass\npoint 2: pass\npoint 3: pass\n"):
            with self.subTest(report=report), self.left(report, "script error: boom\n"):
                with self.assertRaises(msx.Failure) as failed:
                    self.check()
                e = failed.exception
                self.assertEqual((e.status, e.broke, e.output), (2, True, report))
                self.assertEqual(e.error, "check.py: openMSX stopped before the report's end; see "
                                 f"{os.path.dirname(self.report)}; openMSX's last output: script error: boom")
                status, out, err = self.main()
                self.assertEqual((status, out), (2, report))
                self.assertIn("openMSX stopped before the report's end", err)

    def test_a_run_without_a_report_broke(self):
        with self.left(None, "Fatal\n"), self.assertRaises(msx.Failure) as failed:
            self.check()
        e = failed.exception
        self.assertEqual((e.status, e.broke, e.output), (2, True, ""))
        self.assertIn("check.py: openMSX stopped before the report; see ", e.error)
        self.assertTrue(e.error.endswith("; openMSX's last output: Fatal"))
        # An earlier check's report does not stand in for this run's.
        with self.left(PASSES):
            self.check()
        with self.left(None), self.assertRaises(msx.Failure):
            self.check()

    def test_an_openmsx_that_ends_with_another_status_than_0_is_a_failure(self):
        # Whatever the report holds: an error of the script can come after
        # the last point.
        def ended(status, stderr=""):
            def run(command, **options):
                with open(self.report, "w") as f:
                    f.write(PASSES)
                return subprocess.CompletedProcess(command, status, stderr=stderr)
            return mock.patch.object(msx.subprocess, "run", side_effect=run)
        for patch, error in (
                (ended(1, "script error: boom\n"), "check.py: openMSX failed: openMSX ended with exit status 1; "
                                                   "openMSX's last output: script error: boom"),
                (ended(3), "check.py: openMSX failed: openMSX ended with exit status 3"),
                (ended(-9), "check.py: openMSX failed: openMSX was stopped by signal 9"),
                (ended(0, "Fatal error: Couldn't find ROM file\n"),
                 "check.py: openMSX failed: Fatal error: Couldn't find ROM file"),
                (mock.patch.object(msx.subprocess, "run", side_effect=subprocess.TimeoutExpired("openmsx", 600)),
                 "check.py: openMSX failed: Command 'openmsx' timed out after 600 seconds")):
            with self.subTest(error=error), patch:
                with self.assertRaises(msx.Failure) as failed:
                    self.check()
                self.assertEqual((failed.exception.status, failed.exception.broke, failed.exception.error),
                                 (2, True, error))
                status, out, err = self.main()
                self.assertEqual((status, out, err), (2, "", error + "\n"))

    def test_an_error_in_the_input_files_stops_with_status_1_before_openmsx(self):
        def no_image():
            os.remove(os.path.join(self.out, "GAME.SNP"))

        def no_dos():
            os.remove(os.path.join(self.dos, "NEXTOR.SYS"))

        def no_snapshot():
            os.remove(os.path.join(self.out, "snap", "state.txt"))

        def no_tail():
            with open(os.path.join(self.out, "build.txt"), "w") as f:
                f.write("service 0\n")
        for change, error in ((no_image, "GAME.SNP: no image; run build.py first"),
                              (no_dos, "no DOS system files"), (no_snapshot, "state.txt"),
                              (no_tail, "build.txt: no tail line; run build.py again")):
            self.setUp()
            change()
            with self.subTest(error=error), mock.patch.object(msx, "run") as run:
                with self.assertRaises(msx.Failure) as failed:
                    self.check()
                self.assertEqual((failed.exception.status, failed.exception.broke), (1, False))
                self.assertRegex(failed.exception.error, "^check.py: .*" + error)
                run.assert_not_called()
        with mock.patch.object(msx, "run") as run:
            with self.assertRaises(msx.Failure) as failed:
                check.check(self.folder, "no-such-machine", self.dos)
            self.assertEqual(failed.exception.status, 1)
            run.assert_not_called()

    def test_a_disk_that_openmsx_does_not_write_is_a_failure(self):
        for broke in (True, False):
            with self.subTest(broke=broke), self.left(PASSES), \
                    mock.patch.object(msx, "make_disk", side_effect=msx.DiskError("disk.dsk: no room", broke)):
                with self.assertRaises(msx.Failure) as failed:
                    self.check()
                self.assertEqual((failed.exception.status, failed.exception.broke, failed.exception.error),
                                 (2, broke, "check.py: disk.dsk: no room"))

    def test_the_savestates_go_to_the_check_folder_and_none_stays_in_openmsxs_home(self):
        with self.left(PASSES, savestates=("10s", "60s")):
            self.check()
        self.assertEqual(os.listdir(os.path.join(self.home, "savestates")), [])
        self.assertEqual(sorted(os.listdir(os.path.dirname(self.report))),
                         ["10s.oms", "60s.oms", "AUTOEXEC.BAT", "report.txt"])
        # A run that broke leaves none either, and another check's stay.
        other = os.path.join(self.home, "savestates", f"snapcas-check-{os.getpid()}0-10s.oms")
        open(other, "w").close()
        with self.left(None, savestates=("10s",)), self.assertRaises(msx.Failure):
            self.check()
        self.assertEqual(os.listdir(os.path.join(self.home, "savestates")), [os.path.basename(other)])

    def test_the_script_holds_the_images_name_and_the_snapshots_state(self):
        with self.left(PASSES) as run:
            self.check()
        (args, script), timeout = run.call_args.args, run.call_args.kwargs["timeout"]
        machine = msx.read_machine(msx.machine_path(MACHINE))
        self.assertEqual(args, [*machine.args, f"-{machine.disk}", os.path.join(self.out, "check", "disk.dsk")])
        self.assertEqual(timeout, check.TIMEOUT)
        for line in ("set ::C(name) {GAME}\n", f"set ::C(state) snapcas-check-{os.getpid()}\n", "set ::C(pages) 3\n",
                     "set ::C(service) {0}\n", "set ::C(capreset) {}\n", f"set ::C(tail) {{{0xF000 - 26} 25 3 21}}\n"):
            self.assertIn(line, script)
        self.assertIn(" sp F000 ", script)
        self.assertTrue(script.rstrip().endswith("{start_check}}"))
        with open(os.path.join(self.out, "check", "AUTOEXEC.BAT"), newline="") as f:
            self.assertEqual(f.read(), "SNAPCAS GAME\r\n")


if __name__ == "__main__":
    unittest.main()
