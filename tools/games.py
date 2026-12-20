#!/usr/bin/env python3
"""Make and check every shipped game file's image on a machine (docs/internals/restorer-and-check.md,
The games run).

Usage: games.py <machine> [--dos <dir>] [--full] [--no-fix] [--workers <n>]

Each game file's tapes come from downloads/, where snapcas.py snap puts them.
The run downloads nothing, so as not to load File-Hunter with a download of the
whole collection: a game file whose tape is missing gets that as its result.
The other games are captured, built and checked, several at once, and the
image of each that passes goes to images/<machine>/, as with snapcas.py snap.
The check boots the DOS files of the machine's folder below dos/, as snapcas.py
snap --check does, or those of --dos. The results go to
out/games/<machine>.txt, one line per game file: its folder, a tab and the
first line of its check's report, the failed point with its first line, or the
failed step's error. Unless --full, unchanged inputs keep their last result.
A pass also requires the published image to match the checked bytes.
If the run broke, for example when openMSX stopped early, the next run tries
that game again.

The run then tries each game file that fails, and that names no capture
variant, on the capture variants that the machine file lists, as snapcas.py
snap does. When a variant passes, the run writes the capture line into the
machine's game file, with a comment that says why, and the game file passes.
So a new machine gets its capture lines from one run. --no-fix leaves this
out.

The failures are printed in three groups: those that tests/openmsx-failures.txt
lists, which fail in openMSX itself, those that tests/snapcas-failures.txt
lists, which are known failures of snapcas, and the new ones, in neither list.

Exit status: 0 when every game file that fails is in one of the two lists, 1
for an error in the command line, a list or the machine's files, 3 when
another game file fails, 130 when Ctrl-C stops the run.
"""
import collections
import concurrent.futures
import hashlib
import os
import signal
import subprocess
import sys
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import gamefile  # noqa: E402
import msx  # noqa: E402
import paths  # noqa: E402
import pipeline  # noqa: E402

ROOT = paths.ROOT
GAMES = paths.GAMES
REPORTS = os.path.join(paths.OUT, "games")
# The game files that fail on a machine in openMSX itself, and those that fail
# because of snapcas (docs/BUILD.md, step 9).
OPENMSX_FAILURES = os.path.join(ROOT, "tests", "openmsx-failures.txt")
SNAPCAS_FAILURES = os.path.join(ROOT, "tests", "snapcas-failures.txt")


class ListError(Exception):
    """A list of failures that cannot be read."""


def read_failures(path, machine, names):
    """The folders of the game files that a list gives for the machine. Each
    line holds a machine, a game file's folder and what fails."""
    found = set()
    with open(path) as f:
        for number, line in enumerate(f, 1):
            if not line.strip() or line.startswith("#"):
                continue
            words = line.split()
            where = f"{os.path.relpath(path, ROOT)}:{number}"
            if len(words) < 3:
                raise ListError(f"{where}: a line holds a machine, a game file's folder and what fails")
            if not os.path.isfile(msx.machine_path(words[0])):
                raise ListError(f"{where}: no machine is named {words[0]}")
            if words[1] not in names:
                raise ListError(f"{where}: no game file is in games/{words[1]}/")
            if words[0] == machine:
                found.add(words[1])
    return found


def file_hash(h, path):
    h.update(path.encode() + b"\0")
    with open(path, "rb") as f:
        h.update(f.read())


# The files under tools/ that can change a capture's snapshot. Changes to
# bin/, tools/build.py, tools/check.py, tools/tcl/check.tcl, dos/, or
# SNAPCAS_KEYS leave existing snapshots valid, so games.py can skip capture.
CAPTURE_TOOLS = (
    "capture.py", "cas.py", "gamefile.py", "machine.py", "msx.py", "openmsx-settings.xml",
    "paths.py", "snapshot.py", "tape.py", "tsx.py", "patches",
    os.path.join("tcl", "capture.tcl"), os.path.join("tcl", "memory.tcl"),
    os.path.join("tcl", "prelude.tcl"),
)


def capture_tools_hash(version):
    """The hash of what every snapshot depends on: openMSX's version and the
    capture-affecting files in tools/."""
    h = hashlib.sha1(version.encode())
    for rel in CAPTURE_TOOLS:
        path = os.path.join(ROOT, "tools", rel)
        if os.path.isdir(path):
            for folder, dirs, files in sorted(os.walk(path)):
                dirs.sort()
                for name in sorted(files):
                    if not name.endswith(".pyc"):
                        file_hash(h, os.path.join(folder, name))
        elif os.path.isfile(path):
            file_hash(h, path)
    return h.hexdigest()


def snapshot_hash_path(machine, name):
    """Path of the capture-inputs hash stored beside a snapshot."""
    return os.path.join(gamefile.out_folder(machine, os.path.join(GAMES, name)), "snap", ".hash")


def snapshot_valid(machine, name, cap_hash):
    """Whether the work folder already holds a snapshot built from cap_hash."""
    mark = snapshot_hash_path(machine, name)
    if not os.path.isfile(os.path.join(os.path.dirname(mark), "state.txt")):
        return False
    try:
        with open(mark) as f:
            return f.read().strip() == cap_hash
    except (OSError, UnicodeError):
        return False


def mark_snapshot(machine, name, cap_hash):
    """Records cap_hash beside a completed snapshot so later runs can reuse it."""
    mark = snapshot_hash_path(machine, name)
    if os.path.isfile(os.path.join(os.path.dirname(mark), "state.txt")):
        try:
            with open(mark, "w") as f:
                f.write(cap_hash + "\n")
        except OSError:
            pass


def tools_hash(dos, version):
    """The hash of what every result depends on: the code in bin/ and tools/,
    the DOS files that the check boots, in the folder dos, and openMSX's
    version."""
    h = hashlib.sha1(version.encode())
    # The check's keys change the results (check.py, SNAPCAS_KEYS).
    h.update(os.environ.get("SNAPCAS_KEYS", "").encode())
    for top in (os.path.join(ROOT, "bin"), os.path.join(ROOT, "tools"), dos):
        for folder, dirs, files in sorted(os.walk(top)):
            dirs.sort()
            for name in sorted(files):
                if not name.endswith(".pyc"):
                    file_hash(h, os.path.join(folder, name))
    return h.hexdigest()


def inputs_hash(machine, name, tools):
    """The hash of a game file's inputs on a machine: the game's folder, its
    tape files, the machine files that it runs on, and tools, the hash of the
    code, the DOS files and openMSX's version."""
    h = hashlib.sha1(tools.encode())
    folder = os.path.join(GAMES, name)
    for f in sorted(os.listdir(folder)):
        p = os.path.join(folder, f)
        if os.path.isfile(p):
            file_hash(h, p)
    try:
        game = gamefile.read_game(folder, machine)
    except gamefile.GameFileError:
        return h.hexdigest()
    for cas in (game.tape, game.side2):
        if cas and os.path.isfile(os.path.join(gamefile.DOWNLOADS, cas)):
            file_hash(h, os.path.join(gamefile.DOWNLOADS, cas))
    for m in msx.machine_chain(machine):
        if os.path.isfile(msx.machine_path(m)):
            file_hash(h, msx.machine_path(m))
    if game.capture:
        file_hash(h, msx.variant_path(game.capture))
    return h.hexdigest()


# Only a passing check has an image digest. The user-facing report stays
# separate from these cache records.
Cached = collections.namedtuple("Cached", "inputs digest message")


def read_cache(path):
    """Keep the last complete record for each game. Old three-column rows
    cannot identify the image that passed."""
    cache = {}
    if not os.path.exists(path):
        return cache
    with open(path) as f:
        for line in f:
            fields = line.rstrip("\n").split("\t", 3)
            if line.endswith("\n") and len(fields) == 4:
                name, inputs, digest, message = fields
                cache[name] = Cached(inputs, digest or None, message)
    return cache


def cache_line(name, entry):
    return f"{name}\t{entry.inputs}\t{entry.digest or ''}\t{entry.message}\n"


def keep_result(path, kept, name, inputs, result):
    """Save completed work immediately so Ctrl-C leaves a resumable cache."""
    kept[name] = Cached(inputs, result.digest, result.message)
    with open(path + ".cache", "a") as f:
        f.write(cache_line(name, kept[name]))


def image_matches(path, digest):
    """Whether the published image still contains the bytes that passed."""
    if not digest or not path or not os.path.isfile(path):
        return False
    try:
        return gamefile.image_digest(path) == digest
    except OSError:
        return False


# The games' processes that run now, for Ctrl-C to stop them, and whether it
# has.
RUNNING = set()
STOPPED = threading.Event()
LOCK = threading.Lock()


def run_game(machine, name, dos, variants=False, skip_capture=False):
    """Captures, builds and checks one game file on the machine, and returns
    the pipeline.Result. With variants, the steps run on the machine's capture
    variants only, and the result names the first that passes
    (pipeline.variant_trials). With skip_capture, reuses the existing snapshot
    and runs build and check only. The steps run in pipeline.py as a program,
    which moves the image of a game that passes to images/, as snapcas.py snap
    does, so that snapcas.py sync copies it to a card. The program gets a
    process group of its own, so that stop_games stops it with its openMSX."""
    command = ([sys.executable, "-I", os.path.join(HERE, "pipeline.py"), os.path.join(GAMES, name), machine,
                "--dos", dos] + (["--variants"] if variants else [])
               + (["--skip-capture"] if skip_capture else []))
    with LOCK:
        if STOPPED.is_set():
            return pipeline.broken("games.py: stopped")
        process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                   start_new_session=True)
        RUNNING.add(process)
    try:
        out, err = process.communicate()
    finally:
        with LOCK:
            RUNNING.discard(process)
    return pipeline.read_result(process.returncode, out, err)


def run_job(machine, name, dos, variants=False, skip_capture=False):
    """Protect the snapshot marker and confirm publication for both normal
    runs and variant trials."""
    if not skip_capture:
        # A capture can fail before it replaces state.txt, or stop partway
        # through replacing a snapshot. Invalidate the old marker first.
        try:
            os.unlink(snapshot_hash_path(machine, name))
        except FileNotFoundError:
            pass
        except OSError as e:
            return pipeline.broken(f"games.py: cannot invalidate the snapshot: {e}")
    result = run_game(machine, name, dos, variants=variants, skip_capture=skip_capture)
    if result.passed and not image_matches(result.image, result.digest):
        return pipeline.broken(f"games.py: the published image of {name} is missing or differs from the checked image")
    return result


def stop_games():
    """Stops the games' processes that run, each with its openMSX, as Ctrl-C
    stops a tool run by hand, and starts no other."""
    with LOCK:
        STOPPED.set()
        for process in RUNNING:
            try:
                if hasattr(os, "killpg"):
                    os.killpg(process.pid, signal.SIGINT)
                else:
                    process.terminate()
            except OSError:
                pass


def capture_comments(machine, variant, failure):
    """The two comments of a capture line that the run writes: the heading of
    a new machine's game file, and why the line is there, from the failure of
    the game file's own lines."""
    failure = " ".join(failure.split()).split(". ")[0].rstrip(".")
    return (f"Lines for {machine}, the {msx.description(msx.machine_path(machine))}.",
            f"The capture runs on {variant}, the {msx.description(msx.variant_path(variant))}. On {machine} "
            f"itself the game fails: {failure}. `make games` wrote this line.")


def group(title, names, results):
    """Prints a group of failures, each with its result."""
    if names:
        print(title + "\n" + "\n".join(f"  {name}: {results[name]}" for name in names))


def load_games(machine, names):
    """Reads each game file and flags games missing their tapes in downloads/."""
    games, errors = {}, {}
    for name in names:
        try:
            games[name] = game = gamefile.read_game(os.path.join(GAMES, name), machine)
        except gamefile.GameFileError as e:
            errors[name] = str(e)
            continue
        missing = [t for t in (game.tape, game.side2) if t and not os.path.isfile(os.path.join(gamefile.DOWNLOADS, t))]
        if missing:
            errors[name] = "no " + " or ".join(missing) + " in downloads/"
    return games, errors


def run_batch(pool, machine, dos, todo, reuse, hashes, cap_hashes, path, results, kept):
    """Runs every game in todo in parallel, appending non-transient results to the cache."""
    no_retry = set()
    jobs = {pool.submit(run_job, machine, name, dos, skip_capture=name in reuse): name for name in todo}
    for done, job in enumerate(concurrent.futures.as_completed(jobs), 1):
        name = jobs[job]
        result = job.result()
        results[name] = result.message
        print(f"{done}/{len(todo)}  {name}  {results[name]}" + ("  (not kept)" if result.transient else ""),
              flush=True)
        if not result.transient:
            if result.step == "capture" and result.status == 1:
                no_retry.add(name)
            if name not in reuse and result.step != "capture":
                mark_snapshot(machine, name, cap_hashes[name])
            keep_result(path, kept, name, hashes[name], result)
    return no_retry


def retry_variants(pool, machine, dos, again, tools, cap_tools, path, results, kept):
    """Tries failing games on capture variants, writing capture lines for any that pass."""
    fixed = []
    if not again:
        return fixed
    print(f"{machine}: {len(again)} game files that fail to try on the capture variants", flush=True)
    jobs = {pool.submit(run_job, machine, name, dos, variants=True): name for name in again}
    for done, job in enumerate(concurrent.futures.as_completed(jobs), 1):
        name = jobs[job]
        result = job.result()
        if result.variant:
            gamefile.add_capture_line(os.path.join(GAMES, name), machine, result.variant,
                                      *capture_comments(machine, result.variant, results[name]))
            mark_snapshot(machine, name, inputs_hash(machine, name, cap_tools))
            results[name] = result.message
            fixed.append(name)
            keep_result(path, kept, name, inputs_hash(machine, name, tools), result)
        print(f"{done}/{len(again)}  {name}  " + (f"capture {result.variant}" if result.variant else
                                                result.message + ("  (not kept)" if result.transient else "")),
              flush=True)
    return fixed


def write_report(path, names, results, kept, in_openmsx, in_snapcas, fixed):
    """Writes the report and cache files, prints failure groups, and returns exit status."""
    with open(path, "w") as report, open(path + ".cache", "w") as f:
        for name in names:
            report.write(f"{name}\t{results[name]}\n")
            if name in kept:
                f.write(cache_line(name, kept[name]))

    failed = {name for name in names if results[name] != pipeline.PASS}
    for listed, file in ((in_openmsx, OPENMSX_FAILURES), (in_snapcas, SNAPCAS_FAILURES)):
        if listed - failed:
            print(f"In {os.path.relpath(file, ROOT)}, but passing now: " + ", ".join(sorted(listed - failed)))
    if fixed:
        print(f"{len(fixed)} game files pass with a capture line that the run wrote: " + ", ".join(sorted(fixed)))
    print(f"{len(names) - len(failed)} of {len(names)} game files pass; the results are in {path}")
    new = sorted(failed - in_openmsx - in_snapcas)
    group("These game files fail in openMSX itself, as tests/openmsx-failures.txt lists:",
          sorted(failed & in_openmsx), results)
    group("These game files fail because of snapcas, as tests/snapcas-failures.txt lists:",
          sorted(failed & in_snapcas), results)
    group("These game files fail, and neither list holds them:", new, results)
    return 3 if new else 0


def main():
    parser = msx.Parser(description="Make and check every shipped game file's image on a machine.")
    parser.add_argument("machine", help="a machine file's name below machines/, without .txt")
    parser.add_argument("--dos", help="the folder that holds the DOS system files (default: the machine's, "
                                      "below dos/)")
    parser.add_argument("--full", action="store_true", help="give every game file a new result")
    parser.add_argument("--no-fix", action="store_true",
                        help="do not try a game file that fails on the machine's capture variants, and write "
                             "no capture line")
    parser.add_argument("--workers", type=int, default=11,
                        help="the number of games to run at once (default: 11, as openMSX keeps about one "
                             "core busy)")
    args = parser.parse_args()
    if not os.path.isfile(msx.machine_path(args.machine)):
        print(f"games.py: {msx.machine_path(args.machine)}: no such machine file", file=sys.stderr)
        return 1
    names = gamefile.game_names()
    try:
        msx.check_firmware(args.machine)
        dos = os.path.abspath(args.dos) if args.dos else msx.dos_folder(args.machine)
        msx.dos_files(dos)
        in_openmsx = read_failures(OPENMSX_FAILURES, args.machine, names)
        in_snapcas = read_failures(SNAPCAS_FAILURES, args.machine, names)
        if in_openmsx & in_snapcas:
            raise ListError(f"{sorted(in_openmsx & in_snapcas)[0]} is in both lists of failures for {args.machine}")
        version = msx.version()
        tools = tools_hash(dos, version)
        cap_tools = capture_tools_hash(version)
    except (OSError, msx.MachineError, ListError) as e:
        print(f"games.py: {e}", file=sys.stderr)
        return 1

    keys = "-keys" if os.environ.get("SNAPCAS_KEYS") == "1" else ""
    path = os.path.join(REPORTS, args.machine + keys + ".txt")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    cache = {} if args.full else read_cache(path + ".cache")
    games, errors = load_games(args.machine, names)
    hashes = {name: inputs_hash(args.machine, name, tools) for name in names if name not in errors}
    kept, todo = {}, []
    for name in hashes:
        entry = cache.get(name)
        if entry is None or entry.inputs != hashes[name]:
            todo.append(name)
            continue
        game = games[name]
        if entry.message == pipeline.PASS and not image_matches(
                gamefile.published_path(args.machine, game.folder, game.name), entry.digest):
            todo.append(name)
            continue
        kept[name] = entry
    cap_hashes = {name: inputs_hash(args.machine, name, cap_tools) for name in todo}
    reuse = set() if args.full else {name for name in todo if snapshot_valid(args.machine, name, cap_hashes[name])}
    reused_note = f" ({len(reuse)} reusing snapshot)" if reuse else ""
    print(f"{args.machine}: {len(names) - len(todo) - len(errors)} unchanged, {len(todo)} to run{reused_note}, "
          f"{len(errors)} without their tapes in downloads/", flush=True)
    results = {name: entry.message for name, entry in kept.items()}
    results.update(errors)
    pool = concurrent.futures.ThreadPoolExecutor(args.workers)
    try:
        no_retry = run_batch(pool, args.machine, dos, todo, reuse, hashes, cap_hashes, path, results, kept)
        variants = [] if args.no_fix else msx.read_machine(msx.machine_path(args.machine)).variants
        again = [name for name in names if variants and name in kept and name not in errors and name not in no_retry
                 and results[name] != pipeline.PASS and not games[name].capture and name not in in_openmsx]
        fixed = retry_variants(pool, args.machine, dos, again, tools, cap_tools, path, results, kept)
    except KeyboardInterrupt:
        pool.shutdown(wait=False, cancel_futures=True)
        stop_games()
        print(f"\ngames.py: stopped by Ctrl-C. {path}.cache keeps the results so far, and the next run "
              "goes on from them", file=sys.stderr)
        return 130
    pool.shutdown()
    return write_report(path, names, results, kept, in_openmsx, in_snapcas, fixed)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
