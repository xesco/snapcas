"""The games run of tools/games.py (docs/internals/restorer-and-check.md, The games run): its two
lists of failures, the three groups that it prints, its exit status and its
cache. The tests give the game files and each game's result, so no game runs
and no openMSX starts. Pure tier."""
import contextlib
import hashlib
import io
import os
from pathlib import Path
import sys
import unittest
from unittest import mock

import support
import gamefile
import games
import msx
import pipeline
import snapcas

MACHINE = support.VG8020


class Lists(unittest.TestCase):
    """The lists of failures, as the run reads them before it starts."""

    def failures(self, text):
        path = os.path.join(support.temp(self), "failures.txt")
        with open(path, "w") as f:
            f.write("# A list.\n\n" + text)
        return games.read_failures(path, MACHINE, ["CALDERO", "FREDDY"])

    def test_a_list_gives_the_machines_folders(self):
        self.assertEqual(self.failures("vg8020-carnivore2 CALDERO The load stops\n"
                                       "nms8250-carnivore2 FREDDY The load stops\n"), {"CALDERO"})
        self.assertEqual(self.failures(""), set())

    def test_a_line_that_cannot_be_read_stops_the_run_before_it_starts(self):
        for line, error in (("vg8020-carnivore2 CALDERO", "failures.txt:3: a line holds a machine"),
                            ("vg8020 CALDERO The load stops", "failures.txt:3: no machine is named vg8020"),
                            ("vg8020-carnivore2 CALDERA The load stops",
                             "failures.txt:3: no game file is in games/CALDERA/"),
                            # Also a line of another machine.
                            ("nms8250-carnivore2 CALDERA The load stops", "no game file is in games/CALDERA/")):
            with self.subTest(line=line), self.assertRaisesRegex(games.ListError, error):
                self.failures(line + "\n")

    def test_the_shipped_lists_read_on_each_machine(self):
        names = gamefile.game_names()
        for machine in msx.user_machines():
            for path in (games.OPENMSX_FAILURES, games.SNAPCAS_FAILURES):
                games.read_failures(path, machine, names)

    def test_the_hash_of_a_result_holds_the_dos_files_and_openmsxs_version(self):
        folder = support.temp(self)
        with open(os.path.join(folder, "NEXTOR.SYS"), "wb") as f:
            f.write(b"2.11")
        first = games.tools_hash(folder, "openMSX 22.0")
        self.assertEqual(games.tools_hash(folder, "openMSX 22.0"), first)
        self.assertNotEqual(games.tools_hash(folder, "openMSX 22.1"), first)
        with open(os.path.join(folder, "NEXTOR.SYS"), "wb") as f:
            f.write(b"2.12")
        self.assertNotEqual(games.tools_hash(folder, "openMSX 22.0"), first)


def passed():
    return pipeline.Result(None, 0, pipeline.PASS, False, None, "/images/GAME.SNP")


def failed(message, transient=False):
    return pipeline.Result("check", 2 if transient else 3, message, transient, None, None)


REBOOT = "point 3: fail:  the machine rebooted"


class Run(unittest.TestCase):
    """games.py's run over four game files that the test writes, one of them
    a compilation's program, with the result that the test gives each."""

    NAMES = ["ALPHA", "BETA", "GAMMA", "PACK/DELTA"]

    def setUp(self):
        top = support.temp(self)
        self.games = os.path.join(top, "games")
        self.downloads = os.path.join(top, "downloads")
        self.reports = os.path.join(top, "out")
        self.dos = os.path.join(top, "dos")
        self.lists = {name: os.path.join(top, name + "-failures.txt") for name in ("openmsx", "snapcas")}
        for folder in (self.downloads, self.dos):
            os.makedirs(folder)
        open(os.path.join(self.dos, "NEXTOR.SYS"), "w").close()
        for name in self.NAMES:
            tape = name.split("/")[-1] + ".CAS"
            support.game_folder(os.path.join(self.games, name), f"cas {tape}\n")
            with open(os.path.join(self.downloads, tape), "wb") as f:
                f.write(support.BASIC_TAPE)
        self.listed()
        # Give each pass a real published file so cache hits check its bytes.
        self.results = {name: passed() for name in self.NAMES}
        self.ran, self.tools = [], "tools"

        # The capture variant whose trial passes, for each game that has one.
        self.variants = {}

        def run_game(machine, name, dos, variants=False, skip_capture=False):
            self.assertEqual((machine, dos), (MACHINE, self.dos))
            if variants:
                self.tried.append(name)
                if name not in self.variants:
                    return pipeline.Result("check", 3, pipeline.NO_VARIANT, False, None, None)
                result = passed()._replace(variant=self.variants[name])
            else:
                self.ran.append(name)
                if skip_capture:
                    self.reused.append(name)
                result = self.results[name]
            if not skip_capture and result.step != "capture":
                snap = Path(games.snapshot_hash_path(machine, name)).parent
                snap.mkdir(parents=True, exist_ok=True)
                (snap / "state.txt").write_text("captured")
            if result.passed:
                image = self.image(name)
                image.parent.mkdir(parents=True, exist_ok=True)
                data = (name + (result.variant or "")).encode()
                image.write_bytes(data)
                result = result._replace(image=str(image), digest=hashlib.sha256(data).hexdigest())
            return result
        self.tried, self.reused = [], []
        for patch in (mock.patch.object(games, "GAMES", self.games), mock.patch.object(games, "REPORTS", self.reports),
                      mock.patch.object(games, "OPENMSX_FAILURES", self.lists["openmsx"]),
                      mock.patch.object(games, "SNAPCAS_FAILURES", self.lists["snapcas"]),
                      mock.patch.multiple(gamefile, ROOT=top, DOWNLOADS=self.downloads,
                                          IMAGES=os.path.join(top, "images")),
                      mock.patch.dict(os.environ, SNAPCAS_KEYS=""),
                      mock.patch.object(gamefile, "game_names", return_value=list(self.NAMES)),
                      mock.patch.object(msx, "check_firmware"), mock.patch.object(msx, "version", return_value="22.0"),
                      mock.patch.object(games, "tools_hash", side_effect=lambda dos, version: self.tools),
                      mock.patch.object(games, "run_game", side_effect=run_game)):
            patch.start()
            self.addCleanup(patch.stop)

    def listed(self, openmsx=(), snapcas=()):
        """Writes the two lists: the folders that each holds for the machine."""
        for name, folders in (("openmsx", openmsx), ("snapcas", snapcas)):
            with open(self.lists[name], "w") as f:
                f.write("# A list.\n" + "".join(f"{MACHINE} {folder} What fails\n" for folder in folders))

    def run_games(self, *args):
        """Runs games.py: its exit status, what it printed, and the games
        that ran, in order."""
        self.ran.clear()
        out, err = io.StringIO(), io.StringIO()
        argv = ["games.py", MACHINE, "--dos", self.dos, "--workers", "1", *args]
        with mock.patch.object(sys, "argv", argv), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            status = games.main()
        return status, out.getvalue(), err.getvalue(), sorted(self.ran)

    def report(self):
        with open(os.path.join(self.reports, MACHINE + ".txt")) as f:
            return f.read()

    def image(self, name):
        game = gamefile.read_game(os.path.join(self.games, name), MACHINE)
        return Path(gamefile.published_path(MACHINE, game.folder, game.name))

    def machine_file(self, name):
        path = gamefile.machine_file(os.path.join(self.games, name), MACHINE)
        if not os.path.exists(path):
            return None
        with open(path, encoding="utf-8") as f:
            return f.read()

    def test_the_run_writes_the_capture_line_of_a_variant_that_passes(self):
        self.results.update({"ALPHA": failed(REBOOT), "BETA": failed("point 1: fail:  the restorer stopped")})
        self.variants["ALPHA"] = "vg8020"
        status, out, _, ran = self.run_games()
        # BETA has no variant that passes, so it stays a new failure.
        self.assertEqual((status, ran, sorted(self.tried)), (3, self.NAMES, ["ALPHA", "BETA"]))
        text = self.machine_file("ALPHA")
        self.assertEqual(text.splitlines()[0][:len("# Lines for " + MACHINE)], "# Lines for " + MACHINE)
        self.assertEqual(text.splitlines()[-1], "capture vg8020")
        self.assertIn("itself the game fails: point 3: fail: the machine rebooted.",
                      " ".join(text.replace("#", " ").split()))
        self.assertTrue(all(len(line) <= 84 for line in text.splitlines()))
        self.assertEqual(gamefile.read_game(os.path.join(self.games, "ALPHA"), MACHINE).capture, "vg8020")
        self.assertIsNone(self.machine_file("BETA"))
        self.assertIn("1 game files pass with a capture line that the run wrote: ALPHA", out)
        self.assertIn(f"ALPHA\t{pipeline.PASS}\n", self.report())
        self.assertIn("  BETA: point 1: fail:  the restorer stopped", out)
        # The next run keeps ALPHA's pass, though its folder has a new file.
        self.tried.clear()
        self.assertEqual(self.run_games()[3], [])
        self.assertEqual(self.tried, ["BETA"])

    def test_the_run_adds_the_line_to_a_machines_game_file_that_exists(self):
        support.game_folder(os.path.join(self.games, "ALPHA"), "cas ALPHA.CAS\n",
                            {MACHINE: "# Lines for this machine.\n\n# Why.\nservice no\n"})
        self.results["ALPHA"] = failed(REBOOT)
        self.variants["ALPHA"] = "vg8020"
        self.assertEqual(self.run_games()[0], 0)
        lines = self.machine_file("ALPHA").splitlines()
        self.assertEqual(lines[:5], ["# Lines for this machine.", "", "# Why.", "service no", ""])
        self.assertEqual((lines[5][:2], lines[-1]), ("# ", "capture vg8020"))

    def test_the_run_tries_only_a_failure_without_a_capture_line_that_openmsx_can_load(self):
        support.game_folder(os.path.join(self.games, "BETA"), "cas BETA.CAS\n",
                            {MACHINE: "# Lines.\n\n# Why.\ncapture vg8020\n"})
        self.results.update({"ALPHA": failed(REBOOT), "BETA": failed(REBOOT), "GAMMA": failed(REBOOT, transient=True)})
        self.listed(openmsx=["ALPHA"])
        self.run_games()
        # ALPHA fails in openMSX itself, BETA names a variant, and GAMMA's run broke.
        self.assertEqual(self.tried, [])

    def test_no_fix_tries_no_game_file_on_a_variant(self):
        self.results["ALPHA"] = failed(REBOOT)
        self.variants["ALPHA"] = "vg8020"
        self.assertEqual(self.run_games("--no-fix")[0], 3)
        self.assertEqual((self.tried, self.machine_file("ALPHA")), ([], None))

    def test_the_failures_are_printed_in_three_groups_and_only_a_new_one_fails_the_run(self):
        self.results.update({"BETA": failed("capture: the load ran for more than 3600 seconds"),
                             "GAMMA": failed(REBOOT), "PACK/DELTA": failed("point 1: fail")})
        self.listed(openmsx=["BETA"], snapcas=["GAMMA"])
        status, out, err, ran = self.run_games()
        self.assertEqual((status, err, ran), (3, "", self.NAMES))
        lines = out.splitlines()
        self.assertEqual(lines[0], f"{MACHINE}: 0 unchanged, 4 to run, 0 without their tapes in downloads/")
        # The run tries the two failures that openMSX can load on the capture
        # variants, and no variant passes.
        self.assertEqual(lines[5], f"{MACHINE}: 2 game files that fail to try on the capture variants")
        self.assertEqual(sorted(lines[6:8]), ["1/2  GAMMA  no capture variant passes",
                                              "2/2  PACK/DELTA  no capture variant passes"])
        self.assertEqual(lines[8:], [
            f"1 of 4 game files pass; the results are in {os.path.join(self.reports, MACHINE + '.txt')}",
            "These game files fail in openMSX itself, as tests/openmsx-failures.txt lists:",
            "  BETA: capture: the load ran for more than 3600 seconds",
            "These game files fail because of snapcas, as tests/snapcas-failures.txt lists:",
            "  GAMMA: " + REBOOT,
            "These game files fail, and neither list holds them:",
            "  PACK/DELTA: point 1: fail"])
        self.assertEqual(self.report(), "ALPHA\tpoint 1: pass\nBETA\tcapture: the load ran for more than 3600 seconds\n"
                         f"GAMMA\t{REBOOT}\nPACK/DELTA\tpoint 1: fail\n")

    def test_the_run_passes_when_every_failure_is_in_a_list(self):
        self.results.update({"BETA": failed("point 1: fail"), "GAMMA": failed(REBOOT)})
        self.listed(openmsx=["BETA"], snapcas=["GAMMA"])
        status, out, _, _ = self.run_games()
        self.assertEqual(status, 0)
        self.assertIn("2 of 4 game files pass", out)
        self.assertNotIn("neither list", out)
        # With no failure, no group is printed.
        self.results.update({"BETA": passed(), "GAMMA": passed()})
        self.listed()
        status, out, _, _ = self.run_games("--full")
        self.assertEqual((status, out.splitlines()[5:]), (0, [
            f"4 of 4 game files pass; the results are in {os.path.join(self.reports, MACHINE + '.txt')}"]))

    def test_a_listed_game_file_that_passes_now_is_named_for_its_line_to_go(self):
        self.listed(openmsx=["BETA"], snapcas=["GAMMA", "PACK/DELTA"])
        self.results["PACK/DELTA"] = failed(REBOOT)
        status, out, _, _ = self.run_games()
        self.assertEqual(status, 0)
        self.assertRegex(out, r"In \S*openmsx-failures.txt, but passing now: BETA\n")
        self.assertRegex(out, r"In \S*snapcas-failures.txt, but passing now: GAMMA\n")

    def test_a_list_that_cannot_be_read_stops_the_run_before_any_game(self):
        with open(self.lists["snapcas"], "a") as f:
            f.write(f"{MACHINE} OMEGA What fails\n")
        status, out, err, ran = self.run_games()
        self.assertEqual((status, out, ran), (1, "", []))
        self.assertRegex(err, r"^games.py: \S*snapcas-failures.txt:2: no game file is in games/OMEGA/\n$")
        self.listed(openmsx=["BETA", "GAMMA"], snapcas=["GAMMA"])
        status, out, err, ran = self.run_games()
        self.assertEqual((status, out, err, ran),
                         (1, "", f"games.py: GAMMA is in both lists of failures for {MACHINE}\n", []))

    def test_what_stops_every_game_stops_the_run_before_it_starts(self):
        with mock.patch.object(msx, "check_firmware", side_effect=msx.MachineError("needs SDMAPPER.ROM")):
            self.assertEqual(self.run_games()[::2], (1, "games.py: needs SDMAPPER.ROM\n"))
        os.remove(os.path.join(self.dos, "NEXTOR.SYS"))
        status, _, err, ran = self.run_games()
        self.assertEqual((status, ran), (1, []))
        self.assertIn("no DOS system files", err)
        with mock.patch.object(sys, "argv", ["games.py", "no-such-machine"]), \
                contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(games.main(), 1)
        self.assertIn("no-such-machine.txt: no such machine file", err.getvalue())

    def test_a_game_file_whose_inputs_are_unchanged_is_not_run_again(self):
        self.results["BETA"] = failed(REBOOT)
        self.assertEqual(self.run_games()[3], self.NAMES)
        first = self.report()
        status, out, _, ran = self.run_games()
        self.assertEqual((status, ran), (3, []))
        self.assertEqual(out.splitlines()[0], f"{MACHINE}: 4 unchanged, 0 to run, 0 without their tapes in downloads/")
        # The kept results are the report's, and the failure still fails the run.
        self.assertEqual(self.report(), first)
        self.assertIn("  BETA: " + REBOOT, out)

    def test_a_changed_input_runs_its_game_file_again(self):
        self.run_games()
        with open(os.path.join(self.games, "BETA", "game.txt"), "a") as f:
            f.write("snapshot at 100\n")
        self.assertEqual(self.run_games()[3], ["BETA"])
        with open(os.path.join(self.downloads, "GAMMA.CAS"), "ab") as f:
            f.write(b"\0")
        self.assertEqual(self.run_games()[3], ["GAMMA"])
        # A machine's game file is an input of its machine only.
        with open(os.path.join(self.games, "ALPHA", MACHINE + ".txt"), "w") as f:
            f.write("capture vg8020\n")
        self.assertEqual(self.run_games()[3], ["ALPHA"])
        self.assertEqual(self.run_games()[3], [])
        # The code, the DOS files and openMSX's version are inputs of every
        # game file, and --full runs them all whatever their inputs.
        self.tools = "other tools"
        self.assertEqual(self.run_games()[3], self.NAMES)
        self.assertEqual(self.run_games()[3], [])
        self.assertEqual(self.run_games("--full")[3], self.NAMES)

    def test_a_result_of_a_run_that_broke_is_not_kept(self):
        broke = "check.py: openMSX stopped before the report's end; see out"
        self.results["BETA"] = failed(broke, transient=True)
        status, out, _, ran = self.run_games()
        self.assertEqual((status, ran), (3, self.NAMES))
        self.assertRegex(out, rf"\d/4  BETA  {broke}  \(not kept\)\n")
        self.assertNotIn("(not kept)", out.replace("BETA  " + broke + "  (not kept)", ""))
        # The report holds it, and the cache does not, so it runs again.
        self.assertIn("BETA\t" + broke + "\n", self.report())
        with open(os.path.join(self.reports, MACHINE + ".txt.cache")) as f:
            self.assertEqual([line.split("\t")[0] for line in f], ["ALPHA", "GAMMA", "PACK/DELTA"])
        self.results["BETA"] = passed()
        status, out, _, ran = self.run_games()
        self.assertEqual((status, ran), (0, ["BETA"]))
        self.assertEqual(self.run_games()[3], [])

    def test_a_pass_whose_image_is_gone_runs_again(self):
        self.results["BETA"] = failed(REBOOT)
        self.run_games()
        self.image("ALPHA").unlink()
        # A failure has no image in images/ to look for.
        self.assertEqual(self.run_games()[3], ["ALPHA"])

    def test_a_changed_or_truncated_image_reuses_only_the_snapshot(self):
        support.game_folder(os.path.join(self.games, "PACK/DELTA"), "cas DELTA.CAS\nname DELTA1\n")
        self.run_games()
        original = self.image("ALPHA").read_bytes()
        self.assertEqual(self.image("PACK/DELTA").name, "DELTA1.SNP")
        self.image("ALPHA").write_bytes(b"other")
        self.image("PACK/DELTA").write_bytes(b"short")
        status, out, _, ran = self.run_games()
        self.assertEqual((status, ran), (0, ["ALPHA", "PACK/DELTA"]))
        self.assertIn("2 reusing snapshot", out)
        self.assertEqual(self.image("ALPHA").read_bytes(), original)
        self.assertEqual(self.image("PACK/DELTA").read_bytes(), b"PACK/DELTA")
        # Replacing the file with identical bytes keeps its checked result.
        self.image("ALPHA").write_bytes(original)
        self.assertEqual(self.run_games()[3], [])

    def test_a_cache_from_before_image_digests_cannot_prove_a_pass(self):
        self.run_games()
        cache = Path(self.reports) / (MACHINE + ".txt.cache")
        cache.write_text("".join(f"{n}\t{games.inputs_hash(MACHINE, n, self.tools)}\t{pipeline.PASS}\n"
                                 for n in self.NAMES))
        self.assertEqual(self.run_games()[3], self.NAMES)
        self.assertEqual(sorted(self.reused), self.NAMES)
        self.assertEqual(self.run_games()[3], [])

    def test_an_image_replaced_during_publication_cannot_enter_the_cache(self):
        run = games.run_game

        def replaced(machine, name, dos, variants, skip_capture):
            result = run(machine, name, dos, variants, skip_capture)
            if name == "ALPHA":
                self.image(name).write_bytes(b"unchecked")
            return result

        with mock.patch.object(games, "run_game", side_effect=replaced):
            status, out, _, _ = self.run_games()
        self.assertEqual(status, 3)
        self.assertIn("differs from the checked image", out)
        self.assertEqual(self.run_games()[3], ["ALPHA"])

    def test_resume_uses_the_digests_appended_for_normal_and_variant_passes(self):
        self.results["ALPHA"] = failed(REBOOT)
        self.variants["ALPHA"] = "vg8020"
        # Stop just before the sorted report replaces the incremental cache.
        with mock.patch.object(games, "write_report", return_value=130):
            self.assertEqual(self.run_games()[0], 130)
        cache = games.read_cache(Path(self.reports) / (MACHINE + ".txt.cache"))
        for name in self.NAMES:
            self.assertEqual(cache[name].digest, hashlib.sha256(self.image(name).read_bytes()).hexdigest())
        self.image("GAMMA").write_bytes(b"changed")
        self.assertEqual(self.run_games()[3], ["GAMMA"])
        self.assertEqual(self.run_games()[3], [])

    def test_batch_and_snap_reject_the_same_wrong_but_playable_second_side(self):
        wanted = hashlib.sha1(b"the intended second side").hexdigest()
        got = hashlib.sha1(support.BASIC_TAPE).hexdigest()
        support.game_folder(os.path.join(self.games, "ALPHA"),
                            f"cas ALPHA.CAS\nside2 BETA.CAS\nsha1 {got} {wanted}\n")
        argv = ["snapcas.py", "snap", "ALPHA", MACHINE, "--check", "--dos", self.dos]
        with mock.patch.object(sys, "argv", argv), contextlib.redirect_stdout(io.StringIO()), \
                contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(snapcas.main(), 1)
        def run_game(machine, name, dos, variants, skip_capture):
            return pipeline.run(os.path.join(self.games, name), machine, dos, skip_capture=skip_capture)

        # Use the real pipeline for this game, up to the input error.
        with mock.patch.object(gamefile, "game_names", return_value=["ALPHA"]), \
                mock.patch.object(games, "run_game", side_effect=run_game), \
                mock.patch.object(msx, "run") as emulator:
            self.assertEqual(self.run_games("--full", "--no-fix")[0], 3)
            emulator.assert_not_called()
        for error in (err.getvalue(), self.report()):
            self.assertIn("BETA.CAS", error)
            self.assertIn(got, error)
            self.assertIn(wanted, error)
        self.assertFalse(self.image("ALPHA").exists())

    def test_a_failed_capture_never_labels_old_state_with_the_new_input_hash(self):
        self.run_games()
        mark = Path(games.snapshot_hash_path(MACHINE, "ALPHA"))
        self.assertTrue(mark.is_file())
        (Path(self.downloads) / "ALPHA.CAS").write_bytes(b"wrong format")
        self.results["ALPHA"] = pipeline.Result("capture", 1, "bad tape", False, None, None)
        self.assertEqual(self.run_games("--no-fix")[0], 3)
        self.assertTrue((mark.parent / "state.txt").is_file())
        self.assertFalse(mark.exists())
        with mock.patch.dict(os.environ, SNAPCAS_KEYS="1"):
            self.assertEqual(self.run_games("--no-fix")[0], 3)
        self.assertNotIn("ALPHA", self.reused)
        self.assertFalse(mark.exists())

    def test_an_interrupted_full_capture_invalidates_its_marker_before_it_starts(self):
        self.run_games()
        mark = Path(games.snapshot_hash_path(MACHINE, "BETA"))
        self.assertTrue(mark.exists())
        real_run = games.run_game

        def interrupted(machine, name, dos, variants=False, skip_capture=False):
            if name == "BETA":
                self.assertFalse(mark.exists())
                return pipeline.broken("stopped")
            return real_run(machine, name, dos, variants, skip_capture)

        with mock.patch.object(games, "run_game", side_effect=interrupted):
            self.assertEqual(self.run_games("--full")[0], 3)
        self.assertFalse(mark.exists())
        self.assertEqual(self.run_games()[3], ["BETA"])
        self.assertNotIn("BETA", self.reused)

    def test_a_completed_capture_is_reusable_after_a_build_failure(self):
        self.results["BETA"] = pipeline.Result("build", 1, "no room", False, None, None)
        self.assertEqual(self.run_games("--no-fix")[0], 3)
        self.tools = "fixed builder"
        self.results["BETA"] = passed()
        self.assertEqual(self.run_games("--no-fix")[0], 0)
        self.assertIn("BETA", self.reused)

    def test_a_marker_that_cannot_be_removed_stops_only_its_game(self):
        mark = Path(games.snapshot_hash_path(MACHINE, "BETA"))
        mark.mkdir(parents=True)
        status, out, _, ran = self.run_games()
        self.assertEqual((status, ran), (3, ["ALPHA", "GAMMA", "PACK/DELTA"]))
        self.assertIn("cannot invalidate the snapshot", out)
        self.assertTrue(mark.is_dir())
        mark.rmdir()
        self.assertEqual(self.run_games()[3], ["BETA"])

    def test_a_game_file_without_its_tape_is_not_run_and_fails(self):
        os.remove(os.path.join(self.downloads, "DELTA.CAS"))
        status, out, _, ran = self.run_games()
        self.assertEqual((status, ran), (3, ["ALPHA", "BETA", "GAMMA"]))
        self.assertEqual(out.splitlines()[0], f"{MACHINE}: 0 unchanged, 3 to run, 1 without their tapes in downloads/")
        self.assertIn("  PACK/DELTA: no DELTA.CAS in downloads/\n", out)
        self.assertIn("PACK/DELTA\tno DELTA.CAS in downloads/\n", self.report())

    def test_a_game_file_that_cannot_be_read_is_not_run_and_fails(self):
        with open(os.path.join(self.games, "GAMMA", "game.txt"), "a") as f:
            f.write("speed 1\n")
        status, out, _, ran = self.run_games()
        self.assertEqual((status, ran), (3, ["ALPHA", "BETA", "PACK/DELTA"]))
        self.assertRegex(out, r"  GAMMA: \S*game.txt:2: unknown key speed\n")

    def test_a_program_that_prints_no_result_is_a_run_that_broke(self):
        # run_game gives what pipeline.py printed to pipeline.read_result.
        result = pipeline.read_result(1, "", "Traceback (most recent call last):\nValueError: bad\n")
        self.results["ALPHA"] = result
        status, out, _, _ = self.run_games()
        self.assertEqual(status, 3)
        self.assertIn("ALPHA  ValueError: bad  (not kept)\n", out)

    def test_snapshot_is_reused_when_only_build_or_check_tools_change(self):
        # First run records a valid snapshot for ALPHA.
        self.run_games()
        self.reused.clear()
        self.tools = "tools-v2"
        with mock.patch.object(games, "snapshot_valid", side_effect=lambda m, name, h: name == "ALPHA"):
            status, out, _, ran = self.run_games()
        self.assertEqual((status, ran, self.reused), (0, self.NAMES, ["ALPHA"]))
        self.assertIn("4 to run (1 reusing snapshot)", out)
        # --full disables snapshot reuse.
        self.reused.clear()
        with mock.patch.object(games, "snapshot_valid", return_value=True):
            self.run_games("--full")
        self.assertEqual(self.reused, [])

    def test_inputs_hash_ignores_subdirectories(self):
        os.makedirs(os.path.join(self.games, "ALPHA", "notes"), exist_ok=True)
        self.assertTrue(games.inputs_hash(MACHINE, "ALPHA", self.tools))

    def test_capture_input_error_is_not_retried_and_retry_clears_snapshot_hash(self):
        # Capture status 1 is an input error, so retry_variants must skip it.
        self.results["ALPHA"] = pipeline.Result("capture", 1, "bad tape", False, None, None)
        self.results["BETA"] = failed(REBOOT)
        self.variants = ["v1"]
        mark = games.snapshot_hash_path(MACHINE, "BETA")
        os.makedirs(os.path.dirname(mark), exist_ok=True)
        with open(mark, "w") as f:
            f.write("old-hash\n")
        seen = {}
        real_run_game = games.run_game

        def fake_run_game(machine, name, dos, variants=False, skip_capture=False):
            if variants:
                seen[name] = os.path.exists(mark)
            return real_run_game(machine, name, dos, variants, skip_capture)

        with mock.patch.object(games, "run_game", side_effect=fake_run_game):
            self.run_games()
        self.assertEqual(seen, {"BETA": False})


if __name__ == "__main__":
    unittest.main()
