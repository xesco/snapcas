#!/usr/bin/env python3
"""Run a game's restorer in openMSX and check the restore (docs/internals/restorer-and-check.md,
Check).

Usage: check.py <game> <machine> --dos <dir>

<game> and <machine> are as for capture.py. <dir> holds the DOS system files:
NEXTOR.SYS and COMMAND2.COM, MSXDOS2.SYS and COMMAND2.COM, or MSXDOS.SYS and
COMMAND.COM. The report goes to check/report.txt in the game's work folder.

Exit status: 0 when the check passes, 1 for an error in the command line or
the input files, 2 when openMSX fails, 3 when the check fails.
"""
import hashlib
import os
import shutil
import struct
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import gamefile  # noqa: E402
import msx  # noqa: E402
from snapshot import Snapshot  # noqa: E402

TIMEOUT = 600  # real seconds for one check
COM = os.path.join(ROOT, "bin", "SNAPCAS.COM")
# The restorer's symbols, which make all writes: the check works without them.
SYMBOLS = os.path.join(ROOT, "out", "snapcas.sym")
# The seconds that the restored game runs in the check.
SECONDS = 60
# The emulated seconds that the restore may take, from the boot steps' end to
# the tail's jump: RESTORE, or for a large image on a slow disk the seconds to
# read the image at READ_RATE bytes a second, after READ_START seconds for DOS's
# boot. The slowest disk of the shipped machines is the HB-F700P's floppy drive,
# which reads about 3,300 bytes a second under MSX-DOS 2.
RESTORE = 120
READ_START = 30
READ_RATE = 2048


def read_facts(out):
    """build.txt's facts (docs/internals/service-and-resident.md, Check), under their names: the service
    flag, the tail's address and fields, the area that the service's part of
    page 3 takes by default, the patched ranges, and the tape service's part,
    its code block when a game file puts it apart, moved part, tape positions'
    addresses and the addresses of its jumps at
    the tape's end, sub0's bytes in page 3, and the call of the machine's
    resident program, each as a Tcl list, empty when the image has none."""
    facts = {"service": "0", "tail": "", "free": "", "patched": [], "part": "", "partcode": "", "moved": "",
             "cpos": "", "ended": "", "rescall": "", "resvector": "", "rescode": "", "resstack": "", "sub0": ""}
    with open(os.path.join(out, "build.txt")) as f:
        for line in f:
            if line.strip() and not line.startswith("#"):
                key, value = line.rstrip("\n").split(" ", 1)
                if key == "patched":
                    facts["patched"].append(value)
                else:
                    facts[key] = value
    facts["patched"] = " ".join(facts["patched"])
    return facts


def capture_reset(snapshot):
    """The seconds from the snapshot to the first reset that the capture's log
    holds after it, or "" (docs/internals/restorer-and-check.md, Check, point 3). The capture goes on
    for 29 seconds after the moment that it saves for the snapshot, so the log
    holds the resets of those seconds. A snapshot at a TAPION call's entry is
    earlier than that moment, so a reset can come later after it: one that
    comes after the check's seconds does not count."""
    taken = None
    with open(snapshot.path("log.txt")) as f:
        for line in f:
            time, _, text = line.partition(" ")
            if text.startswith("snapshot"):
                taken = float(time)
            elif taken is not None and text.startswith("the game reset the machine"):
                delay = float(time) - taken
                return f"{delay:.1f}" if delay < SECONDS else ""
    return ""


def stop_address(com, symbols):
    """The address of the restorer's stop_message, where it prints the message
    that refuses an image, and the 3 bytes there in SNAPCAS.COM's bytes, as a
    Tcl list. Empty without the symbols, or when they are another assembly's
    than SNAPCAS.COM: stop_message starts with a call of print."""
    found = {}
    try:
        with open(symbols) as f:
            for line in f:
                label, _, value = line.partition(": EQU ")
                if label in ("stop_message", "print"):
                    found[label] = int(value, 16)
    except (OSError, ValueError):
        return ""
    if len(found) < 2:
        return ""
    try:
        offset = found["stop_message"] - 0x100
        code = bytes([0xCD]) + struct.pack("<H", found["print"])
    except struct.error:
        return ""
    if offset < 0 or com[offset:offset + 3] != code:
        return ""
    return f"{found['stop_message']} " + " ".join(str(b) for b in code)


def verdict(report):
    """The exit status for a report's text: 0 when all four points pass, 3
    when one fails, and 2 for a report that openMSX left before its end.
    check.tcl writes point 1 at the restore and points 2 to 4 together, 60
    emulated seconds later, so a report that stops after a passed point 1 is
    one that openMSX left, unless it ends with a point that an error of
    check.tcl failed, which its "check:" line shows."""
    lines = report.splitlines()
    if all(f"point {n}: pass" in lines for n in (1, 2, 3, 4)):
        return 0
    ended = any(line.startswith(("point 4:", "  check: ")) for line in lines)
    return 2 if "point 1: pass" in lines and not ended else 3


# The two results of a point in the report.
RESULTS = ("pass", "fail")


def points(report):
    """A report's points, in its order, as [(number, whether it passes, the
    lines of what failed it)]. The lines keep their indent. A line before the
    first point is in a first entry whose number is None."""
    found = []
    for line in report.splitlines():
        words = line.split()
        if len(words) == 3 and words[0] == "point" and words[1] in ("1:", "2:", "3:", "4:") and words[2] in RESULTS:
            found.append((int(words[1][:-1]), words[2] == "pass", []))
        else:
            if not found:
                found.append((None, False, []))
            found[-1][2].append(line)
    return found


def restore_seconds(size):
    """The emulated seconds that the restore of an image of size bytes may
    take."""
    return max(RESTORE, READ_START + size // READ_RATE)


def _failure_marker(out, digest, keys):
    # Each variant replaces check/report.txt. Keep the verdict for each
    # distinct image outside check/, including runs with gameplay keys.
    return os.path.join(out, "failed-checks", digest + ("-keys" if keys else ""))


def _record_check(out, digest, keys, status, report):
    """A completed check updates only its own image and key setting."""
    # An empty or truncated report can fail the gate without a failed point.
    if status == 3 and not any(n and not passed for n, passed, _ in points(report)):
        return
    marker = _failure_marker(out, digest, keys)
    try:
        if status == 3:
            os.makedirs(os.path.dirname(marker), exist_ok=True)
            open(marker, "ab").close()
        elif os.path.isfile(marker):
            os.remove(marker)
    except OSError as e:
        print(f"check.py: warning: cannot update the sync warning for {marker}: {e}", file=sys.stderr)


def failed_checks(machine, key, data):
    """The check modes that failed for the exact bytes sync is copying."""
    out = gamefile.out_folder(machine, gamefile.game_folder(key))
    if not os.path.isdir(os.path.join(out, "failed-checks")):
        return []
    digest = hashlib.sha256(data).hexdigest()
    return [mode for keys, mode in ((False, "--check"), (True, "--check with SNAPCAS_KEYS=1"))
            if os.path.isfile(_failure_marker(out, digest, keys))]


def settings(snapshot, report, name, state_name, facts, size, resident=None, keys=False):
    """Tcl variables for check.tcl: its own, the names and values of the
    snapshot's state as kv, and build.txt's facts under their names. size is
    the image's size in bytes, and resident the machine's resident program or
    None."""
    with open(COM, "rb") as f:
        com = f.read()
    s = {
        "report": msx.tcl_word(report),
        "restore": str(restore_seconds(size)),
        "snap": msx.tcl_word(snapshot.folder),
        "pages": str(len(snapshot.ram_names)),
        "kv": "{" + " ".join(f"{k} {v}" for k, v in snapshot.state.items()) + "}",
        "capreset": msx.tcl_word(capture_reset(snapshot)),
        "state": state_name,
        "name": msx.tcl_word(name),
        "com": msx.tcl_bytes(com[:3]),
        "stop": "{" + stop_address(com, SYMBOLS) + "}",
        # The check's keys: 1 presses space during the 60 seconds (check.tcl,
        # press_keys).
        "keys": "1" if keys else "0",
        "resident": "{" + ("" if resident is None else
                           " ".join(str(n) for n in (resident.slot_id, resident.address, *resident.code))) + "}",
        **{key: "{" + value + "}" for key, value in facts.items()},
    }
    return "".join(f"set ::C({k}) {v}\n" for k, v in s.items())


def _prepare_check(game_arg, machine_name, dos_dir, keys):
    """Loads check inputs and builds the Tcl script and output paths."""
    try:
        folder = gamefile.game_folder(game_arg)
        game = gamefile.read_game(folder, machine_name)
        machine = msx.read_machine(msx.machine_path(machine_name))
        dos = msx.dos_files(dos_dir)
        out = gamefile.out_folder(machine_name, folder)
        image = gamefile.image_path(machine_name, folder, game.name)
        snapshot = Snapshot(os.path.join(out, "snap")).load()
        if not os.path.exists(image):
            raise OSError(f"{image}: no image; run build.py first")
        with open(image, "rb") as f:
            data = f.read()
        facts = read_facts(out)
        if not facts["tail"]:
            raise OSError(f"{out}/build.txt: no tail line; run build.py again")
        check_dir = os.path.join(out, "check")
        report = os.path.join(check_dir, "report.txt")
        state_name = f"snapcas-check-{os.getpid()}"
        boot_after = (msx.at_prompt(machine, f"{machine.dos[1]}:\rAUTOEXEC", "start_check")
                      if machine.dos else "start_check")
        script = (settings(snapshot, report, game.name, state_name, facts, len(data), machine.resident, keys)
                  + msx.tcl("tcl/memory.tcl") + msx.tcl("tcl/check.tcl")
                  + f"\nsafe {{boot {{{msx.boot_steps(machine)}}} {{{boot_after}}}}}\n")
    except (OSError, gamefile.GameFileError, msx.MachineError) as e:
        raise msx.Failure(1, f"check.py: {e}")
    return game, machine, dos, data, check_dir, report, state_name, script


def _make_check_disk(check_dir, game_name, dos, data, disk_size):
    """Creates the check directory, AUTOEXEC.BAT, and boot disk image."""
    shutil.rmtree(check_dir, ignore_errors=True)
    os.makedirs(check_dir)
    autoexec = os.path.join(check_dir, "AUTOEXEC.BAT")
    with open(autoexec, "w", newline="") as f:
        f.write(f"SNAPCAS {game_name}\r\n")
    disk = os.path.join(check_dir, "disk.dsk")
    try:
        # Give openMSX the same bytes whose digest identifies the result,
        # even if a new build replaces the work image during import.
        with tempfile.TemporaryDirectory(dir=check_dir) as folder:
            image = os.path.join(folder, game_name + ".SNP")
            with open(image, "wb") as f:
                f.write(data)
            msx.make_disk(disk, dos + [COM, image, autoexec], disk_size)
    except msx.DiskError as e:
        raise msx.Failure(2, f"check.py: {e}", broke=e.broke)
    except OSError as e:
        raise msx.Failure(2, f"check.py: {e}", broke=True)
    return disk


def check(game_arg, machine_name, dos_dir):
    """Runs the restorer of a game's image in openMSX on a machine, as
    check.py's arguments name them, with the DOS system files of dos_dir.
    Returns (verdict, report_text): 0 on pass, 3 on fail."""
    status, text, _ = check_image(game_arg, machine_name, dos_dir)
    return status, text


def check_image(game_arg, machine_name, dos_dir):
    """As check(), with the SHA-256 of the bytes that passed. The batch
    runner must not take its digest from a later build at the same path."""
    keys = os.environ.get("SNAPCAS_KEYS") == "1"
    game, machine, dos, data, check_dir, report, state_name, script = _prepare_check(
        game_arg, machine_name, dos_dir, keys)
    disk = _make_check_disk(check_dir, game.name, dos, data, machine.disk_size)
    msx.remove_savestates(state_name)
    try:
        stderr = msx.run([*machine.args, f"-{machine.disk}", os.path.abspath(disk)], script, timeout=TIMEOUT)
        for path in msx.savestates(state_name):
            shutil.move(path, os.path.join(check_dir, os.path.basename(path)[len(state_name) + 1:]))
    except Exception as e:
        raise msx.Failure(2, f"check.py: openMSX failed: {e}", broke=True)
    finally:
        msx.remove_savestates(state_name)
    if not os.path.exists(report):
        raise msx.Failure(2, f"check.py: openMSX stopped before the report; see {check_dir}{msx.last_output(stderr)}",
                          broke=True)
    with open(report) as f:
        text = f.read()
    status = verdict(text)
    if status == 2:
        raise msx.Failure(2, "check.py: openMSX stopped before the report's end; see "
                          f"{check_dir}{msx.last_output(stderr)}", broke=True, output=text)
    digest = hashlib.sha256(data).hexdigest()
    if gamefile.game_key(game.folder) is not None:
        _record_check(os.path.dirname(check_dir), digest, keys, status, text)
    return status, text, digest if status == 0 else None


def main():
    parser = msx.Parser(description="Run a game's restorer in openMSX and check the restore.")
    parser.add_argument("game", help="a folder below games/, or a folder's path, that holds game.txt")
    parser.add_argument("machine", help="a machine file's path below machines/, without .txt")
    parser.add_argument("--dos", required=True, help="the folder that holds the DOS system files")
    args = parser.parse_args()
    try:
        status, text = check(args.game, args.machine, args.dos)
    except msx.Failure as e:
        return e.show()
    print(text, end="")
    return status


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
