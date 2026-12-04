"""Savegame backups: the newest backup of a city and `reset.sc4` are plain savegames, the older ones are stored as unique subfiles and a manifest, and `--restore-savegame` rebuilds them byte for byte."""

import contextlib
import io
import json
import shutil
import struct
import subprocess
import sys
import time
import unittest
import zlib

import harness


def real_savegame(template, destination, date, city, mayor):
	"""A savegame with all the subfiles of a real one (`template`, from the default region) and a new simulation date, so most of its subfiles are the same as in the other savegames made from it, like when a player saves again."""

	small = harness.make_savegame(template, destination, date=date, city=city, mayor=mayor).read_bytes()
	real = template.read_bytes()

	# The small savegame's three subfiles, then the real one's other subfiles as they are (compressed by the game)
	count, index_offset, index_size = struct.unpack_from("<LLL", small, 36)
	body = bytearray(small[96:index_offset])
	index = bytearray(small[index_offset:index_offset + index_size])
	replaced = {bytes.fromhex(t)[::-1] for t in (harness.REGION_VIEW_SUBFILE, harness.DATE_SUBFILE, harness.BUDGET_SUBFILE)}
	real_count, real_offset, real_size = struct.unpack_from("<LLL", real, 36)
	for i in range(real_count):
		entry = real[real_offset + i * 20:real_offset + (i + 1) * 20]
		if entry[:4] in replaced:
			continue
		offset, size = struct.unpack_from("<LL", entry, 12)
		index += entry[:12] + struct.pack("<LL", 96 + len(body), size)
		body += real[offset:offset + size]
		count += 1
	header = bytearray(small[:96])
	struct.pack_into("<LLL", header, 36, count, 96 + len(body), len(index))
	destination.write_bytes(bytes(header) + bytes(body) + bytes(index))
	return destination


class SavegameBackupsTest(harness.ServerTestCase):
	"""Each test uses its own player and tile of the default region."""

	server_config = {
		"BACKUPS": {
			"max_savegame_backups": 20,
		},
	}


	def backup_directory(self, x, y):

		return self.server.path / "Regions" / harness.DEFAULT_REGION / "_Backups" / f"{x}_{y}"


	def template(self, x, y):
		"""A copy of the server's savegame of a tile, to make savegames from (the server renames it after the first push)."""

		path = self.temporary_directory() / "template.sc4"
		shutil.copy(self.server.savegame_path(x, y), path)
		return path


	def push(self, user_id, template, date):
		"""Pushes a savegame made from `template`, and returns the name of its backup and its md5."""

		savegame = real_savegame(template, self.temporary_directory() / "city.sc4", date, "Backupton", "Ivan")
		md5 = harness.md5(savegame)
		self.assertEqual(self.server.push(user_id, [savegame]), "ok")
		time.sleep(1.1)	# backups are named by the second they were made

		# The newest plain backup is the one just pushed
		x, y = self.tile_of(template)
		names = sorted(path.name for path in self.backup_directory(x, y).glob("*.sc4") if path.name != "reset.sc4")
		return names[-1][:-len(".sc4")], md5


	def tile_of(self, savegame):

		with contextlib.redirect_stdout(io.StringIO()):
			with harness.SC4Savegame(str(savegame), error_callback=None) as dbpf:
				dbpf.get_SC4ReadRegionalCity()
				return dbpf.SC4ReadRegionalCity["tileXLocation"], dbpf.SC4ReadRegionalCity["tileYLocation"]


	def restore_savegame(self, *args):
		"""Runs `sc4mpserver.py --restore-savegame` for the test server, and returns its output."""

		result = subprocess.run(
			[sys.executable, "sc4mpserver.py", "-s", str(self.server.path), "--restore-savegame", harness.DEFAULT_REGION, *args],
			cwd=str(self.server.code_path), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, timeout=60
		)
		return result.stdout.decode(errors="replace")


	def restored_path(self, x, y, name):

		return self.server.path / "_Backups" / "restores" / "savegames" / harness.DEFAULT_REGION / f"{x}_{y}" / f"{name}.sc4"


	def test_backups_rebuild_byte_identical(self):

		directory = self.backup_directory(0, 8)
		reset = harness.md5(directory / "reset.sc4")
		template = self.template(0, 8)

		pushed = {}
		for date in range(1, 7):
			name, md5 = self.push("backups-ivan", template, date)
			pushed[name] = md5

		# `reset.sc4` and the newest backup are plain savegames, and the others manifests
		names = sorted(path.name for path in directory.iterdir() if path.is_file())
		newest = max(pushed)
		expected = [f"{name}.json" for name in sorted(pushed) if name != newest] + [f"{newest}.sc4", "reset.sc4"]
		self.assertEqual(names, expected)
		self.assertEqual(harness.md5(directory / "reset.sc4"), reset)
		self.assertEqual(harness.md5(directory / f"{newest}.sc4"), pushed[newest])

		# Each backup rebuilds to the savegame that was pushed, and opens as a savegame of the tile
		for name, md5 in pushed.items():
			output = self.restore_savegame("0_8", name)
			path = self.restored_path(0, 8, name)
			self.assertTrue(path.exists(), output)
			self.assertEqual(harness.md5(path), md5, name)
			self.assertEqual(self.tile_of(path), (0, 8))

		# Without a name, the newest backup
		self.restored_path(0, 8, newest).unlink()
		self.restore_savegame("0_8")
		self.assertEqual(harness.md5(self.restored_path(0, 8, newest)), pushed[newest])

		# The manifests and subfiles take less space than the savegames they were made from
		stored = sum(path.stat().st_size for path in directory.glob("*.json")) + sum(path.stat().st_size for path in (directory / "subfiles").iterdir())
		whole = template.stat().st_size * (len(pushed) - 1)
		print(f"\n{len(pushed) - 1} backups: {whole} bytes as savegames, {stored} bytes as subfiles ({100 - 100 * stored // whole}% smaller)")
		self.assertLess(stored, whole)


	def test_corrupted_subfile_is_refused(self):

		directory = self.backup_directory(8, 8)
		template = self.template(8, 8)
		first, md5 = self.push("backups-judy", template, 1)
		self.push("backups-judy", template, 2)
		self.assertTrue((directory / f"{first}.json").exists())

		# A subfile with other contents than its md5 says
		subfile = max((directory / "subfiles").iterdir(), key=lambda path: path.stat().st_size)
		data = bytearray(zlib.decompress(subfile.read_bytes()))
		data[0] ^= 0xFF
		subfile.write_bytes(zlib.compress(bytes(data)))

		output = self.restore_savegame("8_8", first)
		self.assertIn("is corrupted", output)
		self.assertFalse(self.restored_path(8, 8, first).exists())


	def test_old_plain_backups_are_converted(self):

		# Backups made by an older server are plain savegames
		directory = self.backup_directory(4, 8)
		template = self.template(4, 8)
		old = {}
		for date in range(1, 4):
			name = f"2020010100000{date}"
			real_savegame(template, directory / f"{name}.sc4", 100 + date, "Oldtown", "Olga")
			old[name] = harness.md5(directory / f"{name}.sc4")

		# Each save converts the two newest plain backups other than the new one
		first, first_md5 = self.push("backups-olga", template, 1)
		self.assertEqual(sorted(path.name for path in directory.glob("2020*")), ["20200101000001.sc4", "20200101000002.json", "20200101000003.json"])
		self.assertTrue((directory / f"{first}.sc4").exists())

		second, second_md5 = self.push("backups-olga", template, 2)
		self.assertEqual(sorted(path.name for path in directory.glob("2020*")), ["20200101000001.json", "20200101000002.json", "20200101000003.json"])
		self.assertTrue((directory / f"{first}.json").exists())

		old[first] = first_md5
		old[second] = second_md5
		for name, md5 in old.items():
			self.restore_savegame("4_8", name)
			self.assertEqual(harness.md5(self.restored_path(4, 8, name)), md5, name)


class SavegameBackupsPruningTest(harness.ServerTestCase):

	server_config = {
		"BACKUPS": {
			"max_savegame_backups": 3,
		},
	}


	def test_unused_subfiles_are_deleted(self):

		directory = self.server.path / "Regions" / harness.DEFAULT_REGION / "_Backups" / "0_8"
		subfiles = directory / "subfiles"
		template = self.temporary_directory() / "template.sc4"
		shutil.copy(self.server.savegame_path(0, 8), template)

		# What a crash while storing a backup could leave: a subfile no manifest uses, and temporary files
		subfiles.mkdir()
		(subfiles / ("0" * 32 + ".z")).write_bytes(zlib.compress(b"orphan"))
		(subfiles / ("1" * 32 + ".z.tmp")).write_bytes(b"half written")
		(directory / "20200101000000.json.tmp").write_bytes(b"half written")

		pushed = {}
		manifests_seen = set()
		manifests_deleted = False
		for date in range(1, 9):
			savegame = real_savegame(template, self.temporary_directory() / "city.sc4", date, "Prunetown", "Pat")
			self.assertEqual(self.server.push("pruning-pat", [savegame]), "ok")
			time.sleep(1.1)	# backups are named by the second they were made
			plain = sorted(path.name for path in directory.glob("*.sc4") if path.name != "reset.sc4")
			pushed[plain[-1][:-len(".sc4")]] = harness.md5(savegame)

			# Never more than the maximum plus the new one, and every subfile a manifest uses is there
			manifests = sorted(directory.glob("*.json"))
			self.assertLessEqual(len(manifests) + len(plain) + 1, 3 + 1, f"after push {date}")
			used = set()
			for manifest in manifests:
				used.update(part["md5"] for part in json.loads(manifest.read_text())["parts"] if "md5" in part)
			stored = {path.name.split(".")[0] for path in subfiles.iterdir()}
			self.assertLessEqual(used, stored, f"after push {date}")
			if not manifests_seen <= set(manifests):
				manifests_deleted = True
			manifests_seen.update(manifests)

		# Backups are deleted at random, so the newest (plain) one may have been deleted each time, but that's unlikely in 8 saves
		self.assertTrue(manifests_deleted)

		# After a manifest was deleted, only the subfiles the other manifests use are left, and no temporary files
		self.assertEqual(stored, used)
		self.assertEqual(list(directory.glob("*.tmp")), [])

		# And the backups that are left still rebuild
		for manifest in manifests:
			name = manifest.name[:-len(".json")]
			subprocess.run(
				[sys.executable, "sc4mpserver.py", "-s", str(self.server.path), "--restore-savegame", harness.DEFAULT_REGION, "0_8", name],
				cwd=str(self.server.code_path), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, timeout=60
			)
			restored = self.server.path / "_Backups" / "restores" / "savegames" / harness.DEFAULT_REGION / "0_8" / f"{name}.sc4"
			self.assertEqual(harness.md5(restored), pushed[name], name)


if __name__ == "__main__":
	unittest.main()
