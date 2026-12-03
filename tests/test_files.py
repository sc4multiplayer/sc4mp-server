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

		# The savegame backups stay on the server, and so does the placeholder file next to the regions
		expected_files = harness.files_on_disk(self.server.path / "Regions", skip=["_Backups"])
		expected_files = {entry for entry in expected_files if "/" in entry[2]}

		savegames = [relpath for _, _, relpath in expected_files if relpath.endswith(".sc4")]
		self.assertTrue(savegames, "The server has no default savegames to test with.")
		self.check_files("regions", expected_files)


class RegionFilesTest(harness.ServerTestCase):


	def test_only_region_files(self):

		regions = self.server.path / "Regions"
		region = regions / harness.DEFAULT_REGION

		# Files a host may leave in the regions folder
		stray_files = [
			regions / "readme.txt",
			region / "readme.txt",
			region / "Thumbs.db",
			region / "Old cities" / "city.sc4",
			regions / "Downloads" / "plugin.dat",
		]
		for path in stray_files:
			path.parent.mkdir(parents=True, exist_ok=True)
			path.write_text("not for players", encoding="utf-8")

		# Saving a city exports the regions again
		savegame = harness.make_savegame(self.server.savegame_path(0, 0), self.temporary_directory() / "city.sc4", city="Exportville")
		self.assertEqual(self.server.push("export-user", [savegame]), "ok")
		def exported():
			with self.server.connect() as s:
				regions_table = s.regions_table()
			if harness.md5(savegame) in [entry[0] for entry in regions_table]:
				return regions_table
		regions_table = harness.wait_for(exported)
		self.assertTrue(regions_table, "The regions weren't exported again after the save.")

		relpaths = {entry[2] for entry in regions_table}

		# What the launcher uses
		for name in ("region.ini", "config.bmp", "_Database/region.json", self.server.tile(0, 0)["filename"]):
			self.assertIn(f"{harness.DEFAULT_REGION}/{name}", relpaths)

		# But nothing else
		for path in stray_files:
			self.assertNotIn(path.relative_to(regions).as_posix(), relpaths)
		self.assertNotIn("___PUT YOUR REGIONS HERE___", relpaths)

		# Each skipped file is logged
		self.assertIn(f"Not sending \"{region / 'readme.txt'}\"", self.server.log())


if __name__ == "__main__":
	unittest.main()
