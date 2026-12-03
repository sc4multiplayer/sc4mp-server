"""Abandoned cities: with `mark_abandoned_cities`, their savegames are sent to players with "(abandoned)" as the mayor name."""

import contextlib
import io
import unittest

import harness
from core.dbpf import SC4Savegame


def mayor_name(data, directory):
	"""Returns the mayor name in a savegame's region view subfile."""

	path = directory / "download.sc4"
	path.write_bytes(data)
	with contextlib.redirect_stdout(io.StringIO()):	# reading a savegame prints a line
		with SC4Savegame(str(path), error_callback=None) as savegame:
			return savegame.get_SC4ReadRegionalCity()["mayorName"]


class AbandonedTest(harness.ServerTestCase):

	# Claims expire right away, so every claimed city is abandoned
	server_config = {
		"RULES": {
			"claim_duration": 0,
			"mark_abandoned_cities": True,
		},
	}


	def savegame(self, x, y, **values):

		path = self.temporary_directory() / "city.sc4"
		return harness.make_savegame(self.server.savegame_path(x, y), path, date=2, **values)


	def download(self, x, y):
		"""Downloads a tile's savegame like the launcher does, and returns it."""

		relpath = f"{harness.DEFAULT_REGION}/{self.server.tile(x, y)['filename']}"
		with self.server.connect() as s:
			entries = [entry for entry in s.regions_table() if entry[2] == relpath]
		self.assertEqual(len(entries), 1)
		with self.server.connect() as s:
			for _, _, _, chunks in s.regions_data(entries):
				return b"".join(chunks)


	def test_abandoned_city_is_marked(self):

		savegame = self.savegame(0, 0, city="Ghost Town", mayor="Alice")
		self.assertEqual(self.server.push("abandoned-alice", [savegame]), "ok")

		data = self.download(0, 0)
		self.assertEqual(mayor_name(data, self.temporary_directory()), "(abandoned)")

		# Only in the copy sent to players
		tile = self.server.tile(0, 0)
		self.assertEqual(tile["mayor_name"], "Alice")
		self.assertEqual(harness.md5(self.server.savegame_path(0, 0)), harness.md5(savegame))

		# And the next export, after another city is saved, sends the same copy
		self.assertEqual(self.server.push("abandoned-carol", [self.savegame(12, 0, city="Elsewhere", mayor="Carol")]), "ok")
		self.assertEqual(self.download(0, 0), data)


	def test_empty_tile_isnt_marked(self):

		data = self.download(4, 4)
		self.assertEqual(mayor_name(data, self.temporary_directory()), "")


	def test_placeholder_isnt_a_mayor_name(self):

		# eg. a player took over an abandoned city without the SC4MP DLL, which sets their own name
		savegame = self.savegame(8, 0, city="Ghost Town", mayor="(abandoned)")
		self.assertEqual(self.server.push("abandoned-bob", [savegame]), "ok")

		# Then they set their name, which is recorded after it
		savegame = harness.make_savegame(savegame, self.temporary_directory() / "renamed.sc4", date=3, mayor="Bob")
		self.assertEqual(self.server.push("abandoned-bob", [savegame]), "ok")

		def mayors():
			user = self.server.json("_Database", "users.json").get(harness.hash_user_id("abandoned-bob")) or {}
			if "Bob" in user.get("mayors", []):
				return user["mayors"]
		self.assertEqual(harness.wait_for(mayors), ["Bob"])


class NotMarkedTest(harness.ServerTestCase):

	server_config = {
		"RULES": {
			"claim_duration": 0,
		},
	}


	def test_off_by_default(self):

		path = self.temporary_directory() / "city.sc4"
		savegame = harness.make_savegame(self.server.savegame_path(0, 0), path, date=2, city="Ghost Town", mayor="Alice")
		self.assertEqual(self.server.push("unmarked-alice", [savegame]), "ok")

		with self.server.connect() as s:
			regions_table = s.regions_table()
		self.assertIn([harness.md5(savegame), savegame.stat().st_size, f"{harness.DEFAULT_REGION}/{self.server.tile(0, 0)['filename']}"], regions_table)


if __name__ == "__main__":
	unittest.main()
