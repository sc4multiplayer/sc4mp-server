"""Admin tools: who can use them, and what unclaiming, resetting, locking and unlocking cities, and banning players do."""

import json
import unittest

import harness
from core.networking import COMMAND_TOKEN, RefusedException

ADMIN = "test-admin"	# the user ID the admin's launcher sends (the server knows them by its hash)
OTHER_ADMIN = "other-admin"


class AdminTestCase(harness.ServerTestCase):
	"""A server with two admins, made admins by the host in `users.json`. Each test uses its own players and tiles of the default region, so they don't affect each other."""

	server_files = {
		"_Database/users.json": json.dumps({harness.hash_user_id(ADMIN): {"admin": True}, harness.hash_user_id(OTHER_ADMIN): {"admin": True}}),
	}


	def admin(self, action, user_id=ADMIN, password=None, **headers):
		"""Sends an admin request like the launcher does, as the admin unless `user_id` is someone else's."""

		with self.server.connect(user_id, password) as s:
			return s.admin(action, **headers)


	def tile_action(self, action, x, y, **options):

		return self.admin(action, region=harness.DEFAULT_REGION, coords=[x, y], **options)


	def savegame(self, x, y, date=1, **values):
		"""Makes a savegame of a city at a tile, from the server's savegame of that tile."""

		path = self.temporary_directory() / "city.sc4"
		return harness.make_savegame(self.server.savegame_path(x, y), path, date=date, **values)


	def reset_savegame(self, x, y):
		"""The savegame the tile had when the server first ran, which a reset puts back."""

		return self.server.path / "Regions" / harness.DEFAULT_REGION / "_Backups" / f"{x}_{y}" / "reset.sc4"


	def download(self, relpath):
		"""Downloads a file of the regions like the launcher does, eg. after a `save` event."""

		with self.server.connect() as s:
			entries = [entry for entry in s.regions_table() if entry[2] == relpath]
		self.assertEqual(len(entries), 1, f"{relpath} isn't in the regions table.")

		data = b""
		with self.server.connect() as s:
			for _, _, _, chunks in s.regions_data(entries):
				for chunk in chunks:
					data += chunk
		return data


	def downloaded_tile(self, x, y):
		"""The tile's entry in the region database players download."""

		return json.loads(self.download(f"{harness.DEFAULT_REGION}/_Database/region.json"))[f"{x}_{y}"]


	def assert_refused(self, message, action, **headers):

		with self.assertRaises(RefusedException) as refusal:
			self.admin(action, **headers)
		self.assertEqual(str(refusal.exception), message)


	def assert_can_log_in(self, user_id):

		with self.server.connect(user_id) as s:
			self.assertEqual(len(s.token(user_id)), 32)


	def assert_banned(self, user_id):

		with self.server.connect(user_id) as s:
			with self.assertRaises(RefusedException) as refusal:
				s.token(user_id)
		self.assertEqual(str(refusal.exception), "You are banned from this server.")


class AccessTest(AdminTestCase):


	def test_login_says_who_is_an_admin(self):
		"""Guards against launchers not being told the player is an admin, or older launchers not getting their token."""

		with self.server.connect(ADMIN) as s:
			self.assertIs(s.request(COMMAND_TOKEN, user_id=ADMIN)["admin"], True)
		with self.server.connect("not-an-admin") as s:
			self.assertIs(s.request(COMMAND_TOKEN, user_id="not-an-admin")["admin"], False)

		# Older launchers only read the token
		self.assert_can_log_in(ADMIN)

		# And the host can find their user ID in the log
		self.assertIn(f"logged in as {harness.hash_user_id(ADMIN)} (admin)", self.server.log())


	def test_non_admin_is_refused(self):
		"""Guards against players who aren't admins changing cities or banning players."""

		owner = "access-owner"
		self.assertEqual(self.server.push(owner, [self.savegame(0, 0, city="Kept", mayor="Kim")]), "ok")
		region_database = self.server.region_database()

		tile = {"region": harness.DEFAULT_REGION, "coords": [0, 0]}
		requests = [("unclaim", tile), ("reset", tile), ("lock", tile), ("unlock", tile), ("ban", {"target": harness.hash_user_id(owner), "level": "reset"}), ("unban", {"target": harness.hash_user_id(owner)})]
		for action, headers in requests:
			with self.subTest(action=action):
				self.assert_refused("You're not an admin on this server.", action, user_id="not-an-admin", **headers)

		self.assertEqual(self.server.region_database(), region_database)
		self.assert_can_log_in(owner)
		self.assertIn(f"Refused admin action 'unclaim' from {harness.hash_user_id('not-an-admin')}", self.server.log())


	def test_invalid_requests_are_refused(self):
		"""Guards against an admin request naming something outside the regions, a tile without a city, an unknown player, or banning the admin themselves or another admin."""

		owner = "invalid-owner"
		self.assertEqual(self.server.push(owner, [self.savegame(4, 0, city="Safe", mayor="Ivy")]), "ok")
		region_database = self.server.region_database()

		requests = [
			("Invalid admin action.", "fly", {}),
			("Invalid region.", "unclaim", {"region": "Nowhere", "coords": [4, 0]}),
			("Invalid region.", "unclaim", {"region": f"../Regions/{harness.DEFAULT_REGION}", "coords": [4, 0]}),
			("Invalid region.", "unclaim", {"region": "___PUT YOUR REGIONS HERE___", "coords": [4, 0]}),	# a file
			("Invalid city location.", "unclaim", {"region": harness.DEFAULT_REGION, "coords": "4_0"}),
			("Invalid city location.", "unclaim", {"region": harness.DEFAULT_REGION, "coords": [4]}),
			(f"There's no city at 5_1 in \"{harness.DEFAULT_REGION}\".", "unclaim", {"region": harness.DEFAULT_REGION, "coords": [5, 1]}),	# inside the city at 4_0
			(f"There's no city at 100_0 in \"{harness.DEFAULT_REGION}\".", "reset", {"region": harness.DEFAULT_REGION, "coords": [100, 0]}),
			("Unknown player.", "ban", {"target": "0" * 32, "level": "ban"}),
			("You can't ban yourself.", "ban", {"target": harness.hash_user_id(ADMIN), "level": "ban"}),
			("You can't ban another admin.", "ban", {"target": harness.hash_user_id(OTHER_ADMIN), "level": "ban"}),
			("Unknown player.", "unban", {"target": "0" * 32}),
			("Invalid ban level.", "ban", {"target": harness.hash_user_id(owner), "level": "forever"}),
		]
		for message, action, headers in requests:
			with self.subTest(action=action, headers=headers):
				self.assert_refused(message, action, **headers)

		self.assertEqual(self.server.region_database(), region_database)
		self.assert_can_log_in(owner)
		self.assert_can_log_in(ADMIN)
		self.assert_can_log_in(OTHER_ADMIN)


class GuestTest(AdminTestCase):

	PASSWORD = "llama"

	server_config = {
		"SECURITY": {
			"password_enabled": True,
			"password": PASSWORD,
		},
	}


	def test_guest_is_refused(self):
		"""Guards against a guest, who doesn't have the password, using an admin's user ID."""

		# The launcher sends an empty password for players who join as guests
		with self.assertRaises(RefusedException) as refusal:
			self.tile_action("lock", 0, 0, password="")
		self.assertEqual(str(refusal.exception), "Incorrect password.")
		self.assertIs(self.server.tile(0, 0)["locked"], False)

		# With the password, it's the admin
		self.assertTrue(self.tile_action("lock", 0, 0, password=self.PASSWORD))
		self.assertIs(self.server.tile(0, 0)["locked"], True)


class TileTest(AdminTestCase):


	def test_unclaim(self):
		"""Guards against an unclaimed city keeping its owner, losing its savegame, or other players not getting the change."""

		owner = "unclaim-owner"
		savegame = self.savegame(0, 0, city="Unclaimed", mayor="Uma")
		self.assertEqual(self.server.push(owner, [savegame]), "ok")
		self.assertEqual(self.downloaded_tile(0, 0)["owner"], harness.hash_user_id(owner))	# so the push is exported before the unclaim
		listener = self.server.subscribe("unclaim-listener")
		self.addCleanup(listener.close)

		self.assertTrue(self.tile_action("unclaim", 0, 0))

		tile = self.server.tile(0, 0)
		self.assertIsNone(tile["owner"])
		self.assertEqual(tile["city_name"], "Unclaimed")
		self.assertEqual(harness.md5(self.server.savegame_path(0, 0)), harness.md5(savegame))
		self.assertIn(f"Admin {harness.hash_user_id(ADMIN)} unclaimed 0_0 in \"{harness.DEFAULT_REGION}\" from {harness.hash_user_id(owner)}.", self.server.log())

		# Other players get it
		listener.wait_for("save", coords=[0, 0])
		self.assertIsNone(self.downloaded_tile(0, 0)["owner"])

		# And anyone can take it over
		self.assertEqual(self.server.push("unclaim-newcomer", [self.savegame(0, 0, date=2, city="Mine now", mayor="Nia")]), "ok")


	def test_reset(self):
		"""Guards against a reset city keeping its savegame or owner, losing the savegame it had, or other players not getting the change."""

		owner = "reset-owner"
		savegame = self.savegame(4, 0, city="Doomed", mayor="Dora")
		self.assertEqual(self.server.push(owner, [savegame], base_hashcodes=[None]), "ok")	# a newer launcher, which can be sent its own city
		backup_directory = self.server.path / "Regions" / harness.DEFAULT_REGION / "_Backups" / "4_0"
		backups = list(backup_directory.iterdir())

		owner_listener = self.server.subscribe(owner)
		self.addCleanup(owner_listener.close)
		listener = self.server.subscribe("reset-listener")
		self.addCleanup(listener.close)

		self.assertTrue(self.tile_action("reset", 4, 0))

		reset = harness.md5(self.reset_savegame(4, 0))
		tile = self.server.tile(4, 0)
		self.assertIsNone(tile["owner"])
		self.assertEqual(tile["hashcode"], reset)
		self.assertEqual(harness.md5(self.server.savegame_path(4, 0)), reset)
		self.assertIn(f"Admin {harness.hash_user_id(ADMIN)} reset 4_0", self.server.log())

		# One savegame on the tile, so the game doesn't show two cities there
		region_path = self.server.path / "Regions" / harness.DEFAULT_REGION
		self.assertEqual([path.name for path in region_path.glob("(004-000)*.sc4")], [tile["filename"]])

		# The savegame it replaced is a new backup, so the reset can be undone
		new_backups = [path for path in backup_directory.iterdir() if path not in backups]
		self.assertEqual([harness.md5(path) for path in new_backups], [harness.md5(savegame)])

		# Players get it, its mayor too, and download the reset savegame
		for subscription in (owner_listener, listener):
			self.assertEqual(subscription.wait_for("save", coords=[4, 0])["filename"], tile["filename"])
		downloaded = self.temporary_directory() / "download.sc4"
		downloaded.write_bytes(self.download(f"{harness.DEFAULT_REGION}/{tile['filename']}"))
		self.assertEqual(harness.md5(downloaded), reset)


	def test_reset_not_sent_to_mayor_with_older_launcher(self):
		"""Guards against an older launcher replacing the savegame of a city its game may have open."""

		owner = "older-owner"
		self.assertEqual(self.server.push(owner, [self.savegame(8, 0, city="Old", mayor="Olga")]), "ok")	# an older launcher, which sends no base md5s
		owner_listener = self.server.subscribe(owner)
		self.addCleanup(owner_listener.close)
		listener = self.server.subscribe("older-listener")
		self.addCleanup(listener.close)

		self.assertTrue(self.tile_action("reset", 8, 0))

		listener.wait_for("save", coords=[8, 0])

		# Events arrive in order, so a chat message sent after the reset shows the mayor wasn't sent it
		self.server.chat("older-listener", "after the reset")
		owner_listener.wait_for("chat", message="after the reset")
		self.assertEqual([event for event in owner_listener.events if event.get("event") == "save"], [])


	def test_lock_and_unlock(self):
		"""Guards against a locked city still being saved, an unlocked one not, or other players not getting the change."""

		owner = "lock-owner"
		self.assertEqual(self.server.push(owner, [self.savegame(12, 0, city="Locked", mayor="Lou")]), "ok")
		listener = self.server.subscribe("lock-listener")
		self.addCleanup(listener.close)

		self.assertTrue(self.tile_action("lock", 12, 0))

		tile = self.server.tile(12, 0)
		self.assertIs(tile["locked"], True)
		self.assertEqual(tile["owner"], harness.hash_user_id(owner))
		listener.wait_for("save", coords=[12, 0])
		self.assertIs(self.downloaded_tile(12, 0)["locked"], True)
		self.assertEqual(self.server.push(owner, [self.savegame(12, 0, date=2, city="Locked", mayor="Lou")]), "Tile is locked.")

		self.assertTrue(self.tile_action("unlock", 12, 0))

		self.assertIs(self.server.tile(12, 0)["locked"], False)
		self.assertEqual(self.server.push(owner, [self.savegame(12, 0, date=3, city="Locked", mayor="Lou")]), "ok")


class BanTest(AdminTestCase):


	def ban(self, user_id, level):

		return self.admin("ban", target=harness.hash_user_id(user_id), level=level)


	def test_ban(self):
		"""Guards against a banned player still logging in or chatting, their cities being taken from them, or the ban keeping out others on their IP address."""

		player = "banned-player"
		self.assertEqual(self.server.push(player, [self.savegame(0, 0, city="Stays", mayor="Bea")]), "ok")

		self.assertTrue(self.ban(player, "ban"))

		self.assert_banned(player)
		with self.assertRaises(RefusedException):
			self.server.chat(player, "hello")
		self.assertEqual(self.server.tile(0, 0)["owner"], harness.hash_user_id(player))
		self.assert_can_log_in("banned-players-neighbour")
		self.assertTrue(harness.wait_for(lambda: self.server.json("_Database", "users.json")[harness.hash_user_id(player)].get("ban") is True))
		self.assertIn(f"Admin {harness.hash_user_id(ADMIN)} banned {harness.hash_user_id(player)}.", self.server.log())


	def test_ban_and_unclaim(self):
		"""Guards against a player banned with their cities unclaimed keeping them, or their cities losing their savegames."""

		player = "unclaimed-player"
		savegame = self.savegame(4, 0, city="Ownerless", mayor="Ula")
		self.assertEqual(self.server.push(player, [savegame]), "ok")
		listener = self.server.subscribe("unclaimed-listener")
		self.addCleanup(listener.close)

		self.assertTrue(self.ban(player, "unclaim"))

		self.assert_banned(player)
		tile = self.server.tile(4, 0)
		self.assertIsNone(tile["owner"])
		self.assertEqual(harness.md5(self.server.savegame_path(4, 0)), harness.md5(savegame))
		listener.wait_for("save", coords=[4, 0])


	def test_ban_and_reset(self):
		"""Guards against a player banned with their cities reset keeping them as they built them."""

		player = "reset-player"
		self.assertEqual(self.server.push(player, [self.savegame(8, 0, city="Griefed", mayor="Gil")]), "ok")
		listener = self.server.subscribe("reset-player-listener")
		self.addCleanup(listener.close)

		self.assertTrue(self.ban(player, "reset"))

		self.assert_banned(player)
		tile = self.server.tile(8, 0)
		self.assertIsNone(tile["owner"])
		self.assertEqual(tile["hashcode"], harness.md5(self.reset_savegame(8, 0)))
		listener.wait_for("save", coords=[8, 0])


	def test_push_received_during_ban_is_refused(self):
		"""Guards against a push the player started before the ban claiming back a city the ban reset."""

		player = "pushing-player"
		self.assertEqual(self.server.push(player, [self.savegame(12, 0, city="Griefed", mayor="Gus")]), "ok")
		savegame = self.savegame(12, 0, date=2, city="Griefed", mayor="Gus")

		with self.server.connect(player) as s:
			s.save()	# logged in before the ban
			s.send_json([harness.DEFAULT_REGION, [savegame.stat().st_size]])
			self.assertTrue(self.ban(player, "reset"))
			s.sendall(savegame.read_bytes())
			self.assertEqual(s.save_result(), "You are banned from this server.")

		tile = self.server.tile(12, 0)
		self.assertIsNone(tile["owner"])
		self.assertEqual(tile["hashcode"], harness.md5(self.reset_savegame(12, 0)))


class IpBanTest(AdminTestCase):

	# Players who logged in before: one from another IP address, and one from the admin's (every player in the tests connects from this computer)
	server_files = {
		"_Database/users.json": json.dumps({
			harness.hash_user_id(ADMIN): {"admin": True},
			harness.hash_user_id("far-player"): {"clients": ["203.0.113.7"]},
			harness.hash_user_id("housemate"): {"clients": [harness.HOST]},
		}),
	}


	def test_ip_ban(self):
		"""Guards against an IP ban leaving out the addresses the player used, or banning the admin's own."""

		self.assertTrue(self.admin("ban", target=harness.hash_user_id("far-player"), level="ip"))

		def clients():
			return self.server.json("_Database", "clients.json")

		self.assertTrue(harness.wait_for(lambda: clients().get("203.0.113.7", {}).get("ban") is True))
		self.assertFalse(clients()[harness.HOST].get("ban"))
		self.assert_banned("far-player")
		self.assert_can_log_in(ADMIN)


	def test_ip_ban_of_shared_address_is_refused(self):
		"""Guards against an admin banning their own IP address, and so themselves."""

		self.assert_refused("That player has used your IP address, so an IP ban would ban you too.", "ban", target=harness.hash_user_id("housemate"), level="ip")

		self.assert_can_log_in("housemate")
		self.assert_can_log_in(ADMIN)


class UnbanTest(AdminTestCase):

	# Players who logged in from other IP addresses before (two of them from the same one), and an address the host banned by hand
	server_files = {
		"_Database/users.json": json.dumps({
			harness.hash_user_id(ADMIN): {"admin": True},
			harness.hash_user_id("roamer"): {"clients": ["203.0.113.10", "203.0.113.11", "203.0.113.12"]},
			harness.hash_user_id("fellow-roamer"): {"clients": ["203.0.113.11"]},
		}),
		"_Database/clients.json": json.dumps({"203.0.113.12": {"ban": True}}),
	}


	def address_banned(self, address):
		"""Whether an IP address is banned in `clients.json`, or `None` if it has no entry there yet."""

		return self.server.json("_Database", "clients.json").get(address, {}).get("ban")


	def test_unban(self):
		"""Guards against an unbanned player still being kept out, or getting back the cities their ban unclaimed, which others may have taken since."""

		player = "returning-player"
		self.assertEqual(self.server.push(player, [self.savegame(0, 0, city="Second Chance", mayor="Rae")]), "ok")
		self.assertTrue(self.admin("ban", target=harness.hash_user_id(player), level="unclaim"))
		self.assert_banned(player)

		self.assertTrue(self.admin("unban", target=harness.hash_user_id(player)))

		self.assert_can_log_in(player)
		self.assertIsNone(self.server.tile(0, 0)["owner"])
		self.assertIn(f"Admin {harness.hash_user_id(ADMIN)} unbanned {harness.hash_user_id(player)}.", self.server.log())

		# They can save again
		self.assertEqual(self.server.push(player, [self.savegame(0, 0, date=2, city="Second Chance", mayor="Rae")]), "ok")
		self.assertEqual(self.server.tile(0, 0)["owner"], harness.hash_user_id(player))


	def test_unban_lifts_only_its_own_ip_bans(self):
		"""Guards against an unban leaving the player's IP bans in place, or lifting an IP ban another banned player's ban or the host still needs."""

		for player in ("roamer", "fellow-roamer"):
			self.assertTrue(self.admin("ban", target=harness.hash_user_id(player), level="ip"))

		self.assertTrue(self.admin("unban", target=harness.hash_user_id("roamer")))

		self.assertTrue(harness.wait_for(lambda: self.address_banned("203.0.113.10") is False))
		self.assertIs(self.address_banned("203.0.113.11"), True)	# fellow-roamer's IP ban is for it too
		self.assertIs(self.address_banned("203.0.113.12"), True)	# the host banned it
		self.assert_can_log_in("roamer")
		self.assert_banned("fellow-roamer")

		self.assertTrue(self.admin("unban", target=harness.hash_user_id("fellow-roamer")))

		self.assertTrue(harness.wait_for(lambda: self.address_banned("203.0.113.11") is False))
		self.assertIs(self.address_banned("203.0.113.12"), True)
		self.assert_can_log_in("fellow-roamer")


if __name__ == "__main__":
	unittest.main()
