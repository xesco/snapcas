# Restorer & Check Internals

This document covers how `bin/SNAPCAS.COM` restores a `.SNP` image on real hardware, how `tools/check.py` verifies it in `openMSX`, and how `tools/games.py` runs the full collection.

## Restorer

`src/snapcas.asm` assembles to `bin/SNAPCAS.COM`, which runs under MSX-DOS 1, MSX-DOS 2, or Nextor. It performs five phases:

1. **Validate image and hardware:**
   - Parses `<GAME>` (and optional `/M` manual tape switch), opens `<GAME>.SNP`, reads the 4,096-byte header, and checks `SNAPCAS6` (`IMAGE_FORMAT`).
   - Computes CRC-16 of the machine's 32 KB main ROM (and 16 KB sub-ROM on MSX2/MSX2+) and stops if either differs from the header.
   - Verifies DOS's four pages live in a single memory mapper, confirms every target RAM slot is actually writable RAM (and matches `H_NOEXP`), and checks compatibility of `rom keep`, `service t0`, and `sub0` (`FLAG_P0`) with DOS's mapper slot.
2. **Plan segment allocation:**
   - Allocates free mapper segments (via MSX-DOS 2/Nextor `ALL_SEG`, or by probing mapper registers under MSX-DOS 1) for:
     - **Service segments:** `T0` + code segment + tape segments.
     - **Holding segments:** Temporary segments for any game RAM page whose target `(slot, segment)` collides with one of DOS's active segments (so DOS stays intact while reading the file).
     - **Worker segment:** A segment in page 1 or 2 where the final restore loop runs after DOS is shut down.
   - If free segments are insufficient, prints `needs N free mapper segments, and DOS has M` and exits cleanly to DOS.
3. **Stream records from disk:**
   - Reads each 16 KB record directly into its destination RAM/VRAM/service segment (or into its holding segment if it collides with DOS). Type `5` zero-VRAM records zero VRAM without reading disk bytes.
   - Fills the tape service's slot and segment fields, `SLTTBL` when needed, the tape segment table, and the `/M` mode byte. It enables live bank reads on readable mappers and fills the tagged slot operands for compact tape stubs.
   - Completes the restorer-owned bytes of the 26-byte tail (`TAIL_MAP`, `TAIL_PORT`, `TAIL_A8`, `TAIL_SUB`, `TAIL_LD`) inside the tail record (`H_TAILREC`).
4. **Stop floppy motor & shut down DOS:**
   - Waits 180 VDP ticks (~3 s) with interrupts enabled so floppy drive motors spin down cleanly.
   - Disables interrupts (`DI`), executes all header port writes (PSG, PPI, V9938+ palette/command regs, VDP regs, VRAM pointer), and switches into the worker segment.
5. **Copy held pages & jump to tail:**
   - Copies every held RAM page into its true DOS-mapper segment, writes subslot registers (writing `00h` for any slot flagged in `H_NOEXP`), restores mapper registers `FCh`–`FFh` (except the worker's page), loads CPU registers `BC`, `DE`, `HL`, `AF'`, `BC'`, `DE'`, `HL'`, `IX`, `IY`, `I`, and `IM`, and jumps to the 26-byte tail below the game's `SP`.
   - The tail maps the game's segment back into the worker's page, writes `A8h` (and `FFFFh` if the worker couldn't), pops `AF`, loads `SP`, optionally executes `EI`, and jumps to `PC`.

## Four-point check

`tools/check.py` + `tools/tcl/check.tcl` boots a temporary disk containing DOS, `SNAPCAS.COM`, `<GAME>.SNP`, and an `AUTOEXEC.BAT` running `SNAPCAS <GAME>`, then runs the restored game for **60 emulated seconds** (saving savestates at `10s`, `20s`, `30s`, `40s`, `50s`, `60s` and writing `check/report.txt` and, on resident machines, `check/rescall.txt`):

| Point | What it verifies | Failure conditions |
|---|---|---|
| **1 — Restore fidelity** | At the exact tail `JP`, compares every kept RAM page (excluding `build.txt`'s patched ranges and `FCC9h`–`FD88h` clear), VRAM, CPU registers, slots, mapper registers, VDP/palette/VRAM pointer, and PSG state against `snap/`. | Restorer exits with an error message, tail `JP` never executes within timeout, or any register/memory byte differs. |
| **2 — Page 3 protection** | Watchpoints monitor the tape service's page 3 blocks, `sub0`, `rescode`, and `resstack` (when `SP` is outside `resstack`) during the 60 s run. | The game writes into a guarded byte. The check ignores the service's own writes and stops guarding its blocks when it detects the end of tape. |
| **3 — Stability** | Watches for restarts of `SNAPCAS.COM`, the BIOS boot screen at 2+ savestates, `RST 38h` execution, stack wraparound and stalled BIOS tape reads. | Reboots to DOS or boot screen, executes >100,000 `FFh` (`RST 38h`) bytes, enters `0038h` with >32 distinct `SP` values below `0100h`, or remains in the BIOS tape reader as described below. Intentional loader resets that start the game pass. |
| **4 — No BASIC error** | Inspects text screens at savestates for standard MSX-BASIC error messages (e.g. `Syntax error in ...`, `Overflow in ...`). | Any BASIC error message appears. Games intentionally pausing at `Ok` without an error pass. |

For point 2, the builder records the exact number of padding bytes after the final block in `build.txt` alongside the position and end addresses (`cpos`). The check protects the service until the game has read the last data byte. It also watches the automatic rewind in case the position has already returned to the start of a side.

For an image without tape service, point 3 checks for a stalled read **at restore and at all six samples**. The motor must be on, interrupts disabled, the main ROM selected in page 0 and the interrupt counter (`JIFFY` at `FC9Eh`) unchanged throughout. The PC must be in the BIOS tape reader (`1A63h`–`1B44h`) or in a page 0 helper with an immediate return address in the reader. At the tail's jump the check uses its target for the game's PC. This also covers older snapshots and fixed-time captures.

If only the six later samples show the wait, point 3 reports it as a note. A game can start a new read to load a saved position from the player's own cassette. This happens in the later parts of Gnome Ranger and Knight Orc. A wait that starts after the first sample can go undetected.

### Gameplay-start key mode (`SNAPCAS_KEYS=1`)

Setting `SNAPCAS_KEYS=1` injects simulated keypresses during the 60-second check to exercise menus and gameplay startup: `Space` at 15 s, `0` at 25 s, `1` at 35 s, and `Space` at 45 s. This catches post-menu overwrites of `rescode`/`resstack`, tape service collisions, and Spectrum `OUT (0FEh),A` or MSX1 BIOS crashes that idle title screens hide. (Pure BASIC programs waiting for input may report a false-positive `Syntax error` on `0`/`1`.)

### Warnings during card sync

For shipped and custom games, a failed check leaves an empty file in `out/work/<machine>/<game>/failed-checks/` named after the image's SHA-256 digest. Runs with `SNAPCAS_KEYS=1` add the suffix `-keys`. Each capture variant replaces `check/report.txt`, so [sync](../CLI.md#sync) uses these files to identify the exact image that failed. A pass removes only the matching file. An interrupted check leaves prior results alone.

Older reports lack an image digest. If the work folder is missing or predates this feature, run `snap --check` again to establish a result.

## Batch runner

`make games MACHINE=<machine>` invokes `tools/games.py`, which runs `tools/pipeline.py` across the shipped games in parallel. `FULL=1` bypasses both levels of caching.

| What the runner reuses | Conditions |
|---|---|
| A passing result | The inputs match and the published `.SNP` has the SHA-256 digest of the bytes that passed in openMSX. |
| A snapshot for a new build and check | `snap/state.txt` exists and `snap/.hash` matches the tapes, game and machine files, openMSX version and `CAPTURE_TOOLS`. |

Before a fresh capture or variant trial, the runner removes `snap/.hash`. A failed capture cannot give leftover state a new hash. A completed capture can still be reused after a build or check failure. When a variant passes, the runner writes the commented `capture <variant>` line, then records both hashes using the updated game files. `FIX=0` disables variant retries and these edits.

Before publishing a checked image, the pipeline moves the work file to a private name and compares its digest with the bytes imported into openMSX. A new build can write to the original path without changing the file being published. If the digest differs, the previous published image stays in place and the next batch retries the game.

The report in `out/games/<machine>.txt` has one result per game. The cache in `out/games/<machine>.txt.cache` stores the game path, input hash, checked image digest (empty on failure), and result as four tab-separated fields. The input hash also covers the build and check tools, binaries, DOS files and `SNAPCAS_KEYS`. Runs with gameplay keys use `<machine>-keys.txt` and a separate cache.

The runner appends completed results as it goes, then rewrites the cache in game order. It ignores incomplete lines and old entries without the digest field. A missing or changed image triggers a rebuild and check.

The runner groups failures using `tests/openmsx-failures.txt` and `tests/snapcas-failures.txt`. Unlisted failures make the batch exit with an error.
