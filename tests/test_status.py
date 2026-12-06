"""Player status: the other players are told what each player is doing (eg. the city they have open), while they're connected."""

import time
import unittest

import harness
from core.networking import RefusedException


class StatusTestCase(harness.ServerTestCase):
	"""Each test uses its own players, since a listener gets every event the server sends."""

	server_config = {
		"CHAT": {
			"status_interval": 0,	# so the tests can change a status several times in a row
		},
	}


	def subscribe(self, user_id):

		subscription = self.server.subscribe(user_id)
		self.addCleanup(subscription.close)
		return subscription


	def statuses_on_joining(self, user_id):
		"""Returns the `status` events a player who joins now gets with everyone's status."""

		latecomer = self.subscribe(user_id)

		# The statuses follow the reset, and a chat message sent after joining comes after them
		latecomer.wait_for("status_reset")
		self.server.chat(user_id, f"{user_id} is here")
		latecomer.wait_for("chat", message=f"{user_id} is here")

		events = latecomer.events[latecomer.events.index({"event": "status_reset"}):]
		return [event for event in events if event.get("event") == "status"]


	def save_city(self, user_id, x, y, mayor):
		"""Saves a city for a player, then has the server export the regions, as it does when the other players' launchers download it."""

		savegame = harness.make_savegame(self.server.savegame_path(x, y), self.temporary_directory() / "city.sc4", city=f"{mayor}ville", mayor=mayor, date=2)
		self.assertEqual(self.server.push(user_id, [savegame]), "ok")

		with self.server.connect(user_id) as s:
			s.regions_table()


class StatusTest(StatusTestCase):


	def test_other_players_see_the_open_city(self):
		"""Guards against other players not being told which city a player opened, or players who join later not getting it."""

		player = self.subscribe("open-player")
		listener = self.subscribe("open-listener")

		self.server.status("open-player", mayor="Alice", region=harness.DEFAULT_REGION, coords=[0, 0])

		event = listener.wait_for("status", user_id=harness.hash_user_id("open-player"))
		self.assertEqual(event["region"], harness.DEFAULT_REGION)
		self.assertEqual(event["coords"], [0, 0])
		self.assertEqual(event["name"], "Alice")
		self.assertIs(event["visiting"], False)
		self.assertIs(event["idle"], False)

		self.assertIn(event, self.statuses_on_joining("open-latecomer"))

		# The player isn't sent their own status: a chat message sent after it reaches them, but it doesn't
		self.server.chat("open-listener", "after the city opened")
		player.wait_for("chat", message="after the city opened")
		self.assertNotIn(harness.hash_user_id("open-player"), [other.get("user_id") for other in player.events if other.get("event") == "status"])


	def test_mayor_name_of_new_players(self):
		"""Guards against the other players not seeing the mayor name a player who hasn't saved a city uses, or a blank one when it isn't known."""

		self.subscribe("name-player")
		listener = self.subscribe("name-listener")
		user_id = harness.hash_user_id("name-player")

		self.server.status("name-player", mayor="Alice")
		self.assertNotIn("region", listener.wait_for("status", user_id=user_id, name="Alice"))

		self.server.status("name-player", mayor="Alicia")
		listener.wait_for("status", user_id=user_id, name="Alicia")

		# Without one, it's the player's name in chat ("Defacto" for a player who hasn't saved a city)
		self.server.status("name-player")
		listener.wait_for("status", user_id=user_id, name="Defacto")

		# Long names are shortened like names in chat
		self.server.status("name-player", mayor="A" * 200)
		listener.wait_for("status", user_id=user_id, name="A" * 50)

		with self.assertRaises(RefusedException) as refusal:
			self.server.status("name-player", mayor=["Alice"])
		self.assertEqual(str(refusal.exception), "Invalid mayor name.")


	def test_server_name_beats_the_sent_mayor_name(self):
		"""Guards against a player passing for another mayor by sending that mayor's name in their status."""

		self.subscribe("named-player")
		listener = self.subscribe("named-listener")

		self.save_city("named-player", 20, 20, mayor="Alice")
		self.server.status("named-player", mayor="Bob")

		listener.wait_for("status", user_id=harness.hash_user_id("named-player"), name="Alice")


	def test_visiting_is_worked_out_from_the_tile(self):
		"""Guards against a player in another mayor's city not being shown as visiting, or a player in their own city being shown as one."""

		self.subscribe("owner-player")
		self.subscribe("visiting-player")
		listener = self.subscribe("visiting-listener")

		self.save_city("owner-player", 16, 16, mayor="Olivia")

		self.server.status("visiting-player", region=harness.DEFAULT_REGION, coords=[16, 16])
		self.assertIs(listener.wait_for("status", user_id=harness.hash_user_id("visiting-player"))["visiting"], True)

		self.server.status("owner-player", region=harness.DEFAULT_REGION, coords=[16, 16])
		self.assertIs(listener.wait_for("status", user_id=harness.hash_user_id("owner-player"))["visiting"], False)


	def test_closed_city_is_cleared(self):
		"""Guards against a city still being shown as played after the player closed it."""

		self.subscribe("close-player")
		listener = self.subscribe("close-listener")
		user_id = harness.hash_user_id("close-player")

		self.server.status("close-player", mayor="Carol", region=harness.DEFAULT_REGION, coords=[4, 0])
		listener.wait_for("status", user_id=user_id, coords=[4, 0])

		self.server.status("close-player", mayor="Carol", region=harness.DEFAULT_REGION)
		listener.wait_for("status", user_id=user_id, coords=None)

		statuses = self.statuses_on_joining("close-latecomer")
		self.assertIn({"event": "status", "user_id": user_id, "name": "Carol", "region": harness.DEFAULT_REGION}, statuses)


	def test_city_is_cleared_when_the_player_leaves(self):
		"""Guards against a city being shown as played forever after the player left the server (eg. their game closed or their connection dropped)."""

		player = self.subscribe("leave-player")
		listener = self.subscribe("leave-listener")
		user_id = harness.hash_user_id("leave-player")

		self.server.status("leave-player", region=harness.DEFAULT_REGION, coords=[8, 0])
		listener.wait_for("status", user_id=user_id, coords=[8, 0])

		player.close()

		# The server notices the closed connection when it next sends it something, within a few seconds
		listener.wait_for("status", timeout=20, user_id=user_id, region=None)

		self.assertNotIn(user_id, [event["user_id"] for event in self.statuses_on_joining("leave-latecomer")])


	def test_refused_without_subscription(self):
		"""Guards against a status being kept for a player who isn't connected, which nothing would ever clear."""

		with self.assertRaises(RefusedException) as refusal:
			self.server.status("unsubscribed-player", region=harness.DEFAULT_REGION, coords=[0, 4])
		self.assertEqual(str(refusal.exception), "Not subscribed to events.")

		self.assertNotIn(harness.hash_user_id("unsubscribed-player"), [event["user_id"] for event in self.statuses_on_joining("unsubscribed-latecomer")])


	def test_invalid_location_is_refused(self):
		"""Guards against players being shown in a region or on a tile the server doesn't have, which the launcher passes on to the game."""

		self.subscribe("invalid-player")

		# The default regions are 24 tiles wide and high
		for region, coords, error in [
			("Nowhere", None, "Invalid region."),
			("..", None, "Invalid region."),
			(None, [0, 0], "Invalid city location."),
			(harness.DEFAULT_REGION, [24, 0], "Invalid city location."),
			(harness.DEFAULT_REGION, [0, -1], "Invalid city location."),
			(harness.DEFAULT_REGION, ["0", "0"], "Invalid city location."),
			(harness.DEFAULT_REGION, [0], "Invalid city location."),
		]:
			with self.subTest(region=region, coords=coords):
				with self.assertRaises(RefusedException) as refusal:
					self.server.status("invalid-player", region=region, coords=coords)
				self.assertEqual(str(refusal.exception), error)


class IdleTest(StatusTestCase):

	server_config = {
		"CHAT": {
			"status_interval": 0,
			"idle_time": 2,	# seconds, so the test doesn't wait 20 minutes
		},
	}


	def test_idle_until_a_change_or_save(self):
		"""Guards against a player who left their game open being shown as playing, or a player who saves or moves on still being shown as idle."""

		self.subscribe("idle-player")
		listener = self.subscribe("idle-listener")
		user_id = harness.hash_user_id("idle-player")

		def heartbeat(x, y):
			"""Sends the status again, as the launcher does every minute or so, and returns whether the other players were told the player is idle."""
			since = len(listener.events)
			self.server.status("idle-player", region=harness.DEFAULT_REGION, coords=[x, y])
			self.server.chat("idle-listener", f"after {since}")
			listener.wait_for("chat", since=since, message=f"after {since}")
			statuses = [event for event in listener.events if event.get("event") == "status" and event.get("user_id") == user_id]
			return statuses[-1]["idle"]

		self.assertIs(heartbeat(12, 12), False)
		time.sleep(3)
		self.assertIs(heartbeat(12, 12), True)

		# Saving the city counts as playing
		self.save_city("idle-player", 12, 12, mayor="Ida")
		self.assertIs(heartbeat(12, 12), False)
		time.sleep(3)
		self.assertIs(heartbeat(12, 12), True)

		# So does opening another city
		self.assertIs(heartbeat(8, 8), False)


class StatusRateLimitTest(StatusTestCase):

	server_config = {
		"CHAT": {
			"status_interval": 60,
		},
	}


	def test_fast_changes_are_not_passed_on(self):
		"""Guards against one player flooding every other player with events by changing their status over and over."""

		self.subscribe("fast-player")
		listener = self.subscribe("fast-listener")
		user_id = harness.hash_user_id("fast-player")

		self.server.status("fast-player", region=harness.DEFAULT_REGION, coords=[0, 0])
		self.server.status("fast-player", region=harness.DEFAULT_REGION, coords=[4, 4])
		self.server.status("fast-player", region=harness.DEFAULT_REGION, coords=[8, 8])

		# Only the first was passed on: a chat message sent after them comes without the others
		self.server.chat("fast-listener", "after the changes")
		listener.wait_for("chat", message="after the changes")
		self.assertEqual([event["coords"] for event in listener.events if event.get("event") == "status" and event.get("user_id") == user_id], [[0, 0]])


if __name__ == "__main__":
	unittest.main()
