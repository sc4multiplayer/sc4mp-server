"""The region view images of savegames (the pictures of each city in the region view, which the API also shows), checked at startup and on pushes, where wrong ones are replaced (#297)."""

import shutil
import unittest

import harness


class RegionViewImageTest(harness.ServerTestCase):
	"""Each test uses its own players and tiles of the default region."""


	def savegame(self, x, y, images, **values):
		"""Makes a savegame of the large city at a tile, with the given region view images."""

		path = self.temporary_directory() / "city.sc4"
		return harness.make_savegame(self.server.savegame_path(x, y), path, images=images, **values)


	def split(self, path):
		"""The region view images of a savegame, and its other subfiles (see `harness.read_subfiles`)."""

		images = {}
		rest = {}
		for key, data in harness.read_subfiles(path).items():
			if key[0] == harness.REGION_VIEW_IMAGE_SUBFILE:
				images[key] = data
			else:
				rest[key] = data
		return images, rest


	def test_default_savegames_have_valid_images(self):

		# Checked at startup, real savegames saved by SC4
		entries = [entry for entry in self.server.region_database().values() if entry is not None]
		self.assertTrue(entries)
		for entry in entries:
			self.assertIs(entry["image_valid"], True, entry["filename"])
		self.assertNotIn("look wrong", self.server.log())


	def test_push_with_valid_images(self):

		savegame = self.savegame(0, 4, [harness.png(514, 281)] * 4, city="Pictureville")

		self.assertEqual(self.server.push("image-alice", [savegame]), "ok")
		self.assertIs(self.server.tile(0, 4)["image_valid"], True)


	def test_push_with_wrong_images_gets_the_previous_ones(self):
		"""Guards against a city being shown with a wrong picture, or losing the rest of its savegame over one."""

		cases = [
			("a capture of a dialog", 4, [harness.png(258, 784)] * 4, "they're 258x784, but a city of size 4 needs them 514 wide and 277 to 789 high"),
			("too tall", 8, [harness.png(514, 790)] * 4, "they're 514x790"),
			("different sizes", 12, [harness.png(514, 281)] * 3 + [harness.png(514, 282)], "they aren't all the same size"),
			("not a PNG", 16, [b"GIF89a" + bytes(30)] * 4, "an image isn't a PNG"),
			("none", 20, [], "it has none"),
		]
		for name, x, images, problem in cases:
			with self.subTest(name):

				# The city saved with images that look right, then again with wrong ones
				good = self.savegame(x, 4, [harness.png(514, 300 + x)] * 4, city=f"City {x}")
				self.assertEqual(self.server.push(f"image-bob-{x}", [good]), "ok")
				bad = self.savegame(x, 4, images, city=f"City {x}", date=2)
				self.assertEqual(self.server.push(f"image-bob-{x}", [bad]), "ok")

				# The player keeps the city they pushed, with the images of their previous save
				stored_images, stored_rest = self.split(self.server.savegame_path(x, 4))
				self.assertEqual(stored_images, self.split(good)[0])
				self.assertEqual(stored_rest, self.split(bad)[1])
				self.assertIs(self.server.tile(x, 4)["image_valid"], True)
				self.assertIn(f"The region view images of {x}_4 in \"{harness.DEFAULT_REGION}\" look wrong: {problem}", self.server.log())
				self.assertIn(f"replaced the region view images of {x}_4 with the ones of", self.server.log())


	def test_push_with_wrong_images_and_no_backup_gets_the_empty_tiles_ones(self):
		"""Guards against a city's first save keeping a wrong picture when the server has the tile's own."""

		bad = self.savegame(0, 8, [harness.png(258, 784)] * 4, city="Snapshotville")
		self.assertEqual(self.server.push("image-carol", [bad]), "ok")

		reset = self.server.path / "Regions" / harness.DEFAULT_REGION / "_Backups" / "0_8" / "reset.sc4"
		stored_images, stored_rest = self.split(self.server.savegame_path(0, 8))
		self.assertEqual(stored_images, self.split(reset)[0])
		self.assertEqual(stored_rest, self.split(bad)[1])
		self.assertIs(self.server.tile(0, 8)["image_valid"], True)
		self.assertIn("replaced the region view images of 0_8 with the ones of \"reset.sc4\"", self.server.log())


class StartupImageTest(unittest.TestCase):


	def start_server_with_wrong_images(self):
		"""Starts a server whose regions are the default ones, with one savegame's images replaced by a capture of a dialog, and returns it."""

		if harness.find_server_path() is None:
			self.skipTest("No server to test with.")

		server = harness.ServerProcess()
		self.addCleanup(server.cleanup)
		regions_path = server.path / "Regions"
		shutil.unpack_archive(str(server.code_path / "resources" / "Regions.zip"), str(regions_path))
		template = sorted((regions_path / harness.DEFAULT_REGION).glob("*.sc4"))[0]
		harness.make_savegame(template, template, images=[harness.png(258, 784)] * 4)
		server.start()
		return server


	def test_savegame_with_wrong_images_is_flagged_at_startup(self):

		server = self.start_server_with_wrong_images()

		entries = [entry for entry in server.region_database().values() if entry is not None]
		flagged = [entry["filename"] for entry in entries if entry["image_valid"] is False]
		self.assertEqual(len(flagged), 1, flagged)
		self.assertIn("look wrong: they're 258x784", server.log())


	def test_push_with_nothing_to_replace_wrong_images_with_is_flagged(self):
		"""Guards against a push being refused or changed when no backup, not even the tile's `reset.sc4`, has images that look right."""

		server = self.start_server_with_wrong_images()
		coords = [coords for coords, entry in server.region_database().items() if entry is not None and entry["image_valid"] is False][0]
		x, y = [int(value) for value in coords.split("_")]

		bad = harness.make_savegame(server.savegame_path(x, y), server.path / "bad.sc4", images=[harness.png(258, 784)] * 4, city="Dialogville", date=2)
		self.assertEqual(server.push("image-dave", [bad]), "ok")

		self.assertEqual(harness.md5(server.savegame_path(x, y)), harness.md5(bad))
		self.assertIs(server.tile(x, y)["image_valid"], False)
		self.assertIn(f"No backup of {coords} in \"{harness.DEFAULT_REGION}\", nor its reset.sc4, has region view images that look right", server.log())


if __name__ == "__main__":
	unittest.main()
