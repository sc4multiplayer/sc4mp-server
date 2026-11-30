"""Restoring backups (`--restore`): files are copied from the backup's data folder only."""

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import harness


class RestoreTest(unittest.TestCase):


	def setUp(self):

		self.server_path = harness.find_server_path()
		if self.server_path is None:
			self.skipTest("No server to test with. Put the sc4mp-server repository next to this one, or set SC4MP_SERVER_PATH to its folder.")

		# A server folder with one backed up file, and a file outside the backups
		directory = Path(tempfile.mkdtemp(prefix="sc4mp-test-"))
		self.addCleanup(shutil.rmtree, directory, ignore_errors=True)
		self.path = directory / "server"
		self.backups = self.path / "_Backups"
		(self.backups / "data").mkdir(parents=True)
		(self.backups / "data" / "0123abcd_5").write_text("hello", encoding="utf-8")
		(self.path / "secret_6").write_text("secret", encoding="utf-8")


	def restore(self, name, files):
		"""Writes a backup with this files entry, and restores it."""

		(self.backups / f"{name}.json").write_text(json.dumps({"files": files}), encoding="utf-8")

		subprocess.run(
			[sys.executable, "sc4mpserver.py", "-s", str(self.path), "-r", name],
			cwd=str(self.server_path), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, timeout=60
		)

		return self.backups / "restores" / name


	def test_restore(self):

		restores = self.restore("good", {"city.sc4": {"hashcode": "0123abcd", "size": 5}})

		self.assertEqual((restores / "city.sc4").read_text(encoding="utf-8"), "hello")


	def test_bad_entries(self):

		# A hashcode that leads out of the data folder
		restores = self.restore("outside", {"city.sc4": {"hashcode": "../../secret", "size": 6}})
		self.assertFalse((restores / "city.sc4").exists())

		# A size that isn't a number
		restores = self.restore("size", {"city.sc4": {"hashcode": "0123abcd", "size": "5"}})
		self.assertFalse((restores / "city.sc4").exists())

		# Nothing is copied if any entry is bad
		restores = self.restore("mixed", {
			"city.sc4": {"hashcode": "0123abcd", "size": 5},
			"other.sc4": {"hashcode": "../../secret", "size": 6},
		})
		self.assertFalse(restores.exists())


if __name__ == "__main__":
	unittest.main()
