"""The region view images of savegames (the pictures of each city in the region view, which the API also shows), checked on pushes and at startup (#297)."""

import shutil
import unittest

import harness


class RegionViewImageTest(harness.ServerTestCase):
	"""Each test uses its own players and tiles of the default region."""


	def savegame(self, x, y, images, **values):
		"""Makes a savegame of the large city at a tile, with the given region view images."""

		path = self.temporary_directory() / "city.sc4"
		return harness.make_savegame(self.server.savegame_path(x, y), path, images=images, **values)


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


	def test_push_with_wrong_images_is_accepted_but_flagged(self):

		cases = [
			("a capture of a dialog", 4, [harness.png(258, 784)] * 4, "they're 258x784, but a city of size 4 needs them 514 wide and 277 to 789 high"),
			("too tall", 8, [harness.png(514, 790)] * 4, "they're 514x790"),
			("different sizes", 12, [harness.png(514, 281)] * 3 + [harness.png(514, 282)], "they aren't all the same size"),
			("not a PNG", 16, [b"GIF89a" + bytes(30)] * 4, "an image isn't a PNG"),
			("none", 20, [], "it has none"),
		]
		for name, x, images, problem in cases:
			with self.subTest(name):

				# The player keeps their city
				savegame = self.savegame(x, 4, images, city=f"City {x}")
				self.assertEqual(self.server.push(f"image-bob-{x}", [savegame]), "ok")
				tile = self.server.tile(x, 4)
				self.assertEqual(tile["city_name"], f"City {x}")

				# But the images are flagged, and why is logged
				self.assertIs(tile["image_valid"], False)
				self.assertIn(problem, self.server.log())


class StartupImageTest(unittest.TestCase):


	def test_savegame_with_wrong_images_is_flagged_at_startup(self):

		if harness.find_server_path() is None:
			self.skipTest("No server to test with.")

		# A server whose regions are the default ones, with one savegame's images replaced by a capture of a dialog
		server = harness.ServerProcess()
		self.addCleanup(server.cleanup)
		regions_path = server.path / "Regions"
		shutil.unpack_archive(str(server.code_path / "resources" / "Regions.zip"), str(regions_path))
		template = sorted((regions_path / harness.DEFAULT_REGION).glob("*.sc4"))[0]
		harness.make_savegame(template, template, images=[harness.png(258, 784)] * 4)
		server.start()

		entries = [entry for entry in server.region_database().values() if entry is not None]
		flagged = [entry["filename"] for entry in entries if entry["image_valid"] is False]
		self.assertEqual(len(flagged), 1, flagged)
		self.assertIn("look wrong: they're 258x784", server.log())


if __name__ == "__main__":
	unittest.main()
