"""The plugins and regions the server lists and sends are the files in its folder."""

import hashlib
import unittest

import harness


class FilesTest(harness.ServerTestCase):


	def check_files(self, target, expected_files):
		"""Checks that the file table of the plugins or the regions lists `expected_files`, and that downloading them gives those files."""

		with self.server.connect() as s:
			file_table = s.file_table(target)

		self.assertEqual({tuple(entry) for entry in file_table}, expected_files)

		# Download everything, like the launcher does when the player joins for the first time
		downloaded = set()
		with self.server.connect() as s:
			for checksum, size, relpath, chunks in s.file_table_data(target, file_table):
				data = b"".join(chunks)
				downloaded.add((hashlib.md5(data).hexdigest(), len(data), relpath))

		self.assertEqual(downloaded, expected_files)


	def test_plugins(self):

		expected_files = harness.files_on_disk(self.server.path / "Plugins")

		self.assertTrue(expected_files, "The server has no default plugins to test with.")
		self.check_files("plugins", expected_files)


	def test_regions(self):

		# The savegame backups stay on the server
		expected_files = harness.files_on_disk(self.server.path / "Regions", skip=["_Backups"])

		savegames = [relpath for _, _, relpath in expected_files if relpath.endswith(".sc4")]
		self.assertTrue(savegames, "The server has no default savegames to test with.")
		self.check_files("regions", expected_files)


class BackgroundTest(harness.ServerTestCase):


	def test_jpeg_background(self):
		"""Guards against a host's `background.jpg` not being sent, or being sent instead of their `background.png`."""

		(self.server.path / "background.jpg").write_bytes(b"jpeg data")

		with self.server.connect() as s:
			self.assertEqual(s.loading_background(), b"jpeg data")

		(self.server.path / "background.png").write_bytes(b"png data")

		with self.server.connect() as s:
			self.assertEqual(s.loading_background(), b"png data")


if __name__ == "__main__":
	unittest.main()
