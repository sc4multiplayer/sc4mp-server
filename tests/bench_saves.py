"""A benchmark of save pushes: several players saving their cities every so often, like the launcher's autosave, while each of the other players downloads every city that's saved, like the launcher does when it gets a `save` event.

Run it from the repository's folder with:

	python tests/bench_saves.py
	python tests/bench_saves.py --players 8 --saves 10 --interval 3 --size 2

It isn't one of the tests (`unittest discover` only runs the `test_*.py` files), since it takes a while and only prints numbers. Run it before and after a change to compare them.

The players save their cities every `--interval` seconds instead of every minute, so a run takes less time but the server handles the saves of many more players. Each push has the player's city and one of its neighbours, like the pushes of the launcher, which also sends the neighbours the game rewrote. The savegames are padded to `--size` MB, the size of a big city's savegame.

The server's CPU time and memory use are read from `/proc`, so it only runs on Linux, unless `psutil` is installed.
"""

import os
import statistics
import sys
import threading
import time
from argparse import ArgumentParser

import harness

try:
	import psutil
except ImportError:
	psutil = None

SAMPLE_INTERVAL = 0.05	# seconds between the samples of the server's memory use
QUIET_TIME = 3	# seconds without a push or download before the server is considered done with them

CITY_SIZE = 4	# tiles. The default region's cities are all large
MAX_PLAYERS = 12	# the default region is 6 by 6 cities, and each player uses a column of 3 of them (see `Player.__init__`)

# `harness.make_savegame` redirects the output while it reads a savegame, which isn't thread-safe, so the players make theirs one at a time
savegame_lock = threading.Lock()


def parse_args():

	parser = ArgumentParser(description="Simulates players saving their cities on a test server, and prints the server's CPU time and memory use.")
	parser.add_argument("--players", type=int, default=8, help=f"how many players save cities (at most {MAX_PLAYERS})")
	parser.add_argument("--saves", type=int, default=10, help="how many times each player saves")
	parser.add_argument("--interval", type=float, default=3, help="seconds between the saves of each player")
	parser.add_argument("--size", type=float, default=2, help="size of each savegame in MB")
	parser.add_argument("--no-downloads", action="store_true", help="don't download the cities the other players save")

	args = parser.parse_args()
	if not 1 <= args.players <= MAX_PLAYERS:
		parser.error(f"--players must be from 1 to {MAX_PLAYERS}")

	return args


class ProcessMonitor(threading.Thread):
	"""Samples the memory use of a process until it's stopped, and reads its CPU time."""


	def __init__(self, pid):

		super().__init__(daemon=True)

		self.pid = pid
		self.running = True
		self.samples = []	# resident memory in bytes

		if psutil is not None:
			self.process = psutil.Process(pid)


	def run(self):

		while self.running:
			self.samples.append(self.memory())
			time.sleep(SAMPLE_INTERVAL)


	def stop(self):

		self.running = False
		self.join()


	def cpu_time(self):
		"""Returns the seconds of CPU time the process used so far in all of its threads, as user time and system time (eg. reading and writing files, and sending and receiving data)."""

		if psutil is not None:
			times = self.process.cpu_times()
			return times.user, times.system

		with open(f"/proc/{self.pid}/stat") as file:
			fields = file.read().rsplit(")", 1)[1].split()
		return int(fields[11]) / os.sysconf("SC_CLK_TCK"), int(fields[12]) / os.sysconf("SC_CLK_TCK")	# utime and stime


	def memory(self):
		"""Returns the resident memory of the process in bytes."""

		if psutil is not None:
			return self.process.memory_info().rss

		with open(f"/proc/{self.pid}/status") as file:
			for line in file:
				if line.startswith("VmRSS:"):
					return int(line.split()[1]) * 1024
		return 0


class Player(threading.Thread):
	"""A player who saves a city every `interval` seconds, and downloads the cities the other players save."""


	def __init__(self, server, number, args, directory, delay):

		super().__init__(daemon=True)

		self.server = server
		self.user_id = f"bench-player-{number}"
		self.args = args
		self.directory = directory
		self.delay = delay	# seconds to wait before the first save, so the players don't all save at once

		# Each player has a city at the top or the bottom of a column of the default region, and pushes it with the city between them
		self.x = (number % 6) * CITY_SIZE
		self.y = (number // 6) * 2 * CITY_SIZE
		self.neighbour_y = CITY_SIZE

		self.push_times = []	# seconds each push took
		self.results = []	# what the server answered to each push
		self.downloads = 0
		self.errors = []
		self.last_activity = time.time()

		self.subscription = None
		self.listener = None
		self.running = True


	def run(self):

		try:

			if not self.args.no_downloads:
				self.subscription = harness.Subscription(self.server, self.user_id)
				self.listener = threading.Thread(target=self.listen, daemon=True)
				self.listener.start()

			# The server's savegame of the player's city is replaced by the first push, so it's copied first
			self.template = self.directory / f"{self.user_id}-template.sc4"
			with savegame_lock:
				harness.make_savegame(self.server.savegame_path(self.x, self.y), self.template)
			neighbour = self.savegame(self.server.savegame_path(self.x, self.neighbour_y), "neighbour.sc4", date=None, mode=None)

			start = time.time() + self.delay
			for save in range(self.args.saves):
				time.sleep(max(0, start + save * self.args.interval - time.time()))
				city = self.savegame(self.template, "city.sc4", date=save + 2, city=f"Benchmark {self.user_id}", mayor=self.user_id)
				push_start = time.time()
				self.results.append(self.server.push(self.user_id, [city, neighbour]))
				self.push_times.append(time.time() - push_start)
				self.last_activity = time.time()

		except Exception as e:

			self.errors.append(repr(e))


	def savegame(self, template, name, **values):
		"""Makes a savegame like `template` (see `harness.make_savegame`), padded to the size of a big city's savegame."""

		path = self.directory / f"{self.user_id}-{name}"
		with savegame_lock:
			harness.make_savegame(template, path, **values)
		padding = int(self.args.size * 1000000) - path.stat().st_size
		if padding > 0:
			with open(path, "ab") as file:
				file.write(os.urandom(padding))	# after the index, so the server reads the savegame as before
		return path


	def listen(self):
		"""Downloads each city another player saves, like the launcher: the regions file table, then the savegame."""

		while self.running:
			try:
				events = self.subscription.socket.events()
			except Exception as e:
				if self.running:
					self.errors.append(repr(e))
				return
			for event in events:
				if event.get("event") == "save" and self.running:
					try:
						self.download(event)
					except Exception as e:
						self.errors.append(repr(e))


	def download(self, event):

		with self.server.connect(self.user_id) as s:
			file_table = s.regions_table()
		relpath = f"{event['region']}/{event['filename']}"
		entries = [entry for entry in file_table if entry[2] == relpath]
		if entries:
			with self.server.connect(self.user_id) as s:
				for _, _, _, chunks in s.regions_data(entries):
					for _ in chunks:
						pass
			self.downloads += 1
		self.last_activity = time.time()


	def stop(self):

		self.running = False
		if self.subscription is not None:
			self.subscription.close()


def megabytes(size):

	return f"{size / 1000000:.1f} MB"


def main():

	args = parse_args()

	if psutil is None and not os.path.exists("/proc/self/stat"):
		sys.exit("This benchmark needs Linux, or the psutil module.")
	if harness.find_server_path() is None:
		sys.exit("No server to benchmark. Put the sc4mp-server repository next to this one, or set SC4MP_SERVER_PATH to its folder.")

	server = harness.ServerProcess()
	try:

		print("Starting the server...")
		server.start()

		directory = server.directory / "bench"
		directory.mkdir()

		# Wait for the server to settle after starting, then measure how much CPU it uses when nothing happens
		monitor = ProcessMonitor(server.process.pid)
		time.sleep(2)
		idle_start = sum(monitor.cpu_time())
		time.sleep(QUIET_TIME)
		idle_cpu = (sum(monitor.cpu_time()) - idle_start) / QUIET_TIME

		players = [
			Player(server, number, args, directory, number * args.interval / args.players)
			for number in range(args.players)
		]

		print(f"{args.players} players saving {args.saves} times each, every {args.interval:g} seconds, with savegames of {args.size:g} MB...")
		monitor.start()
		start_memory = monitor.memory()
		start_time = time.time()
		start_user, start_system = monitor.cpu_time()
		for player in players:
			player.start()
		for player in players:
			player.join()

		# Then wait for the downloads of the last saves to finish
		while time.time() - max(player.last_activity for player in players) < QUIET_TIME:
			time.sleep(0.1)
		end_time = max(player.last_activity for player in players)
		end_user, end_system = monitor.cpu_time()
		monitor.stop()
		for player in players:
			player.stop()

		# Results
		push_times = [t for player in players for t in player.push_times]
		results = [result for player in players for result in player.results]
		errors = [error for player in players for error in player.errors]
		saves = len(results)
		duration = end_time - start_time
		user = end_user - start_user
		system = end_system - start_system
		cpu = user + system	# with the few seconds of waiting for the server to be quiet, which take almost no CPU time (see the idle CPU)

		print()
		print(f"Saves:                {saves} ({results.count('ok')} ok), {sum(player.downloads for player in players)} downloads")
		print(f"Duration:             {duration:.1f} s")
		if push_times:
			print(f"Push time:            mean {statistics.mean(push_times):.3f} s, max {max(push_times):.3f} s")
		print(f"Server CPU time:      {cpu:.2f} s ({cpu / max(saves, 1):.3f} s per save, {100 * cpu / duration:.0f}% of one core), {user:.2f} s user and {system:.2f} s system")
		print(f"Server CPU when idle: {100 * idle_cpu:.1f}% of one core")
		print(f"Server memory:        {megabytes(start_memory)} at the start, {megabytes(max(monitor.samples))} at most, {megabytes(monitor.samples[-1])} at the end")
		if results.count("ok") != saves:
			print(f"Results:              {sorted(set(results))}")
		if errors:
			print(f"Errors:               {len(errors)}, eg. {errors[0]} (a download fails when the city was saved again after the file table was sent, which the launcher retries)")
		if "[ERROR]" in server.log() or "Traceback" in server.log():
			print(server.log_tail())

	finally:

		server.cleanup()


if __name__ == "__main__":
	main()
