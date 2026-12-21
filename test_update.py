import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from build_usb import archive
from update import FILES, ROOT, update, verified_files


class UpdateTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.files = {n: (ROOT / n).read_bytes() for n in FILES}
        self.payload = archive(self.files)
        self.manifest = {"format": 1, "version": self.files["VERSION"].decode().strip(),
                         "sha256": hashlib.sha256(self.payload).hexdigest()}
        self.old = {"ui_probe.py": b"earlier", "check-usb.bat": b"launcher", "update.py": b"old updater"}
        for name, data in self.old.items():
            (self.root / name).write_bytes(data)

    def fetch(self, name):
        return {"latest.json": json.dumps(self.manifest).encode(),
                "Golden-Fish-Update.zip": self.payload}[name]

    def test_upgrade_preserves_local_data(self):
        for path in ("output/usb/history.txt", "input/cars.png", "platform-tools/adb.exe", "runtime/python.exe"):
            f = self.root / path
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_bytes(b"local")
        update(self.root, self.fetch)
        for name, data in self.files.items():
            self.assertEqual((self.root / name).read_bytes(), data)
        for path in ("output/usb/history.txt", "input/cars.png", "platform-tools/adb.exe", "runtime/python.exe"):
            self.assertEqual((self.root / path).read_bytes(), b"local")
        update(self.root, self.fetch)
        backup, = (self.root / "update-backups").iterdir()
        self.assertEqual((backup / "ui_probe.py").read_bytes(), b"earlier")

    def test_corruption_and_unexpected_paths(self):
        with self.assertRaises(ValueError):
            verified_files(self.payload + b"x", self.manifest)
        for name in ("../example", "output/usb/seen.txt", "runtime/python.exe"):
            data = archive({**self.files, name: b"no"})
            with self.assertRaises(ValueError):
                verified_files(data, dict(self.manifest, sha256=hashlib.sha256(data).hexdigest()))

    def test_refuse_older_release(self):
        (self.root / "VERSION").write_text("999.0.0")
        with self.assertRaises(ValueError):
            update(self.root, self.fetch)
        self.assertEqual((self.root / "ui_probe.py").read_bytes(), b"earlier")

    def test_rollback(self):
        replace = os.replace
        def simulate_lock(src, dst):
            if dst.name == "listings.py":
                raise PermissionError("locked")
            replace(src, dst)
        with patch("update.os.replace", side_effect=simulate_lock), self.assertRaises(PermissionError):
            update(self.root, self.fetch)
        for name, data in self.old.items():
            self.assertEqual((self.root / name).read_bytes(), data)
        self.assertFalse((self.root / "usb_pages.py").exists())
        self.assertFalse((self.root / "VERSION").exists())

    def test_published_packages_match_source(self):
        dist = ROOT / "downloads"
        files = verified_files((dist / "Golden-Fish-Update.zip").read_bytes(),
                               json.loads((dist / "latest.json").read_bytes()))
        with ZipFile(dist / "Golden-Fish-USB-Windows.zip") as full, ZipFile(dist / "Golden-Fish-Updater.zip") as upgrade:
            self.assertEqual(set(upgrade.namelist()), {"update.py", "update.bat"})
            self.assertIsNone(full.testzip())
            for name in FILES:
                self.assertEqual(full.read("Golden-Fish-USB/" + name), files[name])
                self.assertEqual(files[name].decode("utf-8-sig").replace("\r\n", "\n"),
                                 (ROOT / name).read_text(encoding="utf-8"))
            for name in upgrade.namelist():
                self.assertEqual(upgrade.read(name), files[name])
