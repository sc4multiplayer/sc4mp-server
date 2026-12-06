"""Save pushes: what the launcher sends when a player saves a city, and the rules for claiming tiles."""

import json
import struct
import unittest

import harness
from core.networking import RefusedException


class SaveTestCase(harness.ServerTestCase):
	"""A server to push savegames to. Each test uses its own players and tiles of the default region, so they don't affect each other."""


	def savegame(self, x, y, date=1, **values):
		"""Makes a savegame of a city at a tile, from the server's savegame of that tile."""

		path = self.temporary_directory() / "city.sc4"
		return harness.make_savegame(self.server.savegame_path(x, y), path, date=date, **values)


class SaveTest(SaveTestCase):


	def test_push_claims_tile(self):

		savegame = self.savegame(0, 0, city="Llamaville", mayor="Alice")

		self.assertEqual(self.server.push("alice", [savegame]), "ok")

		tile = self.server.tile(0, 0)
		self.assertEqual(tile["owner"], harness.hash_user_id("alice"))
		self.assertEqual(tile["city_name"], "Llamaville")
		self.assertEqual(tile["mayor_name"], "Alice")
		self.assertEqual(harness.md5(self.server.savegame_path(0, 0)), harness.md5(savegame))

		# And the other players get it the next time they join or refresh
		with self.server.connect() as s:
			regions_table = s.regions_table()
		entry = [harness.md5(savegame), savegame.stat().st_size, f"{harness.DEFAULT_REGION}/{tile['filename']}"]
		self.assertIn(entry, regions_table)


	def test_push_is_announced(self):

		listener = self.server.subscribe("announce-listener")
		self.addCleanup(listener.close)

		savegame = self.savegame(4, 0, city="Newtown", mayor="Bob")
		self.assertEqual(self.server.push("announce-bob", [savegame]), "ok")

		# So the other launchers download the city
		event = listener.wait_for("save", coords=[4, 0])
		self.assertEqual(event["region"], harness.DEFAULT_REGION)
		self.assertEqual(event["filename"], self.server.tile(4, 0)["filename"])

		# And for the chat
		event = listener.wait_for("city_founded", city="Newtown")
		self.assertEqual(event["name"], "Bob")


	def test_owner_can_save_again(self):

		self.assertEqual(self.server.push("carol", [self.savegame(8, 0, city="Carolton", mayor="Carol")]), "ok")

		savegame = self.savegame(8, 0, date=2, city="Carolton", mayor="Carol")
		self.assertEqual(self.server.push("carol", [savegame]), "ok")

		self.assertEqual(self.server.tile(8, 0)["hashcode"], harness.md5(savegame))


	def test_claimed_tile_is_refused(self):

		first = self.savegame(12, 0, city="Daveburg", mayor="Dave")
		self.assertEqual(self.server.push("dave", [first]), "ok")

		second = self.savegame(12, 0, date=2, city="Mine now", mayor="Erin")
		self.assertEqual(self.server.push("erin", [second]), "City already claimed.")

		tile = self.server.tile(12, 0)
		self.assertEqual(tile["owner"], harness.hash_user_id("dave"))
		self.assertEqual(tile["hashcode"], harness.md5(first))


	def test_claim_limit(self):

		# One city per region for each player by default
		self.assertEqual(self.server.info["max_region_claims"], 1)

		self.assertEqual(self.server.push("frank", [self.savegame(16, 0, city="First", mayor="Frank")]), "ok")
		self.assertEqual(self.server.push("frank", [self.savegame(20, 0, city="Second", mayor="Frank")]), "Claim limit reached in this region.")

		self.assertIsNone(self.server.tile(20, 0)["owner"])


	def test_unchanged_city_is_refused(self):

		# The game also rewrites the neighbours of the city the player saves, without changing their simulation date
		savegame = self.savegame(4, 4, date=None, city="Neighbour", mayor="Heidi")

		self.assertEqual(self.server.push("heidi", [savegame]), "Unpause the game, then retry.")

		self.assertIsNone(self.server.tile(4, 4)["owner"])


	def test_empty_city_is_refused(self):

		# A tile the player only looked at, without establishing a city
		savegame = self.savegame(0, 4, mode=0)

		self.assertEqual(self.server.push("grace", [savegame]), "You must establish a city before claiming a tile.")

		self.assertIsNone(self.server.tile(0, 4)["owner"])


	def test_locked_tile_is_refused(self):
		"""Guards against players claiming a tile the host locked in the region database."""

		# Hosts lock a tile by setting "locked" on its entry, and the server reads the region database again for each push
		path = self.server.path / "Regions" / harness.DEFAULT_REGION / "_Database" / "region.json"
		database = self.server.region_database()
		database["8_4"]["locked"] = True
		path.write_text(json.dumps(database), encoding="utf-8")

		self.assertNotEqual(self.server.push("locked-out", [self.savegame(8, 4, city="Forbidden", mayor="Lena")]), "ok")

		self.assertIsNone(self.server.tile(8, 4)["owner"])


	def test_city_outside_the_region_is_refused(self):
		"""Guards against a city placed outside the region's map (`config.bmp`), where the region has no tiles for it."""

		# The region is 24 tiles wide, so this city is just past its east edge
		path = self.temporary_directory() / "city.sc4"
		savegame = harness.make_savegame(self.server.savegame_path(20, 4), path, x=24, city="Atlantis", mayor="Max")

		self.assertNotEqual(self.server.push("out-of-bounds", [savegame]), "ok")

		self.assertNotIn("24_4", self.server.region_database())


	def test_city_of_another_size_is_refused(self):
		"""Guards against a city of another size than its tile's, which would overlap its neighbours or leave a gap between them."""

		# A city 2 tiles wide on a tile for one 4 tiles wide. Its size is after the version and the location in the region view
		def two_tiles_wide(region_view):
			return region_view[:12] + struct.pack("<LL", 2, 2) + region_view[20:]

		savegame = self.savegame(12, 4, city="Smallville", mayor="Nora", edit=two_tiles_wide)

		self.assertNotEqual(self.server.push("small-mayor", [savegame]), "ok")

		self.assertIsNone(self.server.tile(12, 4)["owner"])


	def test_too_many_files_are_refused(self):
		"""Guards against a push of more savegames than SC4 writes when a city is saved, which the server would receive and open all at once."""

		# The saved city, with copies of a neighbour that would otherwise be dropped (they don't border each other) and the city taken
		city = self.savegame(16, 4, city="Crowdville", mayor="Olga")
		neighbour = self.savegame(20, 4, date=None)

		self.assertNotEqual(self.server.push("crowd-mayor", [city] + [neighbour] * 17), "ok")

		self.assertIsNone(self.server.tile(16, 4)["owner"])


	def test_file_too_large_is_refused(self):
		"""Guards against a player filling the server's disk with a huge savegame, which would otherwise be stored like any other."""

		# A savegame the server would take, made just over the limit of 500 MB with zeros after its end, which aren't read
		savegame = self.savegame(0, 8, city="Bigtown", mayor="Paul")
		with open(savegame, "r+b") as file:
			file.truncate(500_000_001)

		self.assertNotEqual(self.server.push("big-mayor", [savegame]), "ok")

		self.assertIsNone(self.server.tile(0, 8)["owner"])


	def test_outdated_launcher_is_refused(self):
		"""Guards against a launcher of an older minor version than the server's, which may not send what the server reads, saving cities."""

		major, minor, patch = (int(part) for part in self.server.version.split("."))

		with self.server.connect("outdated-launcher") as s:
			s.set_headers(version=f"{major}.{minor - 1}.{patch}")
			with self.assertRaises(RefusedException):
				s.save()


class MultiCityPushTest(SaveTestCase):
	"""Pushes of several savegames at once, which older launchers make when SC4 also rewrites the neighbours of the city the player saved."""


	def test_only_the_saved_city_is_taken(self):
		"""Guards against a neighbour SC4 rewrote being claimed or stored with the saved city, or the push being refused."""

		# SC4 rewrites a neighbour without changing its simulation date
		city = self.savegame(4, 4, city="Middleton", mayor="Quinn")
		neighbour = self.savegame(0, 4, date=None)

		self.assertEqual(self.server.push("multi-mayor", [neighbour, city]), "ok")

		self.assertEqual(self.server.tile(4, 4)["owner"], harness.hash_user_id("multi-mayor"))
		self.assertIsNone(self.server.tile(0, 4)["owner"])
		self.assertNotEqual(self.server.tile(0, 4)["hashcode"], harness.md5(neighbour))


	def test_cities_that_dont_border_each_other_are_refused(self):
		"""Guards against a push of cities SC4 can't have saved together, since it only rewrites the neighbours of the city it saves."""

		# The other city is unchanged, so without the check that they border each other, the check of the dates would take the first one
		city = self.savegame(12, 12, city="Island", mayor="Rita")
		other = self.savegame(20, 20, date=None)

		self.assertNotEqual(self.server.push("island-mayor", [city, other]), "ok")

		self.assertIsNone(self.server.tile(12, 12)["owner"])


class ExpiringClaimTest(SaveTestCase):

	# Claims expire as soon as they're made
	server_config = {
		"RULES": {
			"claim_duration": 0,
		},
	}


	def test_expired_claim_can_be_taken(self):
		"""Guards against a claim older than `claim_duration` days keeping other players off the tile."""

		self.assertEqual(self.server.push("old-mayor", [self.savegame(0, 0, city="Old Town", mayor="Ivan")]), "ok")

		savegame = self.savegame(0, 0, date=2, city="New Town", mayor="Judy")
		self.assertEqual(self.server.push("new-mayor", [savegame]), "ok")

		tile = self.server.tile(0, 0)
		self.assertEqual(tile["owner"], harness.hash_user_id("new-mayor"))
		self.assertEqual(tile["hashcode"], harness.md5(savegame))


class PermanentClaimTest(SaveTestCase):

	server_config = {
		"RULES": {
			"claim_duration": None,
		},
	}


	def test_claim_never_expires(self):
		"""Guards against an empty `claim_duration` (`None`), which means claims never expire, letting other players take a claimed tile."""

		self.assertIsNone(self.server.info["claim_duration"])

		first = self.savegame(0, 0, city="Forever", mayor="Kate")
		self.assertEqual(self.server.push("permanent-mayor", [first]), "ok")

		second = self.savegame(0, 0, date=2, city="Mine now", mayor="Leo")
		self.assertEqual(self.server.push("would-be-mayor", [second]), "City already claimed.")

		self.assertEqual(self.server.tile(0, 0)["owner"], harness.hash_user_id("permanent-mayor"))


class GodmodeClaimTest(SaveTestCase):

	server_config = {
		"RULES": {
			"godmode_filter": False,
		},
	}


	def test_empty_tile_can_be_claimed(self):
		"""Guards against `godmode_filter = False` still refusing tiles where the player hasn't established a city."""

		savegame = self.savegame(0, 0, mode=0)

		self.assertEqual(self.server.push("godmode-player", [savegame]), "ok")

		self.assertEqual(self.server.tile(0, 0)["owner"], harness.hash_user_id("godmode-player"))


class UnlimitedClaimsTest(SaveTestCase):

	server_config = {
		"RULES": {
			"max_region_claims": None,
		},
	}


	def test_no_claim_limit(self):
		"""Guards against an empty `max_region_claims` (`None`), which means no limit, limiting how many cities a player can claim in a region."""

		self.assertIsNone(self.server.info["max_region_claims"])

		for x in [0, 4, 8]:
			self.assertEqual(self.server.push("land-baron", [self.savegame(x, 0, city=f"City {x}", mayor="Mallory")]), "ok")
			self.assertEqual(self.server.tile(x, 0)["owner"], harness.hash_user_id("land-baron"))


class BrokenDatabaseTest(harness.ServerTestCase):

	new_server_for_each_test = True	# the test breaks the region database


	def test_push_refused_when_region_database_is_broken(self):
		"""
		A region database that can't be read refuses pushes, instead of being replaced by one with only the pushed city.
		"""

		path = self.temporary_directory() / "city.sc4"
		savegame = harness.make_savegame(self.server.savegame_path(0, 0), path, date=1)
		database = self.server.path / "Regions" / harness.DEFAULT_REGION / "_Database" / "region.json"
		broken = database.read_text(encoding="utf-8")[:-10]
		database.write_text(broken, encoding="utf-8")

		self.assertNotEqual(self.server.push("ivan", [savegame]), "ok")
		self.assertEqual(database.read_text(encoding="utf-8"), broken)


class DateSubfileHashesTest(harness.ServerTestCase):


	def test_only_recent_hashes_are_kept(self):
		"""
		A tile keeps the date subfile hashes of its recent saves, not one for every save it ever had, so `region.json` doesn't grow with every autosave.
		"""

		import sc4mpserver
		from core.dbpf import SC4Savegame

		path = harness.make_savegame(self.server.savegame_path(0, 4), self.temporary_directory() / "city.sc4", city="Hashville", mayor="Alice", date=7)
		entry = {"owner": None, "date_subfile_hashes": [f"{i:032x}" for i in range(sc4mpserver.SC4MP_DATE_SUBFILE_HASHES + 100)]}
		with SC4Savegame(path, error_callback=print) as savegame:
			savegame.get_SC4ReadRegionalCity()
			sc4mpserver.set_savegame_data(entry, savegame)

		hashes = entry["date_subfile_hashes"]
		self.assertEqual(len(hashes), sc4mpserver.SC4MP_DATE_SUBFILE_HASHES)
		self.assertEqual(hashes[0], f"{101:032x}")	# the oldest ones went
		self.assertNotIn(hashes[-1], [f"{i:032x}" for i in range(sc4mpserver.SC4MP_DATE_SUBFILE_HASHES + 100)])	# the new save's is last


if __name__ == "__main__":
	unittest.main()
