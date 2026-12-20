"""The download of a game's tape files from its url line (docs/CLI.md,
Download, and docs/BUILD.md, step 23). The tests replace the network with zips
that they make, so they run offline. Pure tier."""
import hashlib
import http.client
import io
import os
import unittest
import zipfile
from unittest import mock

import support
import download
import gamefile

SIDE1 = b"side 1's tape"
SIDE2 = b"side 2's tape"


def zipped(**members):
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as z:
        for name, content in members.items():
            z.writestr(name, content)
    return data.getvalue()


class Download(unittest.TestCase):
    def setUp(self):
        self.zips = {"https://example.org/a.zip": zipped(**{"Game (Side A).cas": SIDE1, "Other.cas": b"other"}),
                     "https://example.org/b.zip": zipped(**{"Game (Side B).cas": SIDE2})}
        self.fetched = []
        self.real_fetch = download.fetch
        patch = mock.patch.object(download, "fetch", lambda url: self.fetched.append(url) or self.zips[url])
        patch.start()
        self.addCleanup(patch.stop)
        self.folder = support.temp(self)
        self.tapes = support.temp(self)

    def game(self, lines):
        return gamefile.read_game(support.game_folder(self.folder, lines))

    def two_sides(self):
        return self.game(f"cas GAME.CAS\nside2 GAMEB.CAS\nsha1 {hashlib.sha1(SIDE1).hexdigest()} "
                         f"{hashlib.sha1(SIDE2).hexdigest()}\n"
                         "url https://example.org/a.zip https://example.org/b.zip\n")

    def read(self, name):
        with open(os.path.join(self.tapes, name), "rb") as f:
            return f.read()

    def test_four_downloads_follow_the_game_files_order(self):
        contents = [SIDE1, SIDE2, b"third", b"fourth"]
        for name, data in zip("cd", contents[2:]):
            self.zips[f"https://example.org/{name}.zip"] = zipped(tape=data)
        urls = list(self.zips)
        digests = " ".join(hashlib.sha1(data).hexdigest() for data in contents)
        game = self.game("cas A.CAS\nside2 B.CAS\nside3 C.CAS\nside4 D.CAS\n"
                         f"sha1 {digests}\nurl {' '.join(urls)}\n")
        download.tapes(game, self.tapes, log=lambda text: None)
        self.assertEqual(self.fetched, urls)
        self.assertEqual([self.read(name) for name in game.sources], contents)

    def test_each_side_is_found_by_its_sha1_and_saved_under_the_game_files_name(self):
        download.tapes(self.two_sides(), self.tapes, log=lambda text: None)
        self.assertEqual(self.read("GAME.CAS"), SIDE1)
        self.assertEqual(self.read("GAMEB.CAS"), SIDE2)

    def test_each_side_prints_the_zip_it_downloads_and_the_file_it_copies(self):
        lines = []
        download.tapes(self.two_sides(), self.tapes, log=lines.append)
        self.assertEqual(lines, ["download  a.zip from example.org",
                                 f"copy      Game (Side A).cas to {os.path.join(self.tapes, 'GAME.CAS')}, sha1 ok",
                                 "download  b.zip from example.org",
                                 f"copy      Game (Side B).cas to {os.path.join(self.tapes, 'GAMEB.CAS')}, sha1 ok"])

    def test_a_tape_already_in_the_folder_is_not_downloaded_again(self):
        game = self.two_sides()
        download.tapes(game, self.tapes, log=lambda text: None)
        self.fetched.clear()
        download.tapes(game, self.tapes, log=lambda text: None)
        self.assertEqual(self.fetched, [])

    def test_a_tape_in_the_folder_with_another_sha1_stops_and_is_kept(self):
        with open(os.path.join(self.tapes, "GAME.CAS"), "wb") as f:
            f.write(b"the user's own dump")
        with self.assertRaisesRegex(download.DownloadError, "Move it away"):
            download.tapes(self.two_sides(), self.tapes, log=lambda text: None)
        self.assertEqual(self.read("GAME.CAS"), b"the user's own dump")

    def test_a_zip_without_the_sha1_stops_and_writes_nothing(self):
        game = self.game(f"cas GAME.CAS\nsha1 {hashlib.sha1(b'missing').hexdigest()}\n"
                         "url https://example.org/a.zip\n")
        with self.assertRaisesRegex(download.DownloadError, "the zip holds no file whose SHA-1 is"):
            download.tapes(game, self.tapes, log=lambda text: None)
        self.assertEqual(os.listdir(self.tapes), [])

    def test_a_download_cut_in_its_body_is_a_download_error(self):
        cut = http.client.IncompleteRead(b"PK", 1000)
        with mock.patch.object(download.urllib.request, "urlopen", side_effect=cut):
            with self.assertRaisesRegex(download.DownloadError, "https://x/a.zip: IncompleteRead"):
                self.real_fetch("https://x/a.zip")

    def test_a_game_file_without_a_url_line_names_the_file_to_put_in_the_folder(self):
        game = self.game(f"cas GAME.CAS\nsha1 {hashlib.sha1(SIDE1).hexdigest()}\n")
        with self.assertRaisesRegex(download.DownloadError, "has no url line. Put the file whose SHA-1 is"):
            download.tapes(game, self.tapes, log=lambda text: None)

    def test_temp_files_are_cleaned_up_on_write_failure(self):
        import argparse
        import fetch
        import firmware
        import msx

        folder = support.temp(self)
        target = os.path.join(folder, "out.bin")
        with mock.patch("os.replace", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                fetch.save(target, b"abc")
            with self.assertRaises(OSError):
                firmware.atomic_write(target, b"abc")
        self.assertEqual(os.listdir(folder), [])
        rom = os.path.join(folder, "big.rom")
        with open(rom, "wb") as f:
            f.write(bytes(firmware.MFR_FLASH_SIZE - firmware.MFR_NEXTOR_OFFSET + 1))
        with self.assertRaises(SystemExit):
            firmware.build_mfr_flash(argparse.Namespace(rom=rom, sha1="0" * 40, out=target))
        disk = os.path.join(folder, "disk.dsk")
        with open(disk + ".txt", "w") as f:
            f.write("leftover")
        with mock.patch.object(msx, "run", side_effect=msx.MachineError("boom")):
            with self.assertRaises(msx.DiskError):
                msx.make_disk(disk, [])
        self.assertFalse(os.path.exists(disk + ".txt"))

    def test_download_tapes_cleans_up_tmp_on_replace_failure(self):
        game = self.two_sides()
        with mock.patch("os.replace", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                download.tapes(game, self.tapes, log=lambda text: None)
        self.assertEqual(os.listdir(self.tapes), [])


if __name__ == "__main__":
    unittest.main()
