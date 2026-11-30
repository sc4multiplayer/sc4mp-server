"""In-game events (eg. nuclear meltdowns): a player's launcher reports one in their own city, and every other player is told."""

import unittest

import harness
from core.networking import RefusedException


class GameEventTest(harness.ServerTestCase):


	def found(self, user_id, x, y, city, mayor):
		"""Founds a city for a player, from the server's savegame of the tile."""

		path = self.temporary_directory() / "city.sc4"
		savegame = harness.make_savegame(self.server.savegame_path(x, y), path, city=city, mayor=mayor)
		self.assertEqual(self.server.push(user_id, [savegame]), "ok")


	def test_meltdown_reaches_the_others(self):

		self.found("meltdown-ann", 0, 0, "Glowville", "Ann")
		listener = self.server.subscribe("meltdown-listener")
		self.addCleanup(listener.close)

		with self.server.connect("meltdown-ann") as s:
			s.game_event("nuclear_meltdown", "Glowville")

		event = listener.wait_for("nuclear_meltdown", city="Glowville")
		self.assertEqual(event["name"], "Ann")
		self.assertEqual(event["region"], harness.DEFAULT_REGION)
		self.assertEqual(event["user_id"], harness.hash_user_id("meltdown-ann"))
		self.assertNotIn("history", event)

		# Not in the chat history, which players who join later get
		latecomer = self.server.subscribe("meltdown-latecomer")
		self.addCleanup(latecomer.close)
		with self.assertRaises(AssertionError):
			latecomer.wait_for("nuclear_meltdown", timeout=3)

		# Once every few minutes per player, at most
		with self.assertRaises(RefusedException) as refusal:
			with self.server.connect("meltdown-ann") as s:
				s.game_event("nuclear_meltdown", "Glowville")
		self.assertEqual(str(refusal.exception), "That was just reported.")


	def test_only_own_cities(self):

		self.found("meltdown-bob", 4, 0, "Bobtown", "Bob")

		with self.assertRaises(RefusedException) as refusal:
			with self.server.connect("meltdown-mallory") as s:
				s.game_event("nuclear_meltdown", "Bobtown")
		self.assertEqual(str(refusal.exception), "That isn't one of your cities.")


	def test_disasters_reach_the_others(self):

		self.found("disaster-dave", 12, 0, "Twisterton", "Dave")
		listener = self.server.subscribe("disaster-listener")
		self.addCleanup(listener.close)

		with self.server.connect("disaster-dave") as s:
			s.game_event("disaster_tornado", "Twisterton")

		event = listener.wait_for("disaster_tornado", city="Twisterton")
		self.assertEqual(event["name"], "Dave")
		self.assertIn("'s city Twisterton was hit by a tornado in " + harness.DEFAULT_REGION, self.server.log())

		# Each kind of disaster has its own limit, so another kind still gets through, but not the same one again
		with self.server.connect("disaster-dave") as s:
			s.game_event("disaster_fire", "Twisterton")
		listener.wait_for("disaster_fire", city="Twisterton")
		with self.assertRaises(RefusedException):
			with self.server.connect("disaster-dave") as s:
				s.game_event("disaster_tornado", "Twisterton")


	def test_unknown_event(self):

		self.found("meltdown-carol", 8, 0, "Carolton", "Carol")

		with self.assertRaises(RefusedException) as refusal:
			with self.server.connect("meltdown-carol") as s:
				s.game_event("alien_invasion", "Carolton")
		self.assertEqual(str(refusal.exception), "Unknown in-game event.")


if __name__ == "__main__":
	unittest.main()
