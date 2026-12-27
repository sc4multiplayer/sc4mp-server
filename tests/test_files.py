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


class FileTableUpdatesTest(harness.ServerTestCase):

	server_config = {
		"PERFORMANCE": {
			"filetable_update_interval": 1,	# so the test doesn't wait ten minutes for the file table to be updated
		},
	}


	def test_plugin_changed_without_changing_size(self):
		"""Guards against a plugin replaced by one of the same size keeping its old md5, so launchers retry downloading it forever."""

		plugins_path = self.server.path / "Plugins"
		path = next(path for path in sorted(plugins_path.rglob("*")) if path.is_file() and path.stat().st_size > 0)
		data = bytearray(path.read_bytes())
		data[-1] ^= 0xFF
		path.write_bytes(bytes(data))
		expected_files = harness.files_on_disk(plugins_path)

		def file_table_updated():
			with self.server.connect() as s:
				return {tuple(entry) for entry in s.file_table("plugins")} == expected_files

		self.assertTrue(harness.wait_for(file_table_updated, timeout=10), "The file table still has the old md5 of the changed plugin.")


if __name__ == "__main__":
	unittest.main()
