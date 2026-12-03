"""Restoring backups (`--restore`): files are restored under `restores/<backup name>/`, also when the backup has absolute paths or paths with ".."."""

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import harness


class RestorePathsTest(unittest.TestCase):


	def setUp(self):

		self.server_path = harness.find_server_path()
		if self.server_path is None:
			self.skipTest("No server to test with. Put the sc4mp-server repository next to this one, or set SC4MP_SERVER_PATH to its folder.")

		# A server folder with one backed up file
		self.directory = Path(tempfile.mkdtemp(prefix="sc4mp-test-")).resolve()
		self.addCleanup(shutil.rmtree, self.directory, ignore_errors=True)
		self.path = self.directory / "server"
		self.backups = self.path / "_Backups"
		(self.backups / "data").mkdir(parents=True)
		(self.backups / "data" / "0123abcd_5").write_text("hello", encoding="utf-8")


	def restore(self, name, filenames):
		"""Writes a backup of the backed up file at these paths, and restores it with the server folder given as an absolute path. Returns the restore's folder and the server's output."""

		files = {}
		for filename in filenames:
			files[filename] = {"hashcode": "0123abcd", "size": 5}
		(self.backups / f"{name}.json").write_text(json.dumps({"files": files}), encoding="utf-8")

		output = subprocess.run(
			[sys.executable, "sc4mpserver.py", "-s", str(self.path), "-r", name],
			cwd=str(self.server_path), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, timeout=60
		).stdout.decode(errors="replace")

		return self.backups / "restores" / name, output


	def test_relative_path(self):

		# As before
		restores, output = self.restore("relative", [str(Path("_SC4MP", "Regions", "city.sc4"))])

		self.assertEqual((restores / "_SC4MP" / "Regions" / "city.sc4").read_text(encoding="utf-8"), "hello")


	def test_absolute_path_inside_server_folder(self):

		original = self.path / "Regions" / "city.sc4"
		restores, output = self.restore("inside", [str(original)])

		# Under the restore's folder by its path in the server folder, and not over the file itself
		self.assertEqual((restores / "Regions" / "city.sc4").read_text(encoding="utf-8"), "hello")
		self.assertFalse(original.exists())


	def test_absolute_path_outside_server_folder(self):

		outside = self.directory / "outside.txt"
		inside = self.path / "Regions" / "city.sc4"
		restores, output = self.restore("outside", [str(outside), str(inside)])

		# Skipped with an error, and the other files are still restored
		self.assertFalse(outside.exists())
		self.assertIn(f"[ERROR] Skipping \"{outside}\"", output)
		self.assertEqual((restores / "Regions" / "city.sc4").read_text(encoding="utf-8"), "hello")


	def test_relative_path_outside_restore_folder(self):

		outside = Path("..", "..", "..", "outside.txt")
		inside = Path("_SC4MP", "Regions", "city.sc4")
		restores, output = self.restore("dotdot", [str(outside), str(inside)])

		# Skipped with an error, and the other files are still restored
		self.assertFalse((self.directory / "outside.txt").exists())
		self.assertFalse((self.path / "outside.txt").exists())
		self.assertIn(f"[ERROR] Skipping \"{outside}\"", output)
		self.assertEqual((restores / "_SC4MP" / "Regions" / "city.sc4").read_text(encoding="utf-8"), "hello")


if __name__ == "__main__":
	unittest.main()
