"""Restoring one city from its savegame backups while the server runs (`--list-backups` and `--restore-city`)."""

import subprocess
import sys
import time
import unittest

import harness
from test_sync import CITY_CELLS, ROAD, replace_lists


class RestoreCityTest(harness.ServerTestCase):
	"""Each test uses its own players and tiles of the default region, so they don't affect each other."""


	def savegame(self, x, y, date, connections=None, **values):
		"""A savegame of the city at a tile, made from the server's savegame of it, with its connections (as `(type, x, z)`) replaced if given."""

		path = self.temporary_directory() / "city.sc4"
		harness.make_savegame(self.server.savegame_path(x, y), path, date=date, **values)
		if connections is not None:
			data = replace_lists(path, connections, [], [])
			harness.make_savegame(path, path, mode=None, date=None, edit=lambda _: data)
		return path


	def push(self, user_id, x, y, path, older_launcher=False):
		"""Pushes a savegame of the city at a tile, from a newer launcher (which says which savegame it started from) unless `older_launcher`."""

		if older_launcher:
			return self.server.push(user_id, [path])
		return self.server.push(user_id, [path], base_hashcodes=[harness.md5(self.server.savegame_path(x, y))])


	def run_server(self, *args):
		"""Runs `sc4mpserver.py` with the test server's path and `args`, like the host would while the server runs, and returns its exit code and output."""

		process = subprocess.run(
			[sys.executable, "sc4mpserver.py", "-s", str(self.server.path), *args],
			cwd=str(self.server.code_path), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, timeout=120
		)
		return process.returncode, process.stdout.decode(errors="replace")


	def backups(self, x, y):
		"""Returns the tile's savegame backups by name, as their md5."""

		directory = self.server.path / "Regions" / harness.DEFAULT_REGION / "_Backups" / f"{x}_{y}"
		return {path.name: harness.md5(path) for path in directory.iterdir()}


	def push_twice(self, user_id, x, y, older_launcher=False):
		"""Pushes two versions of a city, and returns them."""

		first = self.savegame(x, y, 2, city="Old Town", mayor="Alice")
		self.assertEqual(self.push(user_id, x, y, first, older_launcher), "ok")
		second = self.temporary_directory() / "second.sc4"
		harness.make_savegame(first, second, date=3, city="New Town")
		self.assertEqual(self.push(user_id, x, y, second, older_launcher), "ok")
		return first, second


	def backup_of(self, x, y, path):

		for name, checksum in self.backups(x, y).items():
			if checksum == harness.md5(path):
				return name
		self.fail(f"No backup of {path.name} at {x}_{y}: {self.backups(x, y)}")


	def test_restore(self):

		first, second = self.push_twice("restore-alice", 0, 0)
		tile = self.server.tile(0, 0)

		code, output = self.run_server("--list-backups", harness.DEFAULT_REGION, "0", "0")
		self.assertEqual(code, 0, output)
		self.assertIn(self.backup_of(0, 0, first), output)

		owner = self.server.subscribe("restore-alice")
		self.addCleanup(owner.close)
		listener = self.server.subscribe("restore-listener")
		self.addCleanup(listener.close)

		time.sleep(1.1)	# so the tile's `modified` would change if the restore set it
		code, output = self.run_server("--restore-city", harness.DEFAULT_REGION, "0", "0", self.backup_of(0, 0, first))
		self.assertEqual(code, 0, output)
		self.assertIn("Restored.", output)

		# The tile has the first version again, with the claim as it was
		restored = self.server.tile(0, 0)
		self.assertEqual(restored["hashcode"], harness.md5(first))
		self.assertEqual(restored["city_name"], "Old Town")
		self.assertEqual(restored["owner"], tile["owner"])
		self.assertEqual(restored["modified"], tile["modified"])
		self.assertEqual(harness.md5(self.server.savegame_path(0, 0)), harness.md5(first))

		# The version it replaced is still a backup, so the restore can be undone
		self.backup_of(0, 0, second)

		# Everyone gets the restored city, the owner too
		for subscription in (owner, listener):
			event = subscription.wait_for("save", coords=[0, 0])
			self.assertEqual(event["filename"], restored["filename"])
		with self.server.connect() as s:
			regions_table = s.regions_table()
		self.assertIn([harness.md5(first), first.stat().st_size, f"{harness.DEFAULT_REGION}/{restored['filename']}"], regions_table)


	def test_replaced_savegame_is_backed_up(self):

		first, second = self.push_twice("restore-bob", 4, 0)

		# eg. a backup deleted to keep `max_savegame_backups`
		backup_directory = self.server.path / "Regions" / harness.DEFAULT_REGION / "_Backups" / "4_0"
		(backup_directory / self.backup_of(4, 0, second)).unlink()

		code, output = self.run_server("--restore-city", harness.DEFAULT_REGION, "4", "0", self.backup_of(4, 0, first))
		self.assertEqual(code, 0, output)

		self.assertEqual(self.server.tile(4, 0)["hashcode"], harness.md5(first))
		self.backup_of(4, 0, second)


	def test_owner_with_older_launcher_not_sent_city(self):
		"""An older launcher isn't sent its mayor's restored city, since it would replace the savegame while the game may have it open."""

		first, second = self.push_twice("restore-dave", 12, 0, older_launcher=True)
		owner = self.server.subscribe("restore-dave")
		self.addCleanup(owner.close)
		listener = self.server.subscribe("restore-listener-2")
		self.addCleanup(listener.close)

		code, output = self.run_server("--restore-city", harness.DEFAULT_REGION, "12", "0", self.backup_of(12, 0, first))
		self.assertEqual(code, 0, output)
		listener.wait_for("save", coords=[12, 0])

		# The chat message after the restore arrives after any event about it
		self.server.chat("restore-dave", "after the restore")
		owner.wait_for("chat", message="after the restore")
		self.assertEqual([event for event in owner.events if event.get("event") == "save" and event.get("coords") == [12, 0]], [])


	def test_neighbours_not_changed(self):
		"""A restore only puts back the city's own savegame, so its neighbours' savegames and region database entries stay as they are."""

		alpha, bravo = (12, 12), (16, 12)
		self.assertEqual(self.push("restore-bravo", *bravo, self.savegame(*bravo, 1, connections=[])), "ok")	# established, so the server syncs it

		# Alpha builds a road to Bravo, then removes it, so a restore of the first version synced like a push would give Bravo the road again
		first = self.savegame(*alpha, 1, connections=[(ROAD, CITY_CELLS, 100)])
		self.assertEqual(self.push("restore-alpha", *alpha, first), "ok")
		self.assertEqual(self.push("restore-alpha", *alpha, self.savegame(*alpha, 2, connections=[])), "ok")

		database = self.server.region_database()
		neighbour = harness.md5(self.server.savegame_path(*bravo))
		code, output = self.run_server("--restore-city", harness.DEFAULT_REGION, *[str(value) for value in alpha], self.backup_of(*alpha, first))
		self.assertEqual(code, 0, output)

		restored = self.server.region_database()
		self.assertEqual(restored["12_12"]["hashcode"], harness.md5(first))
		self.assertEqual(harness.md5(self.server.savegame_path(*bravo)), neighbour)
		self.assertEqual({coords: entry for coords, entry in restored.items() if coords != "12_12"}, {coords: entry for coords, entry in database.items() if coords != "12_12"})


	def test_invalid_backup_is_refused(self):

		first, second = self.push_twice("restore-carol", 8, 0)

		for backup in ("reset.sc4", "20000101000000.sc4", "../../_Database/region.json"):
			with self.subTest(backup=backup):
				code, output = self.run_server("--restore-city", harness.DEFAULT_REGION, "8", "0", backup)
				self.assertEqual(code, 1, output)
				self.assertIn("There's no savegame backup", output)
				self.assertEqual(self.server.tile(8, 0)["hashcode"], harness.md5(second))

		code, output = self.run_server("--restore-city", "No such region", "8", "0", self.backup_of(8, 0, first))
		self.assertEqual(code, 1, output)
		self.assertIn("There's no region", output)


if __name__ == "__main__":
	unittest.main()
