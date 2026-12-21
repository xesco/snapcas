# Playing on the MSX

This guide is for MSX users running `.SNP` images on real hardware. It covers starting games with `SNAPCAS.COM`, controlling multi-load tapes from the keyboard, manual `/M` mode, and troubleshooting hardware issues.

## Running an image

You need an MSX with a memory mapper and a disk or SD card interface running Nextor, MSX-DOS 2, or MSX-DOS 1.

Copy `bin/SNAPCAS.COM` and your `.SNP` images to your disk. If you used `./snapcas.py sync`, `SNAPCAS.COM` is in `\BIN` and images sit in alphabetical folders (`\SNAPCAS\A`–`Z`, `\SNAPCAS\0-9`, or `\SNAPCAS\CUSTOM`):

```text
CD \SNAPCAS\G
\BIN\SNAPCAS GAUNTLET
```

Under Nextor and MSX-DOS 2, you can pass the full path directly:

```text
\BIN\SNAPCAS \SNAPCAS\G\GAUNTLET
```

Use `\` (shown as `¥` on MSX keyboards) for folders—DOS interprets `/` as an option switch. MSX-DOS 1 has no subdirectories, so place `SNAPCAS.COM` and `.SNP` files in the root directory and run `SNAPCAS GAUNTLET`.

## Tape keys

Multi-load games advance through the tape automatically. If the game asks you to rewind or switch sides, hold the shortcut as the next tape search starts, then release it. Each press selects one side and starts playback from its beginning.

| Shortcut | 1 side | 2 sides | 3 or 4 sides |
|---|---|---|---|
| `GRAPH` | Rewind | Rewind the current side | Rewind the current side |
| `SHIFT` + `→` | No change | Flip to the other side | Next side |
| `SHIFT` + `←` | No change | Flip to the other side | Previous side |
| `RETURN` in [manual mode](#manual-tape-mode) | Resume | Resume or advance to Side 2 | Resume or advance to the next side |
| `CTRL+STOP` | Abort the read | Abort the read | Abort the read |

**The arrow shortcuts wrap in both directions.** From Side 1 of *The Way of the Tiger*, press `SHIFT` + `←` to jump to Side 4 for Samurai Sword Fighting. Press `SHIFT` + `→` at the next search to return to Side 1.

The screen flashes green for Side 1, red for Side 2, cyan for Side 3 and magenta for Side 4. After the last side, automatic playback returns to Side 2 on multi-sided tapes so the game can search level tapes again without rereading the master.

### Updating existing images

The tape controls are built into each `.SNP` image. Older images keep their original shortcuts even after you replace `SNAPCAS.COM`. In rebuilt images, use `GRAPH` alone to rewind the current side. The old `CODE` and `SHIFT` + `GRAPH` shortcuts are retired.

Run [snap](CLI.md#snap) for each game you want to update, then [sync](CLI.md#sync) once. For example, to update *Gauntlet*, substitute your machine name and card path in these commands.

```sh
./snapcas.py snap GAUNTLET phc28s-ram64k-carnivore2 --check
./snapcas.py sync phc28s-ram64k-carnivore2 /Volumes/MSX
```

For either edition of *The Way of the Tiger* (`THE-WAY1` or `THE-WAYA`), rebuilding also gives you access to all three fights.

## Finding later parts

Rebuild and sync your images after updating the catalogue. For *GOAL* (`GOAL-PAR`), continue through the instructions to load the match automatically. In *Mandragore* (`MANDRAGO`), use Side 2 for châteaux C0–C4 and Side 3 for C5–C9. Both faces of the first physical cassette contain the same program, so it occupies just one side in the image.

Some tapes have a separate starting program. Launch the corresponding image directly and keep any passwords from the earlier parts.

| Game | Image to launch |
|---|---|
| Budokan | `BUDOKAN` for the dojo, `BUDOKAN2` for the tournament |
| Sirwood | `SIRWOOD2` and `SIRWOOD3` for stages 2 and 3 |
| Toi Acid Game | `TOIACID3` and `TOIACID4` for stages 3 and 4 |
| Missing in the Okhotsk | `MISSING2`, `MISSING3` and `MISSING4` for scenes 2–4 |
| The Elves of Maroland | `THEELVE2` for part 2 with the password from part 1 |
| Échec | `ECHECEN2` for the English game and `ECHECFR2` for the French game. `ECHECEN` and `ECHECFR` open the libraries. |

## Manual tape mode

Add `/M` to pause whenever the game stops the motor or reaches the end of a side.

```text
SNAPCAS GAUNTLET /M
```

On the next tape read, press and release `RETURN` to resume (yellow flash). At a side boundary, `RETURN` advances to the next side if one is available. At the end of the last side, the tape stays stopped until you press `GRAPH` to replay it or use a [side shortcut](#tape-keys) to choose another side.

If a game asks you to rewind and press a key, press the game's key first, then use the tape shortcut. A few images cannot use manual mode. For those, `SNAPCAS` prints a notice and stays in automatic mode.

## Troubleshooting

If an image passed `--check` in `openMSX` but fails on your real MSX, check the table below:

| What you see | Cause | What to do |
|---|---|---|
| `made for another machine: its ROMs differ` | Image was built for a different MSX model or BIOS ROM. | Rebuild using the machine matching your exact model and ROMs. |
| `slot X page Y is not RAM` or `slot 0 is not expanded as at the capture` | Cartridge slot order or SX-2 slot-0 setting differs from the image's target machine. | Match your exact cartridge slots (for SX-2, see [SX-2 configurations](MACHINES.md#sx-2-configurations)). |
| `needs N free mapper segments, and DOS has M` | The game needs more free mapper RAM than your hardware has. | This game cannot fit in your current mapper; a larger mapper is required. |
| `made for another version of SNAPCAS.COM` | `SNAPCAS.COM` on your card is older than the `.SNP` image. | Run `./snapcas.py sync` or copy the current `bin/SNAPCAS.COM` to your card. |
| Tape shortcuts still behave as they did before the update | The card still has an older `.SNP` image. | [Rebuild the game and sync the card](#updating-existing-images). |
| Game waits indefinitely during a level load | Game expects a rewind, side flip, or manual tape start. | Use the tape keys above or launch with `/M`. |
| Game hangs, corrupts graphics, or reboots | Hardware difference or gameplay path not exercised by the 60-second check. | Note what appears on screen and what you pressed, and use the on-MSX debugging workflow in [AGENTS.md](../AGENTS.md). |
