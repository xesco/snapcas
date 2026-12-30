# Tape Service & Resident Program Calls

This document explains how `tools/build.py`, `tools/resident.py`, and `bin/SERVICE.BIN` serve multi-load tapes from mapper RAM and keep machine-resident programs (such as SX2RES) running during gameplay.

## Tape service

Single-load games receive no tape service—the restored machine is identical to the snapshot. Multi-load games (`service 1` in `state.txt`, unless overridden by `service no`) embed all tape data from up to four sides in DOS mapper segments and intercept BIOS cassette calls `00E1h`–`00F3h` (`TAPION`, `TAPIN`, `TAPIOF`, `TAPOON`, `TAPOUT`, `TAPOOF`, `STMOTR`).

The service has three cooperating pieces (layouts in [FORMATS.md](../FORMATS.md#tape-service-tables)):
- **`T0` (16 KB segment):** A RAM copy of BIOS page 0 (`rom.bin[0:4000h]`) whose tape routines at `19DDh`–`1B44h` are replaced with stubs from `SERVICE.BIN` part 1 (`00F3h` `STMOTR` is also repointed). `T0` intercepts any game or BASIC code that calls `00E1h`–`00F3h` through page 0.
- **Page 3 part (163 bytes):** Lives in the game's page 3 RAM so it stays visible while page 0 switches between `T0`, the game's page 0 RAM, and the code segment. It holds 26 bytes of entry jumps and data (`xxE1h`–`xxFAh`) and a 137-byte block containing `tramp`, `tapiof`, `stmotr`, `e_run`, and the `sub` helper.
- **Code segment + tape segments (up to 64 segments = 1 MB):** The code segment holds a 104-byte header, the `TAPION`, `TAPIN` and manual playback routines, a [side table](../FORMATS.md#side-table) and the start of the tape. Subsequent segments hold the rest of the tape. `TAPIN` preserves BIOS register contracts (including returning `B = 0`).

During build, `tools/patches/tapecode.py` scans RAM pages and patches direct `CALL` instructions to `00E1h`, `00E4h`, `00E7h`, and `00F3h`, `LD HL,00E1h/00E4h; CALL` sequences, and `TAPION` stubs so they reach the page 3 entries (`xxE1h`–`xxF3h`), catching loaders that page out `T0`.

## Page 3 part and split placement

By default, `build.py` places the 163-byte page 3 part at `FCE1h`–`FD83h` when `FCC9h`–`FD88h` (BASIC's `SLTATR`/`SLTWRK`) are all zero at the snapshot and clear of the tail. If that area is occupied, `build.py` searches downward from `F1E1h` to `C0E1h` for 163 contiguous zero bytes.

When automatic placement fails or a game writes to the chosen area during play, a game file can control placement with `service at`:
- **Contiguous:** `service at <xxE1>` (`C0E1h`–`FEE1h`) relocates the entire 163-byte part using `SERVICE.BIN` part 7 (high-byte relocations).
- **Split:** `service at <xxE1> <code>` places only the 26-byte entries/data block at `xxE1h` and moves the 137-byte code block independently to any page 3 address `<code>` using `SERVICE.BIN` part 8 (16-bit relocations).
- **Allowed bytes for explicit `service at`:** Zero bytes anywhere in page 3, unused `C9h` (`RET`) hooks inside `BIOS_HOOKS` (`FD9Ah`–`FFC8h`), and non-zero MSX2/MSX2+ BIOS system bytes in `FFE7h`–`FFFAh` (`RG8SAV`–`RG23SAV`, `MINROM`, `RG25SAV`) for explicit `service at` blocks when the game never calls the BIOS (e.g., *Power Drift*'s `service at FFE1 FF01` on SX-2).

## `sub0` helper

When a multi-load game keeps RAM in page 0 inside DOS's expanded mapper slot (e.g. `sx2-extramapper-mcp`, where main ROM is `0-0` and Extra-Mapper RAM is `0-1`), switching page 0 to `T0` or the code segment requires changing slot 0's subslot register at `FFFFh` as well as port `FCh`—even if `sub0` was `55h` (all RAM) at snapshot time, because the game may later map `0-0` to call `TAPION`/`TAPIN`.

`build.py` (`needs_sub0()` / `place_sub0()`) detects this (`ps == 0 and ss != 0` on an expanded slot) and installs the 23-byte `sub0` helper from `SERVICE.BIN` part 5, pointing `e_run.call` at it and setting `FLAG_P0` in the image header. `place_sub0()` tries locations in order:
1. `xxC9h` immediately before the entries block (`00h`, or `00h`/`C9h` inside `BIOS_HOOKS`).
2. Unused `C9h` BIOS hooks in `FF01h`–`FFC7h`.
3. BASIC's zero `TRPTBL` bytes in `FC4Ch`–`FC9Dh`.

## `T0` mode

For one or two sides, if page 3 has no room for the 163-byte part or the game file requests `service t0`, `build.py` uses `SERVICE.BIN` part 4 to put the tape routines inside `T0` (`19DDh`–`1B44h`).
- **Requirements:** Page 0 RAM must not be in DOS's mapper (otherwise `T0` and the game's page 0 conflict on port `FCh`), `rom keep` must not be set, and the remaining tape must fit in at most **16 segments (256 KB)**.
- **Borrowed page:** Because `TAPIN` runs inside `T0` in page 0, it temporarily borrows page 2 (or page 1 if page 2 is not in a mapper) to read each tape segment, using no stack.
- **Stub patching:** `tools/patches/t0stub.py` rewrites the complete `FC9Ah` trampoline builder and adds `OR n` between `AND H` and `LD L,A`. The restorer supplies DOS's mapper slot number. The trampoline preserves the caller's live slot selections in pages 1–3.
- **Trade-offs:** No manual `/M` mode and no `TAPIN` header/padding skip (not enough room inside `19DDh`–`1B44h`).

Three- and four-side images need the page 3 part. If no space is available, the builder rejects the image before falling back to `T0`. Use a suitable `service at` placement or a different capture variant.

With either service, the restorer probes mapper readback through page 2. On hardware that reports the mapper bank, a tape call saves and restores the live bank for the page it temporarily uses. Write-only mappers use the bank from the image, or the installed `T0` bank where it replaces the ROM.

### `T0` and sub-ROM in one slot

On machines where DOS's mapper and the MSX2/MSX2+ sub-ROM share one expanded slot (e.g., `sx2`: RAM in `3-0`, sub-ROM in `3-1`), BIOS `CALSLT` writes the sub-ROM's subslot to `FFFFh` while executing from page 0—which would map `T0` out underneath itself. `build.py` locates `CALSLT`'s subslot routine and `CLPRIM` jump inside `rom.bin` and redirects them to `t_s` and `t_c` in `T0`, which delegate the subslot switch to `sub` in page 3.

Compact `T0` reserves no RAM in page 3 and leaves `CALSLT` unchanged. On a shared primary slot, a sub-ROM call can switch out the running code. If a game reproduces this failure, check whether a machine-specific `service at` placement or capture variant can use the standard service safely.

## Manual tape

Passing `/M` to `SNAPCAS.COM` sets the code segment's mode byte (`0054h`) to `1` (ignored in `T0` mode). `E_STOP` (`xxFAh`) tracks whether the virtual motor is stopped (initialized from snapshot `ppic` bit 4, and set by `TAPIOF`, `STMOTR`, or end-of-side). On the next `TAPION`, the service waits for a keypress—flashing the border (VDP R#7, restored from `RG7SAV` or snapshot R#7):
- `RETURN` (yellow): resume playback (waits for key release so the game never sees `RETURN`; advances one side at a boundary and waits for a side selection at the final end).
- `GRAPH` rewinds the current side and starts playback.
- Shift + Left or Right selects the previous or next side and starts playback at its beginning.
- `CTRL+STOP` aborts with carry set.

All services check row 8 for the arrows when Shift is held and wait for key release after a selection. On two sides either arrow toggles sides. On one side both are ignored. In automatic mode the service polls at `TAPION` entry. After the last side, automatic searches return to Side 2 on multi-sided tapes. Manual selection wraps in both directions. See [Tape keys](../PLAYING.md#tape-keys).

## Resident program calls

On machines declaring `resident <slot> <addr> <bytes...>` (e.g., `sx2-extramapper-mcp` with SX2RES 2.8+ at `3-0 4040h`), `tools/resident.py` refuses any snapshot keeping RAM in the resident slot and installs an interrupt call so the resident stays reachable during gameplay. Before every call, the stub verifies the first 2 signature bytes at `<addr>` (`F5 DB` for SX2RES), so the image still runs cleanly if the resident is not loaded.

`resident.py` selects the lowest-intrusion mechanism the snapshot allows (logged in `build.txt` as `rescall <mode>`):

| Mode | When used | Mechanism & stack |
|---|---|---|
| **`t_res`** | Image has `T0` (`service 1`, no `rom keep`) | Installed at `0038h` in `T0`; uses a private stack inside `T0` (`T_STACK`, below `t_tapion`), zero bytes in game's page 3. |
| **`resb` / `resbg`** | No `T0`, game uses BIOS interrupts (`H.KEYI`) | Installed in page 3 (`FD29h`, `FCC9h`, or `rescode`), hooked from `H.KEYI` (`FD9Ah`), calls entry via BIOS `RDSLT`/`CALSLT`. `resb` uses a 40-byte private stack + tail (`RESB_STACK=28`, `resbe=12`) at `SLTATR`/`SLTWRK` or `resstack`; `resbg` (`resstack no`, 55 bytes) runs on the game's stack and skips the call if `(SP & C000h)` is the entry's page. |
| **`res3` / `res3g`** | Game installs its own interrupt handler (`rescall <addr...>`) or `rescode` / `H.KEYI` when `resb` is not used | Uses port `A8h` directly (no BIOS calls) to map the resident slot and call `<addr>`, plus 6-byte wrappers (17 bytes with tape service) jumping to each listed handler (`build.txt` prints `resvector`). `res3` uses a 24-byte private stack + tail (`RES3_STACK=12`, `res3e=12`); `res3g` (`resstack no`, 45 bytes) uses the game's stack and assumes interrupts are off. |
| **Omitted (`rescall no`)** | Game disables interrupts or overwrites all of page 3 | No resident call installed; game-file `patch` lines may still install a custom trampoline in page 1/2 (e.g., *Power Drift*). |

Both `rescode` and `resstack` accept zero bytes anywhere in page 3 or unused `C9h` hooks inside `BIOS_HOOKS` (`FD9Ah`–`FFC8h`), and point 2 of the check guards both regions against game writes.
