"""
Syncing neighbours: when a city is pushed, the server gives its neighbours' savegames their deals with it and their end of its
connections, like SC4 does when it saves a city (see `RegionsManager.sync_neighbors`).

The cities of the default region are 4 tiles wide, so deals here use tiles that aren't the cities' top left ones, as the game's do.
"""

import contextlib
import io
import os
import random
import shutil
import struct
import tempfile
import unittest
import unittest.mock
from pathlib import Path

import harness
from core.dbpf import SC4Savegame

BUY_POWER = 0x4773ffe0
SELL_POWER = 0x4773ffe1
BUY_WATER = 0x4773ffe2
SELL_WATER = 0x4773ffe3
OPPOSITES = {BUY_POWER: SELL_POWER, SELL_POWER: BUY_POWER, BUY_WATER: SELL_WATER, SELL_WATER: BUY_WATER}

ROAD = 2
POWER = 4

CITY_CELLS = 256	# a city 4 tiles wide is 256 cells wide


def read_region_view(path):
	"""
	The region view of a savegame (see `SC4Savegame.get_SC4ReadRegionalCity`).
	"""

	with contextlib.redirect_stdout(io.StringIO()):
		with SC4Savegame(str(path), error_callback=None) as savegame:
			return savegame.get_SC4ReadRegionalCity()


def deal_record(deal_type, other_tile, city_tile, amount=1000, price=151):
	"""
	A deal as SC4 saves it in a region view, from the side of the city at `city_tile`.
	"""

	return struct.pack("<HIiiiiqiiiiiiIII", 5, deal_type, other_tile[0], other_tile[1], amount, amount, price, 2, city_tile[0], city_tile[1], 1000, 0, amount, 2451590, 2451589, 2451954) + struct.pack("<HI", 2, 0) + struct.pack("<I", 2451590)


def connection_record(connection_type, x, z):
	"""
	A connection as SC4 saves it in a region view, with no properties.
	"""

	return struct.pack("<HLlliiB", 1, connection_type, x, z, 0, 0, 0) + struct.pack("<HL", 2, 0)


def replace_lists(path, connections=None, pending=None, deals=None):
	"""
	Returns the region view data of the savegame at `path` with its connections (as `(type, x, z)`), pending connection changes
	(as `(type, x, z, added)`) and deals (as records, all in SC4's second list, as it saves them) replaced. `None` keeps a list.
	"""

	with contextlib.redirect_stdout(io.StringIO()):
		with SC4Savegame(str(path), error_callback=None) as savegame:
			view = savegame.get_SC4ReadRegionalCity()
			data = savegame.region_view_data
			pending_start, pending_end = savegame.pending_connections_range
			deals_start, deals_end = savegame.neighbor_deals_range

	# The connection list is just before the pending changes: its count, then its records
	connections_start = pending_start - 4
	if view["neighborConnections"]:
		first = struct.pack("<HLll", 1, *view["neighborConnections"][0])
		connections_start = data.rindex(first, 0, pending_start) - 4
	if struct.unpack_from("<L", data, connections_start)[0] != len(view["neighborConnections"]):
		raise AssertionError("Unable to find the connection list in the region view.")

	new_connections = data[connections_start:pending_start]
	if connections is not None:
		new_connections = struct.pack("<L", len(connections)) + b"".join(connection_record(*connection) for connection in connections)
	new_pending = data[pending_start:pending_end]
	if pending is not None:
		new_pending = struct.pack("<L", len(pending)) + b"".join(struct.pack("<IiiB", *change) for change in pending)
	new_deals = data[deals_start:deals_end]
	if deals is not None:
		new_deals = struct.pack("<L", 0) + struct.pack("<L", len(deals)) + b"".join(deals)

	return data[:connections_start] + new_connections + new_pending + data[pending_end:deals_start] + new_deals + data[deals_end:]


class SyncTestCase(harness.ServerTestCase):
	"""
	What the tests of syncing neighbours use.
	"""

	server_config = {"RULES": {"claim_duration": 0}}	# so a test can take over another mayor's city right away


	def city(self, tile, date, connections=None, pending=None, deals=None, mayor=None):
		"""
		A savegame of the city at `tile`, made from the server's savegame of it, with its lists replaced (see `edit_lists`).
		"""

		path = self.temporary_directory() / "city.sc4"
		harness.make_savegame(self.server.savegame_path(*tile), path, date=date, mayor=mayor)
		data = replace_lists(path, connections, pending, deals)
		return harness.make_savegame(path, path, mode=None, date=None, edit=lambda _: data)


	def view(self, tile):
		"""
		The region view of the server's savegame of the city at `tile`.
		"""

		return read_region_view(self.server.savegame_path(*tile))


	def deals_between(self, tile, other_tile):
		"""
		The types of the deals in the server's savegame of the city at `tile` with the city at `other_tile`, from its side.
		"""

		deals = set()
		view = self.view(tile)
		for deal in view["neighborDeals"][0] + view["neighborDeals"][1]:
			deal_type = struct.unpack_from("<I", deal, 2)[0]
			deal_tiles = SC4Savegame.get_neighbor_deal_tiles(deal)
			in_city = [self.in_city(deal_tile, tile) for deal_tile in deal_tiles]
			in_other = [self.in_city(deal_tile, other_tile) for deal_tile in deal_tiles]
			if in_city[1] and in_other[0]:
				deals.add(deal_type)	# (other, city) as written
			elif in_city[0] and in_other[1]:
				deals.add(OPPOSITES.get(deal_type, deal_type))
		return deals


	@staticmethod
	def in_city(deal_tile, tile):
		return tile[0] <= deal_tile[0] < tile[0] + 4 and tile[1] <= deal_tile[1] < tile[1] + 4


	def pending(self, tile):
		return [struct.unpack("<IiiB", change) for change in self.view(tile)["pendingConnections"]]


	def claim(self, user, tile):
		"""
		Claims the city at `tile` for `user`, without connections or deals.
		"""

		self.assertEqual(self.server.push(user, [self.city(tile, 1, connections=[], pending=[], deals=[])]), "ok")


class ConcurrentPushTest(SyncTestCase):
	"""
	Players pushing neighbouring cities at the same moment. Each push reads and writes the region database and the neighbours'
	savegames, so the server stores them one after another (see `RegionsManager`), and nothing one of them changes is lost.
	"""


	def test_neighbours_pushed_at_the_same_moment(self):
		"""
		Two mayors save neighbouring cities at the same moment, from the server's savegames: Alpha sells power to Bravo, and Bravo
		builds a road to Alpha. Whichever is stored first, both are, and each city gets what the other did.
		"""

		alpha, bravo = (0, 0), (4, 0)
		alpha_tile, bravo_tile = (3, 1), (4, 1)
		self.claim("together-alpha", alpha)
		self.claim("together-bravo", bravo)
		alpha_base = harness.md5(self.server.savegame_path(*alpha))
		bravo_base = harness.md5(self.server.savegame_path(*bravo))

		sell = deal_record(SELL_POWER, bravo_tile, alpha_tile)
		alpha_push = self.city(alpha, 2, connections=[(POWER, CITY_CELLS, 100)], pending=[], deals=[sell])
		bravo_push = self.city(bravo, 2, connections=[(ROAD, -1, 110)], pending=[], deals=[])
		results = harness.at_once(
			lambda: self.server.push("together-alpha", [alpha_push], base_hashcodes=[alpha_base]),
			lambda: self.server.push("together-bravo", [bravo_push], base_hashcodes=[bravo_base]),
		)
		self.assertEqual(results, ["ok", "ok"])

		self.assertEqual(self.deals_between(alpha, bravo), {SELL_POWER})
		self.assertEqual(self.deals_between(bravo, alpha), {BUY_POWER})
		self.assertIn((ROAD, CITY_CELLS, 110, 1), self.pending(alpha))
		self.assertIn((POWER, -1, 100, 1), self.pending(bravo))
		self.check_region_database({alpha: "together-alpha", bravo: "together-bravo"})


	def test_burst_of_pushes_and_neighbour_syncs(self):
		"""
		The mayors of a row of cities claim them and save them again and again, all at the same moment, each time making and
		cancelling deals with both neighbours. By the time a push is stored, the neighbours may have changed the city since it was
		made. Every push goes through, each pair of neighbours agrees on its deals, every city has its mayor's last save, and the
		region database matches the savegames.
		"""

		cities = [(0, 8), (4, 8), (8, 8), (12, 8)]
		users = {city: f"burst-{city[0]}" for city in cities}
		randomness = random.Random(452)

		for date in range(1, 4):

			# Every mayor makes their push from the server's savegame, before any of them is sent
			pushes = []
			for index, city in enumerate(cities):
				connections = []
				deals = []
				for neighbour in cities[index - 1:index] + cities[index + 1:index + 2]:
					east = neighbour[0] > city[0]
					edge_x = -1
					city_x, neighbour_x = city[0], city[0] - 1
					if east:
						edge_x = CITY_CELLS
						city_x, neighbour_x = city[0] + 3, city[0] + 4
					connections.append((POWER, edge_x, 60 + min(city[0], neighbour[0])))
					for deal_type in randomness.sample([BUY_POWER, SELL_WATER], randomness.randint(0, 2)):
						deals.append(deal_record(deal_type, (neighbour_x, 9), (city_x, 9)))
				base = harness.md5(self.server.savegame_path(*city))
				push = self.city(city, date, connections=connections, pending=[], deals=deals)
				pushes.append(lambda city=city, push=push, base=base: self.server.push(users[city], [push], base_hashcodes=[base]))

			with self.subTest(date=date):
				self.assertEqual(harness.at_once(*pushes), ["ok"] * len(cities))

		for city, neighbour in zip(cities, cities[1:]):
			self.assertEqual(self.deals_between(city, neighbour), {OPPOSITES[deal_type] for deal_type in self.deals_between(neighbour, city)})
		for city in cities:
			self.assertEqual(self.date(city), 3)
		self.check_region_database(users)


	def date(self, tile):
		"""
		The simulation date of the server's savegame of the city at `tile`, as `harness.make_savegame` writes it.
		"""

		with contextlib.redirect_stdout(io.StringIO()):
			with SC4Savegame(str(self.server.savegame_path(*tile)), error_callback=None) as savegame:
				return struct.unpack("<L", savegame.decompress_subfile(harness.DATE_SUBFILE).read()[-4:])[0]


	def check_region_database(self, users):
		"""
		Checks that each city in `users` (by tile) is its mayor's, and that the region database lists every savegame of the region
		with the md5 it has on disk, and no other.
		"""

		database = self.server.region_database()
		for tile, user in users.items():
			self.assertEqual(database[f"{tile[0]}_{tile[1]}"]["owner"], harness.hash_user_id(user))

		listed = {}
		for entry in database.values():
			if entry and entry.get("filename"):
				listed[entry["filename"]] = entry["hashcode"]
		on_disk = {path.name: harness.md5(path) for path in (self.server.path / "Regions" / harness.DEFAULT_REGION).glob("*.sc4")}
		self.assertEqual(on_disk, listed)


class SyncTest(SyncTestCase):
	"""
	Each test uses its own pair of cities side by side, so they don't affect each other.
	"""


	def test_new_connection_reaches_neighbour(self):

		alpha, bravo = (0, 0), (4, 0)
		self.claim("sync-bravo-1", bravo)

		# Alpha builds a road to Bravo's west edge
		self.assertEqual(self.server.push("sync-alpha-1", [self.city(alpha, 1, connections=[(ROAD, CITY_CELLS, 100)], pending=[], deals=[])]), "ok")

		# So SC4 builds Bravo's end when Bravo is next loaded
		self.assertIn((ROAD, -1, 100, 1), self.pending(bravo))


	def test_removed_connection_reaches_neighbour(self):

		alpha, bravo = (0, 4), (4, 4)
		self.claim("sync-bravo-2", bravo)
		self.assertEqual(self.server.push("sync-alpha-2", [self.city(alpha, 1, connections=[(POWER, CITY_CELLS, 120)], pending=[], deals=[])]), "ok")
		self.assertIn((POWER, -1, 120, 1), self.pending(bravo))

		# Bravo loads the server's savegame (SC4 builds its end of the power line), then its mayor deletes that end and saves
		base = harness.md5(self.server.savegame_path(*bravo))
		self.assertEqual(self.server.push("sync-bravo-2", [self.city(bravo, 2, connections=[], pending=[], deals=[])], base_hashcodes=[base]), "ok")

		# So Alpha's end goes too, instead of SC4 building Bravo's again from it
		self.assertIn((POWER, CITY_CELLS, 120, 0), self.pending(alpha))


	def test_cancel_wins_over_neighbours_older_deal(self):
		"""
		Alpha cancels its deal while Bravo, which still has it, saves first with a new deal: the server writes Bravo's deals
		into Alpha's savegame, but Alpha's push started from before that, and Alpha changed the deals, so the cancel is synced.
		"""

		alpha, bravo = (0, 8), (4, 8)
		alpha_tile, bravo_tile = (3, 9), (4, 9)	# the tiles at each end of the connection, not the cities' top left ones
		self.claim("sync-bravo-3", bravo)

		# Alpha sells power to Bravo
		sell = deal_record(SELL_POWER, bravo_tile, alpha_tile)
		self.assertEqual(self.server.push("sync-alpha-3", [self.city(alpha, 1, connections=[(POWER, CITY_CELLS, 140)], pending=[], deals=[sell])]), "ok")
		self.assertEqual(self.deals_between(bravo, alpha), {BUY_POWER})
		alpha_base = harness.md5(self.server.savegame_path(*alpha))

		# Bravo, which has the deal, saves (from the server's savegame) after buying water from Alpha too
		bravo_base = harness.md5(self.server.savegame_path(*bravo))
		buy = deal_record(BUY_POWER, alpha_tile, bravo_tile)
		buy_water = deal_record(BUY_WATER, alpha_tile, bravo_tile)
		self.assertEqual(self.server.push("sync-bravo-3", [self.city(bravo, 2, connections=[(POWER, -1, 140)], pending=[], deals=[buy, buy_water])], base_hashcodes=[bravo_base]), "ok")
		self.assertNotEqual(harness.md5(self.server.savegame_path(*alpha)), alpha_base)

		# Alpha cancels, from the savegame it loaded before Bravo's save
		self.assertEqual(self.server.push("sync-alpha-3", [self.city(alpha, 2, connections=[(POWER, CITY_CELLS, 140)], pending=[], deals=[])], base_hashcodes=[alpha_base]), "ok")

		self.assertEqual(self.deals_between(alpha, bravo), set())
		self.assertEqual(self.deals_between(bravo, alpha), set())


	def test_neighbours_new_deal_kept_when_mayor_didnt_see_it(self):
		"""
		Bravo makes a deal with Alpha while Alpha is open: Alpha's next push, from before that, has no deal with Bravo, but its
		mayor didn't cancel it, so the server keeps it.
		"""

		alpha, bravo = (0, 12), (4, 12)
		alpha_tile, bravo_tile = (3, 13), (4, 13)
		self.claim("sync-alpha-4", alpha)
		alpha_base = harness.md5(self.server.savegame_path(*alpha))

		buy = deal_record(BUY_POWER, alpha_tile, bravo_tile)
		bravo_base = harness.md5(self.server.savegame_path(*bravo))
		self.assertEqual(self.server.push("sync-bravo-4", [self.city(bravo, 1, connections=[(POWER, -1, 150)], pending=[], deals=[buy])], base_hashcodes=[bravo_base]), "ok")
		self.assertEqual(self.deals_between(alpha, bravo), {SELL_POWER})

		self.assertEqual(self.server.push("sync-alpha-4", [self.city(alpha, 2, connections=[(POWER, CITY_CELLS, 150)], pending=[], deals=[])], base_hashcodes=[alpha_base]), "ok")

		self.assertEqual(self.deals_between(alpha, bravo), {SELL_POWER})
		self.assertEqual(self.deals_between(bravo, alpha), {BUY_POWER})


	def test_older_launcher(self):
		"""
		A launcher that doesn't send what the game loaded (0.9.x): pushes still go through, and the neighbour still gets the deals.
		"""

		alpha, bravo = (0, 16), (4, 16)
		alpha_tile, bravo_tile = (3, 17), (4, 17)
		self.claim("sync-bravo-5", bravo)

		sell = deal_record(SELL_POWER, bravo_tile, alpha_tile)
		self.assertEqual(self.server.push("sync-alpha-5", [self.city(alpha, 1, connections=[(POWER, CITY_CELLS, 160)], pending=[], deals=[sell])]), "ok")
		self.assertEqual(self.deals_between(bravo, alpha), {BUY_POWER})

		self.assertEqual(self.server.push("sync-alpha-5", [self.city(alpha, 2, connections=[(POWER, CITY_CELLS, 160)], pending=[], deals=[sell])]), "ok")
		self.assertEqual(self.deals_between(bravo, alpha), {BUY_POWER})


	def test_rapid_saves_and_deal_changes(self):
		"""
		Both mayors save over and over, making and cancelling deals, sometimes from an older savegame than the server's (they
		had the city open while the other saved). The two savegames must always agree on their deals, every push must go
		through, and a mayor who changes the deals from the server's savegame must get them.
		"""

		alpha, bravo = (0, 20), (4, 20)
		alpha_tile, bravo_tile = (3, 21), (4, 21)
		tiles = {alpha: (alpha_tile, bravo_tile), bravo: (bravo_tile, alpha_tile)}
		edges = {alpha: [(POWER, CITY_CELLS, 170), (ROAD, CITY_CELLS, 180)], bravo: [(POWER, -1, 170), (ROAD, -1, 180)]}
		users = {alpha: "sync-alpha-6", bravo: "sync-bravo-6"}
		other = {alpha: bravo, bravo: alpha}
		self.claim(users[alpha], alpha)
		self.claim(users[bravo], bravo)

		randomness = random.Random(308)
		loaded = {city: harness.md5(self.server.savegame_path(*city)) for city in (alpha, bravo)}
		for step in range(40):

			city = randomness.choice((alpha, bravo))
			city_tile, other_tile = tiles[city]
			deals = sorted(randomness.sample([BUY_POWER, SELL_WATER], randomness.randint(0, 2)))

			# From the server's savegame, or from the one loaded earlier (the city was open while the other mayor saved)
			current = randomness.random() < 0.6
			if current:
				loaded[city] = harness.md5(self.server.savegame_path(*city))

			records = [deal_record(deal_type, other_tile, city_tile) for deal_type in deals]
			push = self.city(city, step + 2, connections=edges[city], pending=[], deals=records)
			with self.subTest(step=step, city=city, deals=deals, current=current):
				self.assertEqual(self.server.push(users[city], [push], base_hashcodes=[loaded[city]]), "ok")

				# The two savegames agree on their deals
				own = self.deals_between(city, other[city])
				theirs = {OPPOSITES[deal_type] for deal_type in self.deals_between(other[city], city)}
				self.assertEqual(own, theirs)

				# What the mayor made from the server's savegame stands
				if current:
					self.assertEqual(own, set(deals))

			# The mayor goes on playing from what they just saved
			loaded[city] = harness.md5(self.server.savegame_path(*city))


	def test_unchanged_deal_doesnt_rewrite_neighbour(self):
		"""
		The two cities' records of the same deal differ (one buys, the other sells, and the tiles are swapped), so a push with a
		deal the neighbour already has mustn't rewrite the neighbour's savegame.
		"""

		alpha, bravo = (8, 4), (12, 4)
		alpha_tile, bravo_tile = (11, 5), (12, 5)
		self.claim("sync-bravo-8", bravo)

		sell = deal_record(SELL_POWER, bravo_tile, alpha_tile)
		self.assertEqual(self.server.push("sync-alpha-8", [self.city(alpha, 1, connections=[(POWER, CITY_CELLS, 200)], pending=[], deals=[sell])]), "ok")
		self.assertEqual(self.deals_between(bravo, alpha), {BUY_POWER})

		# Bravo saves with its own record of the deal, then Alpha saves again, both from the server's savegames
		bravo_base = harness.md5(self.server.savegame_path(*bravo))
		alpha_base = harness.md5(self.server.savegame_path(*alpha))
		buy = deal_record(BUY_POWER, alpha_tile, bravo_tile)
		self.assertEqual(self.server.push("sync-bravo-8", [self.city(bravo, 2, connections=[(POWER, -1, 200)], pending=[], deals=[buy])], base_hashcodes=[bravo_base]), "ok")
		self.assertEqual(harness.md5(self.server.savegame_path(*alpha)), alpha_base)

		bravo_base = harness.md5(self.server.savegame_path(*bravo))
		self.assertEqual(self.server.push("sync-alpha-8", [self.city(alpha, 2, connections=[(POWER, CITY_CELLS, 200)], pending=[], deals=[sell])], base_hashcodes=[alpha_base]), "ok")
		self.assertEqual(harness.md5(self.server.savegame_path(*bravo)), bravo_base)


	def test_kept_city_sent_to_newer_launchers_only(self):
		"""
		When the server keeps something in a pushed city, the mayor's launcher is sent the city so it downloads it, but not an older
		launcher's (no base md5), which would replace the city's savegame while the game has it open.
		"""

		alpha, bravo = (8, 8), (12, 8)
		alpha_tile, bravo_tile = (11, 9), (12, 9)
		self.claim("sync-alpha-9", alpha)
		listener = self.server.subscribe("sync-alpha-9")
		self.addCleanup(listener.close)

		# Bravo buys power from Alpha while Alpha is open
		buy = deal_record(BUY_POWER, alpha_tile, bravo_tile)
		bravo_base = harness.md5(self.server.savegame_path(*bravo))
		self.assertEqual(self.server.push("sync-bravo-9", [self.city(bravo, 1, connections=[(POWER, -1, 210)], pending=[], deals=[buy])], base_hashcodes=[bravo_base]), "ok")

		# Alpha saves from an older launcher without the deal, which is kept, and a new road, which is synced to Bravo after
		self.assertEqual(self.server.push("sync-alpha-9", [self.city(alpha, 2, connections=[(POWER, CITY_CELLS, 210), (ROAD, CITY_CELLS, 220)], pending=[], deals=[])]), "ok")
		self.assertEqual(self.deals_between(alpha, bravo), {SELL_POWER})
		alpha_user = harness.hash_user_id("sync-alpha-9")
		listener.wait_for("save", coords=[12, 8], user_id=alpha_user)
		self.assertEqual([event for event in listener.events if event.get("event") == "save" and event.get("coords") == [8, 8] and event.get("user_id") == alpha_user], [])

		# Bravo buys water too, and Alpha saves again, from a newer launcher, from before that
		alpha_base = harness.md5(self.server.savegame_path(*alpha))
		bravo_base = harness.md5(self.server.savegame_path(*bravo))
		buy_water = deal_record(BUY_WATER, alpha_tile, bravo_tile)
		self.assertEqual(self.server.push("sync-bravo-9", [self.city(bravo, 2, connections=[(POWER, -1, 210), (ROAD, -1, 220)], pending=[], deals=[buy, buy_water])], base_hashcodes=[bravo_base]), "ok")
		sell = deal_record(SELL_POWER, bravo_tile, alpha_tile)
		self.assertEqual(self.server.push("sync-alpha-9", [self.city(alpha, 3, connections=[(POWER, CITY_CELLS, 210), (ROAD, CITY_CELLS, 220)], pending=[], deals=[sell])], base_hashcodes=[alpha_base]), "ok")
		self.assertEqual(self.deals_between(alpha, bravo), {SELL_POWER, SELL_WATER})
		listener.wait_for("save", coords=[8, 8], user_id=alpha_user)


	def test_reclaimed_tile_doesnt_keep_previous_citys_deals(self):
		"""
		A mayor who takes over a tile pushes their own city, so the deals the server made with the previous city aren't kept in it.
		"""

		alpha, bravo = (8, 12), (12, 12)
		alpha_tile, bravo_tile = (11, 13), (12, 13)
		self.claim("sync-alpha-10", alpha)

		buy = deal_record(BUY_POWER, alpha_tile, bravo_tile)
		bravo_base = harness.md5(self.server.savegame_path(*bravo))
		self.assertEqual(self.server.push("sync-bravo-10", [self.city(bravo, 1, connections=[(POWER, -1, 230)], pending=[], deals=[buy])], base_hashcodes=[bravo_base]), "ok")
		self.assertEqual(self.deals_between(alpha, bravo), {SELL_POWER})

		# Another mayor takes over Alpha's tile with their city, which has no deals
		self.assertEqual(self.server.push("sync-charlie-10", [self.city(alpha, 3, connections=[], pending=[], deals=[], mayor="Charlie")]), "ok")

		self.assertEqual(self.deals_between(alpha, bravo), set())
		self.assertEqual(self.deals_between(bravo, alpha), set())


	def test_removed_connection_not_brought_back_by_older_launcher(self):
		"""
		Bravo loads its savegame with a connection waiting for it (SC4 builds it), its mayor removes it and saves from an older
		launcher, which doesn't send what the game loaded: the server mustn't make the connection wait for Bravo again.
		"""

		alpha, bravo = (8, 16), (12, 16)
		self.claim("sync-bravo-11", bravo)
		self.assertEqual(self.server.push("sync-alpha-11", [self.city(alpha, 1, connections=[(ROAD, CITY_CELLS, 240)], pending=[], deals=[])]), "ok")
		self.assertIn((ROAD, -1, 240, 1), self.pending(bravo))

		self.assertEqual(self.server.push("sync-bravo-11", [self.city(bravo, 2, connections=[], pending=[], deals=[])]), "ok")
		self.assertNotIn((ROAD, -1, 240, 1), self.pending(bravo))


	def test_push_found_after_something_was_kept(self):
		"""
		The server keeps a deal in Alpha's push, and Alpha's mayor goes on playing from the savegame they pushed: their next push
		started from it, so it's found, and the power line they removed since is removed from Bravo too.
		"""

		alpha, bravo = (16, 0), (20, 0)
		alpha_tile, bravo_tile = (19, 1), (20, 1)
		self.claim("sync-bravo-12", bravo)
		self.assertEqual(self.server.push("sync-alpha-12", [self.city(alpha, 1, connections=[(POWER, CITY_CELLS, 250)], pending=[], deals=[])]), "ok")
		alpha_base = harness.md5(self.server.savegame_path(*alpha))

		# Bravo buys power from Alpha while Alpha is open, so the deal is kept in Alpha's next push
		buy = deal_record(BUY_POWER, alpha_tile, bravo_tile)
		bravo_base = harness.md5(self.server.savegame_path(*bravo))
		self.assertEqual(self.server.push("sync-bravo-12", [self.city(bravo, 2, connections=[(POWER, -1, 250)], pending=[], deals=[buy])], base_hashcodes=[bravo_base]), "ok")
		push = self.city(alpha, 2, connections=[(POWER, CITY_CELLS, 250)], pending=[], deals=[])
		pushed = harness.md5(push)
		self.assertEqual(self.server.push("sync-alpha-12", [push], base_hashcodes=[alpha_base]), "ok")
		self.assertNotEqual(harness.md5(self.server.savegame_path(*alpha)), pushed)

		# Alpha removes the power line, from the savegame it pushed
		self.assertEqual(self.server.push("sync-alpha-12", [self.city(alpha, 3, connections=[], pending=[], deals=[])], base_hashcodes=[pushed]), "ok")
		self.assertIn((POWER, -1, 250, 0), self.pending(bravo))
		self.assertEqual(self.deals_between(alpha, bravo), {SELL_POWER})


	def test_absurd_deals_not_synced(self):
		"""
		A deal with an amount or price no real city has, or that isn't the size of a real one (a broken or malicious savegame), isn't
		copied into the neighbour's savegame.
		"""

		alpha, bravo = (16, 4), (20, 4)
		alpha_tile, bravo_tile = (19, 5), (20, 5)
		self.claim("sync-bravo-13", bravo)

		# The amount at 50 only, and a deal with a property (a value of 4 bytes), which the region view can still be read with
		sell = deal_record(SELL_POWER, bravo_tile, alpha_tile)
		late_amount = sell[:50] + struct.pack("<i", 2000000) + sell[54:]
		with_property = sell[:66] + struct.pack("<HI", 2, 1) + bytes(12) + bytes([3, 0, 0, 0]) + bytes(4) + sell[72:]

		absurd = [deal_record(SELL_POWER, bravo_tile, alpha_tile, amount=2000000), deal_record(SELL_POWER, bravo_tile, alpha_tile, amount=-1), deal_record(SELL_POWER, bravo_tile, alpha_tile, price=-151), late_amount, with_property]
		for date, sell in enumerate(absurd, 1):
			with self.subTest(date=date):
				self.assertEqual(self.server.push("sync-alpha-13", [self.city(alpha, date, connections=[(POWER, CITY_CELLS, 60)], pending=[], deals=[sell])]), "ok")
				self.assertEqual(self.deals_between(bravo, alpha), set())

		sell = deal_record(SELL_POWER, bravo_tile, alpha_tile)
		self.assertEqual(self.server.push("sync-alpha-13", [self.city(alpha, len(absurd) + 1, connections=[(POWER, CITY_CELLS, 60)], pending=[], deals=[sell])]), "ok")
		self.assertEqual(self.deals_between(bravo, alpha), {BUY_POWER})


	def test_connections_synced_at_once_are_capped(self):
		"""
		No more than a whole border's worth of connection changes reach a neighbour from one push.
		"""

		alpha, bravo = (16, 8), (20, 8)
		self.claim("sync-bravo-14", bravo)
		connections = [(ROAD, CITY_CELLS, z) for z in range(CITY_CELLS)] + [(POWER, CITY_CELLS, z) for z in range(44)]
		self.assertEqual(self.server.push("sync-alpha-14", [self.city(alpha, 1, connections=connections, pending=[], deals=[])]), "ok")
		self.assertEqual(len(self.pending(bravo)), 256)


	def test_connection_change_replaces_waiting_one(self):
		"""
		A connection made and removed again before the neighbour is loaded leaves one change waiting for it, not one for each push.
		"""

		alpha, bravo = (16, 12), (20, 12)
		self.claim("sync-bravo-15", bravo)
		for date, connections, change in [(1, [(ROAD, CITY_CELLS, 70)], (ROAD, -1, 70, 1)), (2, [], (ROAD, -1, 70, 0)), (3, [(ROAD, CITY_CELLS, 70)], (ROAD, -1, 70, 1))]:
			with self.subTest(date=date):
				base = harness.md5(self.server.savegame_path(*alpha))
				self.assertEqual(self.server.push("sync-alpha-15", [self.city(alpha, date, connections=connections, pending=[], deals=[])], base_hashcodes=[base]), "ok")
				self.assertEqual(self.pending(bravo), [change])


	def test_broken_push_changes_nothing(self):
		"""
		A push the server can't store (here without a budget subfile) is refused before anything is changed: its neighbour
		doesn't get its new connection, and the city keeps its savegame.
		"""

		alpha, bravo = (8, 20), (12, 20)
		self.claim("sync-bravo-16", bravo)
		self.claim("sync-alpha-16", alpha)
		alpha_savegame = self.server.savegame_path(*alpha)
		alpha_md5 = harness.md5(alpha_savegame)
		bravo_md5 = harness.md5(self.server.savegame_path(*bravo))

		# The budget subfile's type ID is changed, so the savegame has no budget subfile
		push = self.city(alpha, 2, connections=[(ROAD, CITY_CELLS, 80)], pending=[], deals=[])
		budget_id = bytes.fromhex(harness.BUDGET_SUBFILE)[::-1]
		push.write_bytes(push.read_bytes().replace(budget_id, bytes(4)))

		self.assertNotEqual(self.server.push("sync-alpha-16", [push]), "ok")
		self.assertEqual(harness.md5(self.server.savegame_path(*bravo)), bravo_md5)
		self.assertEqual(self.server.savegame_path(*alpha), alpha_savegame)
		self.assertEqual(harness.md5(alpha_savegame), alpha_md5)


	def test_push_found_after_many_neighbour_syncs(self):
		"""
		Every push of Bravo that changes Alpha adds a backup of Alpha. The savegame Alpha's mayor loaded is still found after
		more than ten of them, so the power line they removed since is removed from Bravo too.
		"""

		alpha, bravo = (16, 16), (20, 16)
		self.claim("sync-bravo-17", bravo)
		self.assertEqual(self.server.push("sync-alpha-17", [self.city(alpha, 1, connections=[(POWER, CITY_CELLS, 90)], pending=[], deals=[])]), "ok")
		alpha_base = harness.md5(self.server.savegame_path(*alpha))

		# Bravo builds and removes a road to Alpha over and over, from the server's savegame each time
		for date in range(2, 14):
			connections = [(POWER, -1, 90)]
			if date % 2 == 0:
				connections.append((ROAD, -1, 91))
			alpha_md5 = harness.md5(self.server.savegame_path(*alpha))
			bravo_base = harness.md5(self.server.savegame_path(*bravo))
			self.assertEqual(self.server.push("sync-bravo-17", [self.city(bravo, date, connections=connections, pending=[], deals=[])], base_hashcodes=[bravo_base]), "ok")
			self.assertNotEqual(harness.md5(self.server.savegame_path(*alpha)), alpha_md5)

		# Alpha removes the power line, from the savegame it loaded before all that
		self.assertEqual(self.server.push("sync-alpha-17", [self.city(alpha, 2, connections=[], pending=[], deals=[])], base_hashcodes=[alpha_base]), "ok")
		self.assertIn((POWER, -1, 90, 0), self.pending(bravo))


	def test_neighbour_sent_to_newer_launchers_only(self):
		"""
		When the server changes a neighbour, its mayor's launcher is sent the city only if it's a newer one. An older launcher
		(it pushes without base md5s) would replace the savegame while the game may have it open.
		"""

		alpha, bravo = (16, 20), (20, 20)
		self.claim("sync-bravo-18", bravo)	# from an older launcher
		listener = self.server.subscribe("sync-bravo-18")
		self.addCleanup(listener.close)
		alpha_user = harness.hash_user_id("sync-alpha-18")

		# Alpha builds a road to Bravo. The chat message after it arrives after any event about the push
		self.assertEqual(self.server.push("sync-alpha-18", [self.city(alpha, 1, connections=[(ROAD, CITY_CELLS, 100)], pending=[], deals=[])]), "ok")
		self.server.chat("sync-alpha-18", "after the road")
		listener.wait_for("chat", message="after the road")
		self.assertEqual([event for event in listener.events if event.get("event") == "save" and event.get("coords") == list(bravo)], [])

		# Bravo pushes from a newer launcher, so the next change is sent
		base = harness.md5(self.server.savegame_path(*bravo))
		self.assertEqual(self.server.push("sync-bravo-18", [self.city(bravo, 2, connections=[(ROAD, -1, 100)], pending=[], deals=[])], base_hashcodes=[base]), "ok")
		self.assertEqual(self.server.push("sync-alpha-18", [self.city(alpha, 2, connections=[(ROAD, CITY_CELLS, 100), (ROAD, CITY_CELLS, 101)], pending=[], deals=[])]), "ok")
		listener.wait_for("save", coords=list(bravo), user_id=alpha_user)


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


class MoreSyncTest(SyncTestCase):
	"""
	Like `SyncTest`, with a server of its own, since every pair of cities of the default region is used there.
	"""


	def test_kept_change_replaces_waiting_one(self):
		"""
		A connection change the server keeps in a push replaces the one still waiting in the push for the same connection, so
		the city doesn't get both.
		"""

		alpha, bravo = (0, 0), (4, 0)
		self.claim("merge-alpha-1", alpha)
		alpha_base = harness.md5(self.server.savegame_path(*alpha))

		# Bravo builds a road to Alpha while Alpha is open
		bravo_base = harness.md5(self.server.savegame_path(*bravo))
		self.assertEqual(self.server.push("merge-bravo-1", [self.city(bravo, 1, connections=[(ROAD, -1, 100)], pending=[], deals=[])], base_hashcodes=[bravo_base]), "ok")
		self.assertEqual(self.pending(alpha), [(ROAD, CITY_CELLS, 100, 1)])

		# Alpha's push still has a removal of that road waiting
		self.assertEqual(self.server.push("merge-alpha-1", [self.city(alpha, 2, connections=[], pending=[(ROAD, CITY_CELLS, 100, 0)], deals=[])], base_hashcodes=[alpha_base]), "ok")
		self.assertEqual(self.pending(alpha), [(ROAD, CITY_CELLS, 100, 1)])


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


if __name__ == "__main__":
	unittest.main()
