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

Multi-load images contain the tapes needed during play. In automatic mode the reader advances through the sides in order. When a game asks you to rewind or change tapes, hold the shortcut as the game starts its next tape search, then release it. These keys work during tape reads only.

| Key | Action |
|---|---|
| `GRAPH` | Rewind Side 1 |
| `CODE` | Rewind Side 2, or Side 1 on a single-sided tape |
| `CTRL+STOP` | Abort the current read |

**Images with three or four sides** also support these shortcuts. Each press selects one side and rewinds it. The arrows wrap in both directions. For example, on Side 1 of *The Way of the Tiger*, Shift + ← jumps directly to Side 4 for Samurai Sword Fighting.

| Key | Action |
|---|---|
| `SHIFT` + `→` | Next side |
| `SHIFT` + `←` | Previous side |
| `SHIFT` + `GRAPH` | Rewind the current side |

The screen flashes green for Side 1, red for Side 2, cyan for Side 3 and magenta for Side 4. Automatic playback returns to Side 2 after the last side on a multi-sided tape, so the game can search level tapes again without rereading the master. Use `GRAPH` to return to the master.

Existing images keep their controls. Rebuild either edition of *The Way of the Tiger* (`THE-WAY1` or `THE-WAYA`) and sync the new image to access all three fights.

## Manual tape mode

Add `/M` to pause whenever the game stops the motor or reaches the end of a side.

```text
SNAPCAS GAUNTLET /M
```

On the next tape read, press `RETURN` to resume (yellow flash) or advance to the next side. At the end of the last side, select a side to replay. All the shortcuts above work while the tape is waiting. A side selection starts playback from the beginning of that side.

If a game asks you to rewind and press a key, press the game's key first, then use the tape shortcut. A few images cannot use manual mode. For those, `SNAPCAS` prints a notice and stays in automatic mode.

## Troubleshooting

If an image passed `--check` in `openMSX` but fails on your real MSX, check the table below:

| What you see | Cause | What to do |
|---|---|---|
| `made for another machine: its ROMs differ` | Image was built for a different MSX model or BIOS ROM. | Rebuild using the machine matching your exact model and ROMs. |
| `slot X page Y is not RAM` or `slot 0 is not expanded as at the capture` | Cartridge slot order or SX-2 slot-0 setting differs from the image's target machine. | Match your exact cartridge slots (for SX-2, see [SX-2 configurations](MACHINES.md#sx-2-configurations)). |
| `needs N free mapper segments, and DOS has M` | The game needs more free mapper RAM than your hardware has. | This game cannot fit in your current mapper; a larger mapper is required. |
| `made for another version of SNAPCAS.COM` | `SNAPCAS.COM` on your card is older than the `.SNP` image. | Run `./snapcas.py sync` or copy the current `bin/SNAPCAS.COM` to your card. |
| Game waits indefinitely during a level load | Game expects a rewind, side flip, or manual tape start. | Use the tape keys above or launch with `/M`. |
| Game hangs, corrupts graphics, or reboots | Hardware difference or gameplay path not exercised by the 60-second check. | Note what appears on screen and what you pressed, and use the on-MSX debugging workflow in [AGENTS.md](../AGENTS.md). |
