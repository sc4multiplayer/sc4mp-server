"""Save pushes: what the launcher sends when a player saves a city, and the rules for claiming tiles."""

import json
import unittest

import harness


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


	def test_backups_are_recognised_after_upgrade(self):
		"""
		Guards against a neighbour copy of an older savegame of a city being taken as a new save, when `region.json` comes from an older server whose date subfile hashes don't match.
		"""

		x, y = 8, 8
		backup_directory = self.server.path / "Regions" / harness.DEFAULT_REGION / "_Backups" / f"{x}_{y}"
		database_path = self.server.path / "Regions" / harness.DEFAULT_REGION / "_Database" / "region.json"
		savegame_path = self.server.savegame_path(x, y)

		def make_older_server_files():

			# The city was saved since `reset.sc4` was made, so its simulation date is newer
			harness.make_savegame(backup_directory / "reset.sc4", savegame_path, date=2)

			# A backup that can't be read, which mustn't stop the server from starting
			(backup_directory / "20200101000000.sc4").write_bytes(b"not a savegame")

			# The tile as an older server left it: hashes that don't match its savegames, and its backups never hashed
			data = json.loads(database_path.read_text(encoding="utf-8"))
			data[f"{x}_{y}"]["date_subfile_hashes"] = ["0" * 32]
			data[f"{x}_{y}"].pop("backup_date_subfile_hashes_added", None)
			database_path.write_text(json.dumps(data), encoding="utf-8")

		self.server.restart(while_stopped=make_older_server_files)

		# The game rewrote `reset.sc4` as a neighbour of the city the player saved, without changing its simulation date
		neighbour_copy = harness.make_savegame(backup_directory / "reset.sc4", self.temporary_directory() / "city.sc4", date=None, city="Neighbour", mayor="Oscar")

		self.assertEqual(self.server.push("old-copy-player", [neighbour_copy]), "Unpause the game, then retry.")
		self.assertIsNone(self.server.tile(x, y)["owner"])


if __name__ == "__main__":
	unittest.main()
