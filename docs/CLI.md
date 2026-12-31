# CLI Reference

This page documents `snapcas.py` for end users and contributors: every subcommand, flag, environment variable, firmware prerequisite, and exit code.

Run `./snapcas.py` from the repository root on macOS/Linux (`python3 snapcas.py` if the executable bit was stripped), or `py snapcas.py` on Windows. `snapcas.py` uses only the Python 3 standard library and works with the prebuilt `bin/SNAPCAS.COM` and `bin/SERVICE.BIN`.

## Commands

| Command | Description |
|---|---|
| `snapcas.py list [text] [--all]` | Search or list shipped and custom games. |
| `snapcas.py machines` | List all 13 shipped MSX configurations. |
| `snapcas.py snap <game> <machine> [--check [--dos <dir>]]` | Download tapes, build a `.SNP` image, and optionally check it. |
| `snapcas.py sync <machine> <destination> [<game>]` | Copy `SNAPCAS.COM` and built images to an SD card or disk folder. |
| `snapcas.py try <game> <machine> [--dos <dir>]` | Launch a built image interactively in `openMSX` with video and sound. |
| `snapcas.py --version` | Print the `snapcas` version and exit. |

Pass `--help` to `snapcas.py` or any subcommand for inline usage.

## list

```sh
./snapcas.py list [text] [--all]
```

Prints shipped games and `custom/` games whose folder path or title matches `text` (case-insensitive). Omit `text` to list all games.

- Compilation entries (subfolders such as `SUPERMSX/GOLF`, or zips holding 4 or more games) are hidden by default and counted in the footer. Multi-part titles with 2–3 entries from one zip (e.g., `RUR-1`, `RUR-2`) are always listed.
- Pass `--all` to include compilation entries.

```text
$ ./snapcas.py list wall
WALL-THE  Wall, The (1987)(Erbe Software)[RUN'CAS-']
WALLBALL  Wallball (19xx)(Tynesoft)[BLOAD'CAS-',R]
2 games, and 1 in compilations, which --all lists
```

## machines

```sh
./snapcas.py machines
```

Lists the 13 shipped machine configurations and their descriptions (see [MACHINES.md](MACHINES.md#supported-machines)).

```text
$ ./snapcas.py machines
fsa1-mfrsd                  Panasonic FS-A1 (MSX2, 64 KB) with a MegaFlashROM SCC+ SD
hb75p-carnivore2            Sony HB-75P (MSX1, 64 KB) with a Carnivore2
...
xp800-sdmapper              Gradiente Expert XP-800 (MSX1, 64 KB) with an SD Mapper v1
```

## snap

```sh
./snapcas.py snap <game> <machine> [--check [--dos <dir>]]
```

Builds `images/<machine>/<game>/<GAME>.SNP` for `<game>` (case-insensitive, e.g. `gauntlet`, `supermsx/golf`, or `custom/mygame`) and `<machine>`.

| Flag | Description |
|---|---|
| `--check` | Restore the `.SNP` in `openMSX` and run the 4-point check ([Restorer & Check](internals/restorer-and-check.md#four-point-check)). |
| `--dos <dir>` | Override the DOS directory used by `--check` (default: the machine's folder in `dos/`). Requires `--check`. |

Execution flow:
1. **Download (shipped games only):** Checks cached tapes in `downloads/` against the SHA-1 in `game.txt`. For a missing tape with a `url` line, downloads the zip and saves the matching member. Most games use File-Hunter. See [Cita and Double Dragon FX4](#cita-and-double-dragon-fx4) for the exceptions. Custom games (`custom/<GAME>`) read local files only.
2. **Capture and build:** Loads the game in headless `openMSX` and packs the `.SNP` image. If a step fails and the game has no `capture` line, `snap` automatically retries each capture variant declared in the machine file and prints the `capture <variant>` line to add if one succeeds.
3. **Check (`--check`):** Boots DOS (downloading Nextor 2.1.0 into `dos/nextor/` automatically when needed), runs `SNAPCAS.COM`, and evaluates all four checks.

```text
$ ./snapcas.py snap gauntlet phc28s-ram64k-carnivore2 --check
Gauntlet (1986)(US Gold)(Side A)[RUN'CAS-'] for phc28s-ram64k-carnivore2
download  Gauntlet (1986)(US Gold)(Side A)[RUN'CAS-'].zip from download.file-hunter.com
copy      Gauntlet (1986)(US Gold)(Side A)[RUN'CAS-'].cas to downloads/GAUNTLET.CAS, sha1 ok
download  Gauntlet (1986)(US Gold)(Side B)[RUN'CAS-'].zip from download.file-hunter.com
copy      Gauntlet (1986)(US Gold)(Side B)[RUN'CAS-'].cas to downloads/GAUNTLEB.CAS, sha1 ok
capture   done
build     done: 14 records, 52 port writes, up to 14 free mapper segments
check     pass  the restored machine equals the snapshot
check     pass  the game does not write to the tape service in page 3
check     pass  the game resumes without a crash, reboot or stalled BIOS tape read
check     pass  the game does not stop at a BASIC error
image     images/phc28s-ram64k-carnivore2/GAUNTLET/GAUNTLET.SNP
```

`snap` always rebuilds the image while reusing verified tapes in `downloads/`. Download only the games you plan to play rather than bulk-scraping File-Hunter.

If capture reports that the BIOS is waiting in `TAPION` or `TAPIN` at the end of a tape side, check that the dump is complete and that the game file names each side in order with `cas` or `tsx`, then `side2`, `side3` and `side4` as needed. `TAPION` searches for a header. `TAPIN` reads a byte. The error gives the side, byte position and program counter. For a complete tape, inspect `snap/log.txt` for unexpected load commands or slot switches.

Point 3 fails if a BIOS read without tape service is already in progress at restore and stays stuck throughout the check. A new read after restore can be a request for a separate save tape. The check prints a note if that read persists through all six samples. In Gnome Ranger or Knight Orc, start with Part 1 unless you have a saved position for the part you loaded.

### Cita and Double Dragon FX4

**Cita** uses the individual cassette in [Edicola 8 bit’s Super MSX issue 15](https://www.edicola8bit.com/giochi?collana=super_msx&console=msx&id=15). The combined cassette cuts the game short. Run `./snapcas.py list --all Cita` to see the compilation entry. The first command below downloads it automatically.

**Double Dragon FX4** includes the final mission reconstructed by Fernando García. The original `DOUBLE88` edition stops after mission 6. Download `Double Dragon-FX4.cas` from [FX’s repair notes](https://msxfx.blogspot.com/2015/06/nuevo-parcheo-double-dragon.html?m=0) and save it as `downloads/DDFX.CAS` before running the second command. The tool verifies the cassette against the checksum in [DDFX’s game file](../games/DDFX/game.txt).

```sh
./snapcas.py snap SUPERMSX/CITA phc28s-ram64k-carnivore2 --check
./snapcas.py snap DDFX phc28s-ram64k-carnivore2 --check
```

## sync

```sh
./snapcas.py sync <machine> <destination> [<game>]
```

Copies `bin/SNAPCAS.COM` and either one built image or all images for the machine to an SD card or disk folder.

```sh
./snapcas.py sync phc28s-ram64k-carnivore2 /Volumes/MSX GAUNTLET
```

The optional game name matches a folder under `images/<machine>/` regardless of case. Include the prefix for a compilation or custom game (e.g. `SUPERMSX/GOLF` or `custom/MYGAME`). If no built image matches, nothing is copied. The game catalogue is never consulted. Omit the game to copy every built image under `images/<machine>/`.

| Source | Destination on card |
|---|---|
| `bin/SNAPCAS.COM` | `BIN/SNAPCAS.COM` |
| Shipped game | `SNAPCAS/<letter>/<GAME>.SNP` (`0-9` for leading digits) |
| Compilation game | `SNAPCAS/<letter>/<COLLECTION>/<GAME>.SNP` |
| Custom game | `SNAPCAS/CUSTOM/<GAME>.SNP` |

Tape controls are part of each `.SNP` image. After a [tape control update](PLAYING.md#updating-existing-images), run `snap` for each affected game before syncing. `sync` copies existing builds without rebuilding them.

`sync` copies only new or changed files. It reserves a free 8.3 name ending in `.$$$` in the destination folder, flushes the temporary copy and compares it byte for byte before replacing the old file. It reads the final copy back too.

Existing `.$$$` files and unrelated images stay on the card. On macOS, `sync` removes AppleDouble metadata files beside its copies. It stops before copying if the destination is named `SNAPCAS` or `BIN`, or if two images would go to the same path.

```text
$ ./snapcas.py sync phc28s-ram64k-carnivore2 /Volumes/MSX
copy      /Volumes/MSX/BIN/SNAPCAS.COM, compared ok
copy      /Volumes/MSX/SNAPCAS/G/GAUNTLET.SNP, compared ok
copied 2, unchanged 0
```

`compared ok` confirms that the copy matches the source. An unchecked image can still be copied.

If the exact image previously failed `--check` for this game and machine, `sync` warns on standard error and continues. The warning also appears when the image is already on the card. It depends on [local check results](internals/restorer-and-check.md#warnings-during-card-sync) in `out/work/`. Older reports lack the image digest, so a silent sync alone cannot confirm a pass.

To recheck, run `./snapcas.py snap <game> <machine> --check`. A pass clears the warning for those bytes and that [gameplay key setting](#environment-variables). If the warning mentions `SNAPCAS_KEYS=1`, set it for the recheck too.

**MSX-DOS 1** has no subdirectories. Copy `SNAPCAS.COM` and `.SNP` files to the root directory manually.

## try

```sh
./snapcas.py try <game> <machine> [--dos <dir>]
```

Starts `openMSX` with a window and sound, boots DOS with `SNAPCAS.COM` and the built image from `images/<machine>/`, runs `SNAPCAS <GAME>`, and leaves keyboard control to you. Build the image with `snap` first. Use `--dos <dir>` to override the DOS folder.

## Environment variables

| Variable | Default | Purpose |
|---|---|---|
| `OPENMSX` | `openmsx` | Path to the `openMSX` binary when it is not on `PATH`. |
| `OPENMSX_HOME` | `out/cache/openmsx-home` (if present), else `~/.openMSX` | `openMSX` user directory for system ROMs and generated firmware. |
| `DOS_DIR` | `dos/` | Directory holding `nextor/`, `msxdos1/`, and `msxdos2/` ([dos/README.md](../dos/README.md)). |
| `SNAPCAS_DOWNLOADS` | `downloads/` | Cache directory for downloaded `.CAS` files. |
| `SNAPCAS_KEYS` | unset | Set to `1` to inject gameplay-start keys (`Space`, `0`, `1`, `Space`) during checks. |

## Firmware and ROMs

- **System ROMs:** Put your MSX model's BIOS ROMs in `openMSX`'s `share/systemroms` folder (`snapcas` cannot ship ROMs). If a ROM is missing, `openMSX` prints the exact filename required.
- **Generated firmware:** Run `make firmware` once before building for `fsa1-mfrsd`, `vg8020-sdmapper`, `xp800-sdmapper`, `hbf700p-ram512k-msxdos2`, or any SX-2 target. It fetches cartridge firmware and generates machine XMLs in `out/cache/openmsx-home/`, symlinking your existing system ROMs.
- **SX-2 BIOS:** Place `OCM-BIOS.DAT` from your SX-2 SD card into `openMSX`'s `systemroms` directory, or pass `make firmware SX2_BIOS=/path/to/OCM-BIOS.DAT`.
- **DOS files:** Nextor downloads automatically. For MSX-DOS 1 or MSX-DOS 2 targets (`hbf700p-ram512k-msxdos2`), supply your own DOS files in `dos/msxdos1/` or `dos/msxdos2/` ([dos/README.md](../dos/README.md)).

## Exit codes

| Code | Meaning |
|---|---|
| `0` | Success. |
| `1` | Bad arguments, unknown game or machine, missing input/DOS/firmware files, or download error. |
| `2` | `openMSX` failed to start, crashed, or timed out. |
| `3` | `--check` failed one or more verification points. |
| `130` | Interrupted (`Ctrl-C`). |
