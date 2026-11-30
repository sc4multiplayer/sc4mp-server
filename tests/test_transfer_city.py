"""Giving a city to another mayor while the server runs (`--transfer-city`)."""

import subprocess
import sys
import unittest
from datetime import datetime

import harness


class TransferCityTest(harness.ServerTestCase):
	"""Each test uses its own players and tiles of the default region, so they don't affect each other."""


	def savegame(self, x, y, date=1, **values):

		path = self.temporary_directory() / "city.sc4"
		return harness.make_savegame(self.server.savegame_path(x, y), path, date=date, **values)


	def run_server(self, *args):
		"""Runs `sc4mpserver.py` with the test server's path and `args`, like the host would while the server runs, and returns its exit code and output."""

		process = subprocess.run(
			[sys.executable, "sc4mpserver.py", "-s", str(self.server.path), *args],
			cwd=str(self.server.code_path), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, timeout=120
		)
		return process.returncode, process.stdout.decode(errors="replace")


	def connect(self, user_id):
		"""Makes the server know a player, like when they join."""

		with self.server.connect(user_id) as s:
			s.token(user_id)


	def test_transfer(self):

		self.assertEqual(self.server.push("transfer-alice", [self.savegame(0, 0, city="Gift Town", mayor="Alice")]), "ok")
		self.connect("transfer-bob")
		bob = harness.hash_user_id("transfer-bob")
		before = self.server.tile(0, 0)["modified"]

		listener = self.server.subscribe("transfer-listener")
		self.addCleanup(listener.close)

		# The start of the ID is enough, as shown in the log
		code, output = self.run_server("--transfer-city", harness.DEFAULT_REGION, "0", "0", bob[:8])
		self.assertEqual(code, 0, output)
		self.assertIn("Transferred.", output)

		# The new owner has a full claim period, and the city is unchanged until they save it
		tile = self.server.tile(0, 0)
		self.assertEqual(tile["owner"], bob)
		self.assertGreaterEqual(tile["modified"], before)
		self.assertEqual(tile["city_name"], "Gift Town")

		# The launchers are told, and the next regions request has the new database
		event = listener.wait_for("save", coords=[0, 0])
		self.assertEqual(event["user_id"], bob)
		with self.server.connect() as s:
			database_entries = [entry for entry in s.regions_table() if entry[2] == f"{harness.DEFAULT_REGION}/_Database/region.json"]
		self.assertEqual(database_entries[0][0], harness.md5(self.server.path / "Regions" / harness.DEFAULT_REGION / "_Database" / "region.json"))

		# Only the new owner can save it now
		self.assertEqual(self.server.push("transfer-alice", [self.savegame(0, 0, date=2, city="Gift Town", mayor="Alice")]), "City already claimed.")
		self.assertEqual(self.server.push("transfer-bob", [self.savegame(0, 0, date=3, city="Gift Town", mayor="Bob")]), "ok")


	def test_claim_limit(self):

		# The new owner already has a city in the region, and `max_region_claims` is 1
		self.assertEqual(self.server.push("limit-carol", [self.savegame(4, 0, city="Carolton", mayor="Carol")]), "ok")
		self.assertEqual(self.server.push("limit-dave", [self.savegame(8, 0, city="Daveton", mayor="Dave")]), "ok")
		dave = harness.hash_user_id("limit-dave")

		code, output = self.run_server("--transfer-city", harness.DEFAULT_REGION, "4", "0", dave)
		self.assertEqual(code, 1, output)
		self.assertIn("claim limit", output)
		self.assertEqual(self.server.tile(4, 0)["owner"], harness.hash_user_id("limit-carol"))

		# Unless the host says otherwise
		code, output = self.run_server("--transfer-city", harness.DEFAULT_REGION, "4", "0", dave, "--ignore-claim-limit")
		self.assertEqual(code, 0, output)
		self.assertEqual(self.server.tile(4, 0)["owner"], dave)


	def test_refused(self):

		self.assertEqual(self.server.push("refused-erin", [self.savegame(12, 0, city="Erinville", mayor="Erin")]), "ok")
		erin = harness.hash_user_id("refused-erin")

		def refused(*args):
			code, output = self.run_server("--transfer-city", *args)
			self.assertEqual(code, 1, output)
			return output

		# Only by the ID the server knows the mayor by, not by name, and only mayors who have connected
		self.assertIn("must be the ID", refused(harness.DEFAULT_REGION, "12", "0", "Erin"))
		self.assertIn("has connected", refused(harness.DEFAULT_REGION, "12", "0", harness.hash_user_id("never-connected")))

		# Not to the owner, and only cities
		self.assertIn("already owns", refused(harness.DEFAULT_REGION, "12", "0", erin))
		self.assertIn("no city", refused(harness.DEFAULT_REGION, "1", "1", erin))
		self.assertIn("no region", refused("Nowhere", "12", "0", erin))

		self.assertEqual(self.server.tile(12, 0)["owner"], erin)


if __name__ == "__main__":
	unittest.main()
