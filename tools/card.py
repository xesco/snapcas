"""The copy of a machine's images to a card (docs/CLI.md, Sync a card).

The card holds SNAPCAS.COM in BIN/, and the images in SNAPCAS/, in a folder per
first letter, so that a folder never holds too many files for DOS: a game's
image in SNAPCAS/<letter>/<GAME>.SNP, and a compilation's program in
SNAPCAS/<letter>/<COLLECTION>/<GAME>.SNP, with the letter of the collection's
name. A name that starts with a digit has the letter 0-9. A custom game's image
is in SNAPCAS/CUSTOM/<GAME>.SNP, apart from the letters' folders.
"""
import errno
import os
import secrets

try:
    import fcntl
except ImportError:  # Windows
    fcntl = None

# The files of a game that go to the card: its image.
SUFFIXES = (".SNP",)

# The first bytes of an AppleDouble file. macOS keeps a file's extended
# attributes on a FAT card in such a file beside it, named ._ and the file's
# name, and DOS lists it as one more file.
APPLEDOUBLE = b"\x00\x05\x16\x07"


class CardError(Exception):
    """A destination or a set of images that cannot be synced."""


def letter(name):
    return "0-9" if name[0].isdigit() else name[0].upper()


def card_path(key, name):
    """The path on the card of a game's file, from its name below
    images/<machine>/, such as GAUNTLET, SUPERMSX/GOLF or custom/MYGAME, and the
    file's name."""
    parts = key.split("/")
    if parts[0] == "custom":
        return os.path.join("SNAPCAS", "CUSTOM", name)
    if len(parts) > 1:
        return os.path.join("SNAPCAS", letter(parts[0]), parts[0].upper(), name)
    return os.path.join("SNAPCAS", letter(name), name)


def card_files(images, snapcas_com, game=None):
    """The files to put on the card, as {path on the card: source}: SNAPCAS.COM
    and built images, optionally limited to one game's relative folder."""
    files = {os.path.join("BIN", "SNAPCAS.COM"): snapcas_com}
    for folder, dirs, names in sorted(os.walk(images)):
        dirs.sort()
        key = os.path.relpath(folder, images).replace(os.sep, "/")
        if game is not None and key.casefold() != game.casefold():
            continue
        for name in sorted(names):
            if key == "." or not name.upper().endswith(SUFFIXES):
                continue
            path = card_path(key, name.upper())
            if path in files:
                raise CardError(f"{files[path]} and {os.path.join(folder, name)} both go to {path}")
            files[path] = os.path.join(folder, name)
    if game is not None and len(files) == 1:
        raise CardError(f"{game}: no built image under {images}")
    return files


def check_destination(destination):
    """Stops for a destination that is not a folder, or that is the card's
    SNAPCAS or BIN folder in place of the card's top folder."""
    if not os.path.isdir(destination):
        raise CardError(f"{destination}: no such folder")
    if os.path.basename(os.path.normpath(destination)).upper() in ("SNAPCAS", "BIN"):
        raise CardError(f"{destination}: give the card's top folder, which holds SNAPCAS and BIN")


def read(path):
    with open(path, "rb") as f:
        return f.read()


def sidecar_path(path):
    return os.path.join(os.path.dirname(path), "._" + os.path.basename(path))


def remove_sidecar(path):
    """Removes the AppleDouble file that macOS wrote beside the file path, if
    there is one. A file of that name with other bytes stays."""
    sidecar = sidecar_path(path)
    try:
        with open(sidecar, "rb") as f:
            if f.read(len(APPLEDOUBLE)) != APPLEDOUBLE:
                return
        os.remove(sidecar)
    except OSError:
        pass


def temporary_file(target):
    """Reserve a fresh 8.3 name beside target. Leave even an orphaned
    AppleDouble file alone when choosing the name."""
    for _ in range(100):
        path = os.path.join(os.path.dirname(target), secrets.token_hex(4).upper() + ".$$$")
        if os.path.lexists(sidecar_path(path)):
            continue
        try:
            return open(path, "xb")
        except FileExistsError:
            continue
    raise CardError(f"{target}: cannot find a free temporary file name")


def write(target, data):
    """Flush and compare a temporary copy before replacing target. A failed
    write, flush or comparison leaves the previous file in place. On macOS
    F_FULLFSYNC also asks the drive to flush its own buffer."""
    temp = temporary_file(target)
    try:
        with temp as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
            if hasattr(fcntl, "F_FULLFSYNC"):
                try:
                    fcntl.fcntl(f.fileno(), fcntl.F_FULLFSYNC)
                except OSError as e:
                    # Some file systems support only the fsync above.
                    if e.errno not in (errno.EINVAL, errno.ENOTSUP, errno.EOPNOTSUPP, errno.ENOTTY, errno.ENOSYS):
                        raise
        if read(temp.name) != data:
            raise CardError(f"{target}: the temporary copy differs when read back")
        os.replace(temp.name, target)
    except BaseException:
        try:
            os.remove(temp.name)
        except OSError:
            pass
        raise
    finally:
        remove_sidecar(temp.name)
    remove_sidecar(target)


def sync(files, destination, log=print, on_image=None):
    """Copies each file that the destination lacks or holds with other bytes,
    reads each copy back and compares it, and returns the numbers of copied and
    unchanged files. on_image sees each source image and its bytes before
    the copy, including images already on the card."""
    copied = unchanged = 0
    for path, source in files.items():
        data = read(source)
        if on_image is not None and path.endswith(SUFFIXES):
            on_image(source, data)
        target = os.path.join(destination, path)
        if os.path.isfile(target) and read(target) == data:
            unchanged += 1
            continue
        os.makedirs(os.path.dirname(target), exist_ok=True)
        write(target, data)
        if read(target) != data:
            raise CardError(f"{target}: the copy differs from {source} when read back")
        log(f"copy      {target}, compared ok")
        copied += 1
    return copied, unchanged
