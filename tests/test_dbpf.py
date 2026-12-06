"""
The DBPF reader and writer in core/dbpf.py, on real savegames from the server's default regions: reading the region view, and the
copies the server writes of a neighbour's savegame with its deals or connections changed. No server is started.
"""

import contextlib
import io
import random
import shutil
import struct
import tempfile
import unittest
import unittest.mock
import zipfile
from pathlib import Path

import harness
from core.dbpf import DBPF, SC4Savegame


def open_savegame(path):
	"""
	Opens a savegame without the line reading one prints.
	"""

	with contextlib.redirect_stdout(io.StringIO()):
		return SC4Savegame(str(path), error_callback=None)


def read_subfiles(path):
	"""
	Returns the stored bytes of every subfile of the savegame at `path`, by its IDs.
	"""

	with open_savegame(path) as savegame:
		subfiles = {}
		for entry in savegame.indexData:
			savegame.file.seek(entry['offset'])
			subfiles[(entry['typeID'], entry['groupID'], entry['instanceID'])] = savegame.file.read(entry['filesize'])
		return subfiles


class DBPFTest(unittest.TestCase):


	@classmethod
	def setUpClass(cls):

		# Real savegames, compressed by the game, from the server's default Hills region
		cls.directory = Path(tempfile.mkdtemp(prefix="sc4mp-test-"))
		cls.addClassCleanup(shutil.rmtree, cls.directory, ignore_errors=True)
		with zipfile.ZipFile(harness.REPOSITORY_PATH / "resources" / "Regions.zip") as regions:
			names = [name for name in regions.namelist() if name.startswith(f"{harness.DEFAULT_REGION}/") and name.endswith(".sc4")]
			for name in sorted(names)[:3]:
				regions.extract(name, cls.directory)
		cls.savegames = sorted((cls.directory / harness.DEFAULT_REGION).glob("*.sc4"))


	def decompress(self, compressed, length=None):
		"""
		Decompresses `compressed` (the data of a compressed subfile, without its header) with the reader of a real savegame. `length` is how many bytes it's told to read, by default all of them.
		"""

		if length is None:
			length = len(compressed)

		with open_savegame(self.savegames[0]) as savegame:
			real_file = savegame.file
			savegame.file = io.BytesIO(compressed)
			try:
				return savegame.decompress(length).getvalue()
			finally:
				savegame.file = real_file


	def copy(self, savegame):
		"""
		Returns a copy of `savegame` that the test can change.
		"""

		path = Path(tempfile.mkdtemp(prefix="sc4mp-test-", dir=self.directory)) / savegame.name
		shutil.copy(savegame, path)
		return path


	def test_region_view_is_read(self):
		"""
		Guards against the region view of a real savegame, which every push and neighbour sync reads, being misread or only partly read.
		"""

		for path in self.savegames:
			with open_savegame(path) as savegame:
				city = savegame.get_SC4ReadRegionalCity()
				size = savegame.get_subfile_header(harness.REGION_VIEW_SUBFILE)[2]

			self.assertEqual(city["citySizeX"], 4)
			self.assertEqual(city["tileXLocation"] % 4, 0)
			self.assertEqual(city["cityName"], "New City")
			self.assertEqual(city["mayorName"], "")	# nobody founded these yet

			# The version SC4 writes, whose connections and deals are read, and what was read of it is the whole subfile
			self.assertEqual((city["majorVersion"], city["minorVersion"]), (1, 13))
			self.assertIsNotNone(city["neighborDeals"])
			self.assertEqual(len(savegame.region_view_data), size)


	def test_compressed_data_reads_back(self):
		"""
		What `compress` writes is read back as it was, for lengths around the 4-byte and 112-byte steps it writes in.
		"""

		rng = random.Random(1)
		for length in list(range(0, 10)) + [111, 112, 113, 115, 116, 500]:
			data = bytes(rng.getrandbits(8) for _ in range(length))
			compressed = DBPF.compress(data)

			# The compression header: compressed size (with the header), compression ID, decompressed size
			self.assertEqual(struct.unpack_from("<L", compressed)[0], len(compressed))
			self.assertEqual(compressed[4:6], b"\x10\xfb")
			self.assertEqual(int.from_bytes(compressed[6:9], "big"), length)

			self.assertEqual(self.decompress(compressed[9:]), data, f"length {length}")


	def test_subfile_at_the_end_of_the_file_is_read(self):
		"""
		Guards against a subfile that's the last thing in its file raising a TypeError when there's no error callback, since the 9 bytes `decompress` reads past its end aren't there.
		"""

		data = b"region view " * 20
		compressed = DBPF.compress(data)

		# Told the subfile's size with its header, as the reader is
		self.assertEqual(self.decompress(compressed[9:], len(compressed)), data)


	def test_only_the_written_subfile_changes(self):
		"""
		A copy written with the region view replaced keeps every other subfile's bytes, so the city is the same apart from that.
		"""

		source = self.savegames[0]
		before = read_subfiles(source)
		destination = self.copy(source)

		with open_savegame(source) as savegame:
			city = savegame.get_SC4ReadRegionalCity()
			new_view = savegame.region_view_data[:-4] + b"\x01\x02\x03\x04"
			savegame.write_subfile(harness.REGION_VIEW_SUBFILE, new_view, str(destination))

		after = read_subfiles(destination)
		self.assertEqual(set(after), set(before))
		for key in before:
			if key[0] not in (harness.REGION_VIEW_SUBFILE, "e86b1eef"):	# the region view, and the directory with its new size
				self.assertEqual(after[key], before[key], key)

		with open_savegame(destination) as savegame:
			self.assertEqual(savegame.get_subfile_header(harness.REGION_VIEW_SUBFILE)[2], len(new_view))
			self.assertEqual(savegame.decompress_subfile(harness.REGION_VIEW_SUBFILE).getvalue()[:len(new_view)], new_view)
			self.assertEqual(savegame.get_SC4ReadRegionalCity()["tileXLocation"], city["tileXLocation"])


	def test_writing_again_replaces_what_was_written(self):
		"""
		Writing a copy of a copy replaces the subfile written the first time, instead of adding another one each time a neighbour saves.
		"""

		first = self.copy(self.savegames[1])
		with open_savegame(self.savegames[1]) as savegame:
			savegame.get_SC4ReadRegionalCity()
			savegame.write_SC4ReadRegionalCity(str(first))
		size = first.stat().st_size

		second = self.copy(self.savegames[1])
		with open_savegame(first) as savegame:
			savegame.get_SC4ReadRegionalCity()
			savegame.write_SC4ReadRegionalCity(str(second))

		self.assertEqual(second.stat().st_size, size)


	def test_deals_and_connections_are_written(self):
		"""
		A deal and a pending connection added to the region view are read back from the copy, and nothing else in it changes.
		"""

		source = self.savegames[2]
		destination = self.copy(source)
		deal = struct.pack("<HIiiiiqiiiiiiIII", 5, 0x4773ffe1, 12, 12, 1000, 1000, 151, 2, 16, 12, 0, 0, 0, 0, 0, 0) + struct.pack("<HI", 2, 0) + struct.pack("<I", 2)
		pending = struct.pack("<Lll", 0x5D9B0C5A, 16, 3) + b"\x01"

		with open_savegame(source) as savegame:
			city = savegame.get_SC4ReadRegionalCity()
			old_view = savegame.region_view_data
			city["neighborDeals"][1].append(deal)
			city["pendingConnections"].append(pending)
			savegame.write_SC4ReadRegionalCity(str(destination))

		with open_savegame(destination) as savegame:
			copied = savegame.get_SC4ReadRegionalCity()
			new_view = savegame.region_view_data

		self.assertEqual(copied["neighborDeals"][1][-1], deal)
		self.assertEqual(copied["pendingConnections"][-1], pending)
		self.assertEqual(SC4Savegame.get_neighbor_deal_tiles(deal), ((12, 12), (16, 12)))
		self.assertEqual(len(new_view), len(old_view) + len(deal) + len(pending))
		self.assertEqual(copied["cityName"], city["cityName"])


	def test_other_files_are_refused(self):
		"""
		Guards against a file that isn't a savegame (here a zip file) being read as one.
		"""

		path = self.directory / "not-a-savegame.sc4"
		path.write_bytes(b"PK\x03\x04" + bytes(200))
		with self.assertRaises(ValueError), contextlib.redirect_stdout(io.StringIO()):
			SC4Savegame(str(path), error_callback=None)


	def test_broken_file_is_closed(self):
		"""
		A file whose header or index can't be read is closed, since an open file can't be replaced on Windows (eg. by SC4).
		"""

		opened = []
		def record_open(*args, **kwargs):
			opened.append(open(*args, **kwargs))
			return opened[-1]

		path = self.directory / "truncated.sc4"
		path.write_bytes(self.savegames[0].read_bytes()[:40])	# in the middle of the header
		with self.assertRaises(Exception), contextlib.redirect_stdout(io.StringIO()), unittest.mock.patch("core.dbpf.open", record_open, create=True):
			SC4Savegame(str(path), error_callback=None)
		self.assertEqual(len(opened), 1)
		self.assertTrue(opened[0].closed)


	def test_huge_decompressed_data_is_refused(self):
		"""
		Data that would decompress to more than `MAX_DECOMPRESSED_SIZE` (a few bytes repeated over and over) is refused instead of filling the memory.
		"""

		# Four plain bytes, then long copies of the last bytes, each adding 1,028 bytes for 4 bytes of compressed data
		compressed = bytes([0xE0]) + b"abcd" + bytes([0xCC, 0x00, 0x00, 0xFF]) * 5000
		with self.assertRaises(ValueError):
			self.decompress(compressed)


if __name__ == "__main__":
	unittest.main()
