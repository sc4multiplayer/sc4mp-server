"""
Backups: the backup of the whole server it makes when it starts, the backups of each city's savegame, and resetting a tile to the
savegame it started with (`reset.sc4`).
"""

import hashlib
import json
import os
import shutil
import tempfile
import unittest
import unittest.mock
from datetime import datetime, timedelta
from pathlib import Path

import harness
from test_sync import CITY_CELLS, ROAD, SyncTestCase


class SavegameBackupTest(SyncTestCase):
	"""
	The backups of a city's savegame (`Regions/<region>/_Backups/<x>_<y>`), made when it's pushed, or a neighbour's push changes it.
	"""


	def test_backups_in_the_same_second(self):
		"""
		A city's savegame can be backed up several times in a second (eg. a neighbour's push syncs it right before its own push), and every backup is kept.
		"""

		alpha, bravo = (8, 0), (12, 0)
		self.claim("sync-bravo-7", bravo)
		self.assertEqual(self.server.push("sync-alpha-7", [self.city(alpha, 1, connections=[(ROAD, CITY_CELLS, 190)], pending=[], deals=[])]), "ok")
		base = harness.md5(self.server.savegame_path(*bravo))
		self.assertEqual(self.server.push("sync-bravo-7", [self.city(bravo, 2, connections=[(ROAD, -1, 190)], pending=[], deals=[])], base_hashcodes=[base]), "ok")

		# Its claim, the copy from before the sync, and its push
		backups = [path for path in (self.server.path / "Regions" / harness.DEFAULT_REGION / "_Backups" / "12_0").iterdir() if path.name != "reset.sc4"]
		self.assertEqual(len(backups), 3)


class BackupOrderTest(unittest.TestCase):
	"""
	The order of a city's savegame backups, which pruning and finding the savegame a push started from rely on. Tested on
	the server's code directly, since a real server makes backups only as fast as the clock goes.
	"""


	def setUp(self):

		import sc4mpserver
		self.sc4mpserver = sc4mpserver
		self.manager = sc4mpserver.RegionsManager()
		self.directory = Path(tempfile.mkdtemp(prefix="sc4mp-test-"))
		self.addCleanup(shutil.rmtree, self.directory, ignore_errors=True)


	def make_backups(self, names):
		"""
		Makes empty backups written one second apart, in the order given.
		"""

		for number, name in enumerate(names):
			path = self.directory / name
			path.write_bytes(b"")
			os.utime(path, (1_000_000 + number, 1_000_000 + number))


	def test_order_by_when_written(self):

		# Numbered in the same second (the old numbers sorted _10 before _2), then made after the clocks went back an hour
		names = ["20261101015959.sc4"] + [f"20261101015959_{number}.sc4" for number in range(1, 12)] + ["20261101010000.sc4"]
		self.make_backups(names + ["reset.sc4"])
		self.assertEqual(self.manager.get_backup_filenames(str(self.directory)), names)


	def test_numbered_names_sort_in_order(self):

		# Backups written in the same second, as on a file system that keeps modified times in seconds
		for _ in range(12):
			path = self.manager.get_backup_filename(str(self.directory))
			Path(path).write_bytes(b"")
			os.utime(path, (1_000_000, 1_000_000))
		names = sorted(path.name for path in self.directory.iterdir())
		self.assertEqual(self.manager.get_backup_filenames(str(self.directory)), names)
		self.assertEqual(len(names), 12)
		self.assertEqual(names[-1][-8:], "_011.sc4")


	def test_pruning_keeps_the_newest(self):

		names = [f"20261101015959_{number}.sc4" for number in range(1, 30)]
		self.make_backups(names + ["reset.sc4"])
		with unittest.mock.patch.object(self.sc4mpserver, "sc4mp_config", {"BACKUPS": {"max_savegame_backups": 15}}, create=True):
			self.manager.prune_savegame_backups(str(self.directory))

		remaining = set(path.name for path in self.directory.iterdir())
		self.assertEqual(len(remaining), 15)
		self.assertIn("reset.sc4", remaining)
		self.assertTrue(set(names[-self.manager.KEPT_RECENT_BACKUPS:]) <= remaining)


def data_name(text):
	"""
	The name a server backup gives the copy of a file whose contents are `text` (in `_Backups/data`): its md5 and its size.
	"""

	return f"{hashlib.md5(text.encode()).hexdigest()}_{len(text.encode())}"


def server_backup(name, text):
	"""
	The files of a server backup named `name`, of one file whose contents are `text`, as `ServerTestCase.server_files` takes them.
	"""

	hashcode, size = data_name(text).split("_")
	record = {"files": {"Regions/backed-up.txt": {"hashcode": hashcode, "size": int(size)}}}
	return {f"_Backups/{name}.json": json.dumps(record), f"_Backups/data/{data_name(text)}": text}


# Server backups made before the test server starts, named by when they were made: one just older than `max_server_backup_days`, and one just newer
OLD_BACKUP = (datetime.now() - timedelta(days=31)).strftime("%Y%m%d%H%M%S")
RECENT_BACKUP = (datetime.now() - timedelta(days=29)).strftime("%Y%m%d%H%M%S")


class ServerBackupTest(harness.ServerTestCase):
	"""
	The backup of the whole server that it makes when it starts (`backup_server_on_startup`), and the old ones it deletes then.
	"""

	server_config = {
		"BACKUPS": {
			"backup_server_on_startup": True,
			"max_server_backup_days": 30,
		},
	}

	server_files = {**server_backup(OLD_BACKUP, "a file in an old backup"), **server_backup(RECENT_BACKUP, "a file in a recent backup")}


	def test_backup_on_startup(self):
		"""
		Guards against a server backup that leaves out some of the regions or plugins, or lists a file without keeping a copy of it.
		"""

		backups = self.server.path / "_Backups"
		new_backups = [path for path in backups.glob("*.json") if path.stem not in (OLD_BACKUP, RECENT_BACKUP)]
		self.assertEqual(len(new_backups), 1)

		# Each file is listed with its md5 and size, and its copy is kept in `data` by them, once for all the backups that have it
		files = {Path(path): entry for path, entry in json.loads(new_backups[0].read_text(encoding="utf-8"))["files"].items()}
		for folder in ("Regions", "Plugins"):
			for path in (self.server.path / folder).rglob("*"):
				if not path.is_file():
					continue
				self.assertIn(path, files)
				self.assertEqual(files[path]["hashcode"], harness.md5(path), path)
				self.assertEqual(harness.md5(backups / "data" / f"{files[path]['hashcode']}_{files[path]['size']}"), files[path]["hashcode"], path)


	def test_old_backups_are_deleted(self):
		"""
		Guards against server backups piling up for good, or recent ones being deleted, instead of the ones older than `max_server_backup_days`.
		"""

		backups = self.server.path / "_Backups"
		self.assertFalse((backups / f"{OLD_BACKUP}.json").exists())
		self.assertTrue((backups / f"{RECENT_BACKUP}.json").exists())

		# And the copy of the file only the old backup had
		self.assertFalse((backups / "data" / data_name("a file in an old backup")).exists())
		self.assertTrue((backups / "data" / data_name("a file in a recent backup")).exists())


class TileResetTest(harness.ServerTestCase):
	"""
	Resetting a tile to the savegame it had when the server first started (`reset.sc4` in its backups).
	"""


	def test_tile_is_reset_when_its_savegame_is_deleted(self):
		"""
		Guards against a tile whose savegame the host deleted staying claimed, or being left without a savegame, instead of being reset.
		"""

		path = self.temporary_directory() / "city.sc4"
		savegame = harness.make_savegame(self.server.savegame_path(0, 0), path, city="Doomed", mayor="Vera")
		self.assertEqual(self.server.push("reset-mayor", [savegame]), "ok")

		# The host deletes the savegame, and the server puts `reset.sc4` in its place when it next exports the regions, eg. when it starts
		reset = self.server.path / "Regions" / harness.DEFAULT_REGION / self.server.tile(0, 0)["reset_filename"]
		self.server.savegame_path(0, 0).unlink()
		self.server.restart()

		self.assertIsNone(self.server.tile(0, 0)["owner"])
		self.assertEqual(harness.md5(self.server.savegame_path(0, 0)), harness.md5(reset))

		# So the other players get it the next time they join or refresh
		with self.server.connect() as s:
			regions_table = s.regions_table()
		entry = [harness.md5(reset), reset.stat().st_size, f"{harness.DEFAULT_REGION}/{self.server.tile(0, 0)['filename']}"]
		self.assertIn(entry, regions_table)


if __name__ == "__main__":
	unittest.main()
