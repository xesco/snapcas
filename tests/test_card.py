"""snapcas.py sync, which copies a machine's images and SNAPCAS.COM to a card
(docs/CLI.md, Sync a card, and docs/BUILD.md, step 26). The tests make the
images and the card in folders of their own. Pure tier."""
import errno
import os
from pathlib import Path
import unittest
from unittest import mock

import support
import card


def write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)


class Sync(unittest.TestCase):
    def setUp(self):
        self.top = support.temp(self)
        self.images = os.path.join(self.top, "images")
        self.com = os.path.join(self.top, "SNAPCAS.COM")
        self.card = os.path.join(self.top, "card")
        os.makedirs(self.card)
        write(self.com, b"restorer")
        for key, name in (("GAUNTLET", "GAUNTLET.SNP"), ("SUPERMSX/GOLF", "GOLF.SNP"),
                          ("custom/MYGAME", "MYGAME.SNP"), ("1942", "1942.SNP")):
            write(os.path.join(self.images, key, name), key.encode())

    def test_each_file_goes_to_its_letters_folder(self):
        self.assertEqual(sorted(card.card_files(self.images, self.com)), sorted([
            os.path.join("BIN", "SNAPCAS.COM"),
            os.path.join("SNAPCAS", "G", "GAUNTLET.SNP"),
            os.path.join("SNAPCAS", "S", "SUPERMSX", "GOLF.SNP"),
            os.path.join("SNAPCAS", "CUSTOM", "MYGAME.SNP"),
            os.path.join("SNAPCAS", "0-9", "1942.SNP")]))

    def test_a_second_sync_copies_only_what_changed_and_deletes_nothing(self):
        files = card.card_files(self.images, self.com)
        self.assertEqual(card.sync(files, self.card, log=lambda text: None), (5, 0))
        write(os.path.join(self.images, "GAUNTLET", "GAUNTLET.SNP"), b"a new build")
        write(os.path.join(self.card, "SNAPCAS", "Z", "ZANAC.SNP"), b"the user's own")
        self.assertEqual(card.sync(card.card_files(self.images, self.com), self.card, log=lambda text: None), (1, 4))
        with open(os.path.join(self.card, "SNAPCAS", "G", "GAUNTLET.SNP"), "rb") as f:
            self.assertEqual(f.read(), b"a new build")
        self.assertTrue(os.path.isfile(os.path.join(self.card, "SNAPCAS", "Z", "ZANAC.SNP")))

    def test_the_sidecar_that_macos_writes_beside_a_copy_goes(self):
        # macOS keeps a file's extended attributes on a FAT card in ._<name>,
        # an AppleDouble file, which DOS lists as one more file.
        sidecar = os.path.join(self.card, "SNAPCAS", "G", "._GAUNTLET.SNP")
        other = os.path.join(self.card, "SNAPCAS", "Z", "._ZANAC.SNP")
        own = os.path.join(self.card, "SNAPCAS", "0-9", "._1942.SNP")
        write(sidecar, card.APPLEDOUBLE + bytes(4092))
        write(other, card.APPLEDOUBLE + bytes(4092))
        write(own, b"the user's own file of that name")
        card.sync(card.card_files(self.images, self.com), self.card, log=lambda text: None)
        self.assertFalse(os.path.exists(sidecar))
        # A sidecar of a file that sync did not copy stays, and so does a file
        # of that name that is no AppleDouble file.
        self.assertTrue(os.path.isfile(other))
        self.assertTrue(os.path.isfile(own))

    def test_a_copy_that_fails_leaves_no_file_under_its_name(self):
        files = card.card_files(self.images, self.com)
        with mock.patch.object(card.os, "fsync", side_effect=OSError(28, "No space left on device")):
            with self.assertRaises(OSError):
                card.sync(files, self.card, log=lambda text: None)
        self.assertEqual([name for _, _, names in os.walk(self.card) for name in names], [])
        # The next sync copies every file, and leaves no temporary file.
        self.assertEqual(card.sync(files, self.card, log=lambda text: None), (5, 0))
        self.assertFalse(any(name.endswith(".$$$") for _, _, names in os.walk(self.card) for name in names))

    def test_existing_temporary_names_and_their_sidecars_survive_sync(self):
        names = ("BIN/SNAPCAS.$$$", "SNAPCAS/G/GAUNTLET.$$$", "SNAPCAS/G/._GAUNTLET.$$$")
        for name in names:
            write(os.path.join(self.card, name), card.APPLEDOUBLE + b"mine")
        files = card.card_files(self.images, self.com)
        self.assertEqual(card.sync(files, self.card, log=lambda text: None), (5, 0))
        for name in names:
            self.assertEqual((Path(self.card) / name).read_bytes(), card.APPLEDOUBLE + b"mine")

    def test_a_colliding_temporary_name_is_retried_without_claiming_its_sidecar(self):
        folder = Path(self.card)
        (folder / "AAAAAAAA.$$$").write_bytes(b"another file")
        (folder / "._BBBBBBBB.$$$").write_bytes(card.APPLEDOUBLE + b"unrelated")
        target = folder / "GAME.SNP"
        with mock.patch("secrets.token_hex", side_effect=["aaaaaaaa", "bbbbbbbb", "cccccccc"]), \
                mock.patch.object(card.os, "replace", wraps=os.replace) as replace:
            card.write(target, b"new")
        temp, dest = replace.call_args.args
        self.assertEqual(Path(temp), folder / "CCCCCCCC.$$$")
        self.assertEqual(Path(dest), target)
        self.assertEqual(target.read_bytes(), b"new")
        self.assertEqual((folder / "AAAAAAAA.$$$").read_bytes(), b"another file")
        self.assertEqual((folder / "._BBBBBBBB.$$$").read_bytes(), card.APPLEDOUBLE + b"unrelated")
        self.assertFalse(Path(temp).exists())

    def test_running_out_of_temporary_names_preserves_the_originals(self):
        folder = Path(self.card)
        originals = {"GAME.SNP": b"old image", "AAAAAAAA.$$$": b"busy"}
        for name, data in originals.items():
            (folder / name).write_bytes(data)
        with mock.patch("secrets.token_hex", return_value="aaaaaaaa"), self.assertRaises(card.CardError):
            card.write(folder / "GAME.SNP", b"new")
        self.assertEqual({p.name: p.read_bytes() for p in folder.iterdir()}, originals)

    def test_failed_or_interrupted_replacements_preserve_every_existing_file(self):
        folder = Path(self.card)
        originals = {"GAME.SNP": b"old image", "GAME.$$$": b"another file",
                     "._GAME.SNP": card.APPLEDOUBLE + b"old", "._GAME.$$$": card.APPLEDOUBLE + b"other"}
        for name, data in originals.items():
            (folder / name).write_bytes(data)
        for operation, error in (("fsync", OSError(errno.ENOSPC, "full")), ("fsync", KeyboardInterrupt()),
                                 ("replace", OSError(errno.EIO, "write failed"))):
            with self.subTest(operation=operation, error=error), \
                    mock.patch.object(card.os, operation, side_effect=error):
                with self.assertRaises(type(error)):
                    card.write(folder / "GAME.SNP", b"new image")
                self.assertEqual({p.name: p.read_bytes() for p in folder.iterdir()}, originals)

    def test_a_bad_temporary_copy_does_not_replace_a_good_image(self):
        target = Path(self.card) / "GAME.SNP"
        target.write_bytes(b"good")
        with mock.patch.object(card, "read", return_value=b"damaged"), self.assertRaises(card.CardError):
            card.write(target, b"new")
        self.assertEqual(target.read_bytes(), b"good")
        self.assertEqual(list(target.parent.iterdir()), [target])

    def test_only_unsupported_full_syncs_fall_back_to_fsync(self):
        target = Path(self.card) / "GAME.SNP"
        target.write_bytes(b"old")
        with mock.patch.object(card, "fcntl") as control:
            control.fcntl.side_effect = OSError(errno.EIO, "write failed")
            with self.assertRaises(OSError):
                card.write(target, b"new")
            self.assertEqual(target.read_bytes(), b"old")
            self.assertEqual(list(target.parent.iterdir()), [target])
            control.fcntl.side_effect = OSError(errno.EINVAL, "unsupported")
            card.write(target, b"new")
        self.assertEqual(target.read_bytes(), b"new")

    def test_the_cards_snapcas_or_bin_folder_is_refused(self):
        for name in ("SNAPCAS", "bin"):
            with self.subTest(name=name):
                os.makedirs(os.path.join(self.card, name), exist_ok=True)
                with self.assertRaisesRegex(card.CardError, "give the card's top folder"):
                    card.check_destination(os.path.join(self.card, name))

    def test_two_images_for_one_place_stop_the_sync(self):
        write(os.path.join(self.images, "GAUNTLE2", "GAUNTLET.SNP"), b"another")
        with self.assertRaisesRegex(card.CardError, "both go to"):
            card.card_files(self.images, self.com)


if __name__ == "__main__":
    unittest.main()
