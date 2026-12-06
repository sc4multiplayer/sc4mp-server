from __future__ import annotations

import ctypes
import hashlib
import inspect
import json
import os
import random
import re
import shutil
import signal
import socket
import string
import struct
import subprocess
import sys
import threading as th
import time
import traceback
import platform
from argparse import ArgumentParser, Namespace
from collections import deque
from datetime import datetime, timedelta
from pathlib import Path
from typing import Iterable

try:
	from PIL import Image
	sc4mp_has_pil = True
except ImportError:
	sc4mp_has_pil = False

try:
	import pystray
	sc4mp_has_pystray = True
except ImportError:
	sc4mp_has_pystray = False

from core.config import Config
from core.database import Database
from core.dbpf import SC4Savegame
from core.events import EventChannel
from core.networking import ClientSocket, ServerSocket, BaseRequestHandler, \
	NetworkException, ConnectionClosedException, COMMAND_SUBSCRIBE, COMMAND_CHAT
from core.util import *

# Globals

SC4MP_VERSION = "0.9.5"

SC4MP_SERVERS = get_server_list()

SC4MP_GITHUB_REPO = "sc4multiplayer/sc4mp-server"

SC4MP_URL = "www.sc4mp.org"

SC4MP_CONFIG_PATH = None
SC4MP_LOG_PATH = "sc4mpserver.log" #-" + datetime.now().strftime("%Y%m%d%H%M%S") + ".log"
SC4MP_RESOURCES_PATH = "resources"

SC4MP_TITLE = format_title("SC4MP Server", version=SC4MP_VERSION)
SC4MP_ICON = os.path.join(SC4MP_RESOURCES_PATH, "icon.ico")

SC4MP_HOST = None
SC4MP_PORT = None

SC4MP_BUFFER_SIZE = 4096

SC4MP_DELAY = .1
SC4MP_FILESTREAM_TIMEOUT = 60	# seconds a launcher sending or receiving files can pause for (eg. while it writes a file), however low `connection_timeout` is

SC4MP_CHAT_MAX_LENGTH = 500
SC4MP_CHAT_NAME_MAX_LENGTH = 50	# characters of a mayor name shown in chat
SC4MP_CHAT_RATE = (5, 5)	# players can send this many chat messages in this many seconds
SC4MP_STOP_TIMEOUT = 30	# seconds to wait for a running server to stop before ending it by force
SC4MP_UPDATE_CHECK_INTERVAL = 6 * 3600	# seconds between update checks while the server runs
SC4MP_UPDATE_IDLE_TIME = 30 * 60	# seconds since the last city was saved before an update is installed
SC4MP_DATE_SUBFILE_HASHES = 500	# date subfile hashes kept per tile to recognise savegames SC4 only rewrote as a neighbour (one per save, so without a limit `region.json` grows with every autosave)

SC4MP_CONFIG_DEFAULTS = [
	("NETWORK", [
		("host", "0.0.0.0"),
		("port", 7240),
		# ("upnp", False),	#TODO
		# ("domain", None),	#TODO for servers hosted on a DDNS or other specific domain
		("discoverable", True),
		("domain", '')
	]),
	("INFO", [
		("server_id", generate_server_id()),
		("server_name", generate_server_name()),
		("server_description", "Join and build your city.\n\nRules:\n- Feed the llamas\n- Balance your budget\n- Do uncle Vinny some favors"),
		("server_url", SC4MP_URL),
	]),
	("SECURITY", [
		("private", False),
		("password_enabled", False),
		("password", "maxis2003"),
		("max_ip_users", 3),
	]),
	("RULES", [
		("claim_duration", 30),
		#("abandoned_reset_delay", None) 	#TODO for resetting old abandoned saves
		#("claim_timeout", None), 			#TODO prevent users from making another claim within this time
		("max_region_claims", 1),
		#("max_total_claims", None), 		#TODO max claims accross entire server
		("godmode_filter", True),
		("user_plugins", False),
	]),
	("PERFORMANCE", [
		("request_limit", 60),
		("max_request_threads", 200),
		("connection_timeout", 600),
		("filetable_update_interval", 600),
	]),
	("CHAT", [
		("chat_enabled", True),
		("chat_history", 1000),		# recent chat messages sent to players when they join
		("chat_filter", True),		# hide the words in `chat_filter.txt`
		("chat_motd", ""),		# message of the day, shown in chat to players when they join
		("chat_motd_interval", 0),	# minutes between showing the message of the day again to everyone online (0 to only show it when players join)
		("guest_chat", True),		# let players who join without the password chat
	]),
	("BACKUPS", [
		("server_backup_interval", 6),
		("backup_server_on_startup", True),
		("max_server_backup_days", 30),
		("max_savegame_backups", 20),
	]),
	("UPDATES", [
		("auto_update", True),
	])
]

if is_windows() and is_frozen():
	SC4MP_CONFIG_DEFAULTS += [
		("UI", [
			("enabled", True)
		])
	]

SC4MP_SERVER_ID = None
SC4MP_SERVER_NAME = None
SC4MP_SERVER_DESCRIPTION = None

SC4MP_INVITES_DOMAIN = "invite.sc4mp.org"

sc4mp_server_path = "_SC4MP"

sc4mp_server_running = False
sc4mp_server_stopped = False	# set once the server has shut down, so threads still waiting for it to start stop waiting

sc4mp_request_threads = 0
sc4mp_request_threads_lock = th.Lock()	# the count is changed by the accept loop and by each request thread

sc4mp_system_tray_icon_manager = None
sc4mp_last_save = None


# Functions

def main():
	"""The main function."""

	try:

		# Set working directory
		exec_path = Path(sys.executable)
		exec_file = exec_path.name
		exec_dir = exec_path.parent
		if exec_file == "sc4mpserver.exe":
			os.chdir(exec_dir)

		# Parse arguments
		args = parse_args()

		# -k / --skip-update argument
		global sc4mp_skip_update
		if args.skip_update is True:
			sc4mp_skip_update = True
		else:
			sc4mp_skip_update = False

		# -u / --force-update argument
		global sc4mp_force_update
		if args.force_update is True:
			sc4mp_force_update = True
		else:
			sc4mp_force_update = False

		# -s / --server-path argument
		global sc4mp_server_path
		if args.server_path:
			sc4mp_server_path = args.server_path
			os.makedirs(sc4mp_server_path, exist_ok=True)

		# -r / --restore argument
		if args.restore:
			restore(args.restore)
			return

		# -p / --prep argument
		global sc4mp_nostart
		if args.prep is True:
			sc4mp_nostart = True
		else:
			sc4mp_nostart = False

		# -v / --verbose argument
		if args.verbose:
			# TODO: use this flag to set logger level to debug once the logger PR is merged
			pass

		# If there's another server running from the same directory, kill it
		prevent_multiple()

		# Record this server, so an update can stop and restart every server running from this executable
		register_instance()

		# Exit if --stop argument is provided
		if args.stop:
			return

		# Output
		sys.stdout = Logger()
		set_thread_name("Main", enumerate=False)

		# Title
		report(SC4MP_TITLE)

		# Server
		global sc4mp_server
		sc4mp_server = Server()
		if not sc4mp_nostart:
			signal.signal(signal.SIGTERM, stop_on_signal)	# eg. `docker stop`, so the server shuts down the same way as on Ctrl+C
			sc4mp_server.run()

	except Exception as e:

		fatal_error(e)


def stop_on_signal(signum, frame):

	raise SystemExit()


def parse_args() -> Namespace:
	"""Parse command line arguments"""

	parser = ArgumentParser(prog="SC4MP Server",
						 description="SimCity 4 Multiplayer Server")

	parser.add_argument("-s", "--server-path", help="specify server directory relative path")

	parser.add_argument("-t", "--stop", help="terminate the server currently running from the specified server path (Windows-only)", action="store_true")

	parser.add_argument("-k", "--skip-update", help="skip the update check at startup", action="store_true")

	parser.add_argument("-u", "--force-update", help="force update at startup (Windows-only)", action="store_true")

	parser.add_argument("-r", "--restore", help="restore the server to the specified backup")

	parser.add_argument("-v", "--verbose",
					 help="increase stdout/log verbosity",
					 action="store_true")

	parser.add_argument("-p", "--prep",
					 help="prep the server, but do not start",
					 action="store_true")

	parser.add_argument("--version", action="version",
                    version=f"{parser.prog} {SC4MP_VERSION}")

	return parser.parse_args()


def prevent_multiple():

	if is_windows() and is_frozen():

		try:

			DATETIME_FORMAT = "%Y%m%d%H%M%S"

			process_info_path = os.path.join(sc4mp_server_path, "process.json")

			if os.path.exists(process_info_path):

				process_info = load_json(process_info_path)

				if "pid" in process_info.keys() and "creation" in process_info.keys():

					other_process_pid = process_info["pid"]
					other_process_creation = process_info["creation"]

					try:
						o_p_c = datetime.strftime(get_process_creation_time(other_process_pid), DATETIME_FORMAT)
					except Exception:
						o_p_c = None

					if other_process_creation == o_p_c:

						# Ask it to stop, so it finishes the requests it's handling and removes its tray icon (see `StopRequestsManager`)
						update_json(get_stop_request_path(), {"pid": other_process_pid})
						stop_time = time.time()
						while time.time() - stop_time < SC4MP_STOP_TIMEOUT and process_is_running(other_process_pid, other_process_creation):
							time.sleep(.5)

						# End it by force if it didn't stop (e.g. an older version, which doesn't check for stop requests)
						if process_is_running(other_process_pid, other_process_creation):
							# `TASKKILL` returns 128 if the process isn't running anymore (e.g. it exited but its process object still exists)
							if subprocess.call(f"TASKKILL /F /PID {other_process_pid}", shell=True) not in (0, 128):
								raise ServerException("`TASKKILL` failed to terminate the server process already running.")

						# So this server doesn't take the request as its own
						if os.path.exists(get_stop_request_path()):
							os.unlink(get_stop_request_path())

			this_process_pid = os.getpid()
			this_process_creation = datetime.strftime(get_process_creation_time(this_process_pid), DATETIME_FORMAT)

			os.makedirs(sc4mp_server_path, exist_ok=True)

			update_json(process_info_path, {
				"pid": this_process_pid,
				"creation": this_process_creation
			})

		except Exception as e:

			raise ServerException(f"Failed to terminate the server process already running.\n\n{e}") from e


def register_instance():
	"""Records this server's process and arguments next to the executable (Windows distribution only)."""

	if is_windows() and is_frozen():

		try:

			pid = os.getpid()

			os.makedirs("_Instances", exist_ok=True)

			update_json(os.path.join("_Instances", f"{pid}.json"), {
				"pid": pid,
				"creation": datetime.strftime(get_process_creation_time(pid), "%Y%m%d%H%M%S"),
				"args": sys.argv[1:],
			})

		except Exception as e:

			show_error(f"Failed to register the server instance.\n\n{e}", no_ui=True)


def get_other_instances():
	"""Returns the arguments of the other servers currently running from this executable, by PID."""

	instances = {}

	if os.path.exists("_Instances"):

		for filename in os.listdir("_Instances"):

			path = os.path.join("_Instances", filename)

			try:

				instance = load_json(path)

				pid = instance["pid"]
				if pid == os.getpid():
					continue

				# The PID may have been reused by another process, so compare creation times too
				try:
					creation = datetime.strftime(get_process_creation_time(pid), "%Y%m%d%H%M%S")
				except Exception:
					creation = None

				if creation == instance["creation"]:
					instances[pid] = instance["args"]
				else:
					os.unlink(path)	# not running anymore

			except Exception as e:

				show_error(f"Failed to read the server instance at \"{path}\".\n\n{e}", no_ui=True)

	return instances


def acquire_update_lock():
	"""Creates `updater.lock` next to the executable. Returns `False` if another server is already updating."""

	try:
		if time.time() - os.path.getmtime("updater.lock") > 3600:
			os.unlink("updater.lock")	# left over from an update that didn't finish
	except FileNotFoundError:
		pass

	try:
		os.close(os.open("updater.lock", os.O_CREAT | os.O_EXCL))
		return True
	except FileExistsError:
		return False


def get_stop_request_path():
	"""The file that asks the server running from `sc4mp_server_path` to stop (see `StopRequestsManager`)."""

	return os.path.join(sc4mp_server_path, "stop.json")


def save_databases():
	"""Saves the users and clients databases now, since `os._exit` ends the process without waiting for the database threads to save them."""

	for database in (sc4mp_users_database_manager, sc4mp_clients_database_manager):
		try:
			database.update_json()
		except Exception as e:
			show_error(f"An error occurred while saving the database.\n\n{e}", no_ui=True)


def process_is_running(pid, creation):
	"""Whether the process with this ID and creation time (as in `process.json`) is still running (Windows-only)."""

	# The ID may have been reused by another process
	try:
		if datetime.strftime(get_process_creation_time(pid), "%Y%m%d%H%M%S") != creation:
			return False
	except Exception:
		return False	# no such process

	PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
	STILL_ACTIVE = 259

	# The process object can outlive the process, so check it hasn't exited
	handle = ctypes.windll.kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
	if not handle:
		return False
	try:
		exit_code = ctypes.c_ulong()
		ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code))
		return exit_code.value == STILL_ACTIVE
	finally:
		ctypes.windll.kernel32.CloseHandle(handle)


def prep():
	return #TODO move server init stuff here


def cleanup():
	return #TODO


def get_sc4mp_path(filename):
	"""TODO Gives the path of a given file in the SC4MP "resources" subdirectory

	Arguments:
		filename (str)

	Returns:
		TODO type: the path to the given file
	"""
	return os.path.join(SC4MP_RESOURCES_PATH, filename)


def md5(filename):
	"""TODO Creates the hashcode for a given file.

		filename (str)

	Returns:
		TODO type: hashcode
	"""
	hash_md5 = hashlib.md5()
	with open(filename, "rb") as f:
		for chunk in iter(lambda: f.read(4096), b""):
			hash_md5.update(chunk)
	return hash_md5.hexdigest()


def file_md5(file):
	
	hash_md5 = hashlib.md5()
	for chunk in iter(lambda: file.read(4096), b""):
		hash_md5.update(chunk)
	return hash_md5.hexdigest()


def create_empty_json(filename):
	
	with open(filename, 'w') as file:
		data = {}
		file.seek(0)
		json.dump(data, file, indent=4)
		file.truncate()


def load_json(filename):
	"""Returns data from a json file as a dictionary."""
	try:
		with open(filename, 'r') as file:
			data = json.load(file)
			if data is None:
				return {}
			else:
				return data
	except FileNotFoundError:
		return {}


def set_savegame_data(entry, savegame: SC4Savegame):
	"""TODO entry values"""

	# Get budget subfile
	savegame.get_cSC4BudgetSimulator()

	# No overwrite
	entry.setdefault("owner", None)
	entry.setdefault("modified", None)
	entry.setdefault("locked", False)
	entry.setdefault("filename", os.path.basename(os.path.normpath(savegame.filename)))
	entry.setdefault("reset_filename", None)
	entry.setdefault("date_subfile_hashes", [])
	entry.setdefault("last_mayor_name", None)

	# Append
	date_subfile_hash = file_md5(savegame.decompress_subfile("2990c1e5"))
	date_subfile_hashes = entry["date_subfile_hashes"]
	if date_subfile_hash not in date_subfile_hashes:
		date_subfile_hashes.append(date_subfile_hash)
	del date_subfile_hashes[:-SC4MP_DATE_SUBFILE_HASHES]	# only the recent ones, since a hash is added for every save

	# Overwrite
	entry["hashcode"] = md5(savegame.filename)
	entry["size"] = savegame.SC4ReadRegionalCity["citySizeX"] 
	entry["city_name"] = savegame.SC4ReadRegionalCity["cityName"]
	entry["mayor_name"] = savegame.SC4ReadRegionalCity["mayorName"] 
	entry["gamemode"] = savegame.SC4ReadRegionalCity["modeFlag"]
	entry["difficulty"] = savegame.SC4ReadRegionalCity["starCount"]
	entry["mayor_rating"] = savegame.SC4ReadRegionalCity["mayorRating"]
	entry["residential_population"] = savegame.SC4ReadRegionalCity["residentialPopulation"]
	entry["commercial_population"] = savegame.SC4ReadRegionalCity["commercialPopulation"]
	entry["industrial_population"] = savegame.SC4ReadRegionalCity["industrialPopulation"]
	entry["population"] = entry["residential_population"] + entry["commercial_population"] + entry["industrial_population"]
	entry["population_density"] = round(entry["population"] / (entry["size"] * entry["size"]))
	entry["residential_population_density"] = round(entry["residential_population"] / (entry["size"] * entry["size"]))
	entry["total_funds"] = savegame.cSC4BudgetSimulator["totalFunds"]

	# Log mayor name
	if sc4mp_server_running:
		owner = entry.get("owner", None)
		if owner is not None:
			mayor_name = entry.get("mayor_name", None)
			if mayor_name is not None:
				last_mayor_name = entry.get("last_mayor_name", None)
				if mayor_name != last_mayor_name:
					mayor_names = sc4mp_users_database_manager[owner]["mayors"]
					if mayor_name not in mayor_names:
						mayor_names.append(mayor_name)


def update_json(filename, data):
	
	# Write to a temporary file first so a crash or error mid-write can't truncate the original
	temp_filename = f"{filename}.tmp"
	with open(temp_filename, 'w') as file:
		json.dump(data, file, indent=4)
		file.flush()
		os.fsync(file.fileno())
	try:
		os.replace(temp_filename, filename)
	except PermissionError:
		# On Windows, the replace fails while another process or thread has the file open, so fall back to writing in place
		with open(filename, 'w') as file:
			json.dump(data, file, indent=4)
		os.unlink(temp_filename)


def package_plugins_and_regions():
	

	report("Packaging plugins and regions...")

	report("- packaging plugins...")
	package("plugins")

	report("- packaging regions...")
	package("regions")

	# Regions manager
	global sc4mp_regions_manager
	sc4mp_regions_manager = RegionsManager()
	sc4mp_regions_manager.start()


def package(package_type):
	

	directory = None
	if package_type == "plugins":
		directory = "Plugins"
	elif package_type == "regions":
		directory = "Regions"

	target = os.path.join(sc4mp_server_path, directory)
	destination = os.path.join(sc4mp_server_path, "_Temp", "outbound", directory)

	if os.path.exists(destination):
		os.remove(destination)

	shutil.make_archive(destination, "zip", target)


def export(export_type):
	

	# Select directory name from input
	directory = None
	if export_type == "plugins":
		directory = "Plugins"
	elif export_type == "regions":
		directory = "Regions"

	# Set target and destination directories (each regions export gets a new folder, so requests can finish reading the old one)
	target = os.path.join(sc4mp_server_path, directory)
	if export_type == "regions":
		destination = sc4mp_regions_exports.new_path()
	else:
		destination = os.path.join(sc4mp_server_path, "_Temp", "outbound", directory)

	# Erase file table if exists
	if destination in sc4mp_filetables_manager.filetables.keys():
		sc4mp_filetables_manager.erase(destination)

	#TODO delete old abandoned savegames

	# Replace missing savegame files with the reset savegame file if it exists, and reset the claim
	try:
		if export_type == "regions":
			for region in os.listdir(target):
				if region.lower() == "downloads":
					continue	# SC4 creates a `Downloads` folder that isn't a region
				if os.path.isdir(os.path.join(target, region)):
					data_filename = os.path.join(target, region, "_Database", "region.json")
					data = load_json(data_filename)
					update_database = False
					for entry in data.values():
						if entry is not None:
							filename = entry.get("filename", None)
							if filename is not None:
								filename = os.path.join(target, region, filename)
								if not os.path.exists(filename):
									print(f"[WARNING] Savegame at \"{filename}\" is missing!")
									reset_filename = entry.get("reset_filename", None)
									if reset_filename is not None:
										reset_filename = os.path.join(target, region, reset_filename)
										if os.path.exists(reset_filename):
											print(f"[WARNING] - replacing with \"{reset_filename}\"...")
											shutil.copy(reset_filename, filename)
										else:
											print(f"[WARNING] - cannot replace with \"{reset_filename}\", since the file does not exist.")
									else:
										entry["filename"] = None
									print("[WARNING] - resetting claim...")
									entry["owner"] = None
									update_database = True
					if update_database:
						update_json(data_filename, data)
	except Exception as e:
		show_error(e)

	# Delete destination directory if it exists 
	if os.path.exists(destination):
		shutil.rmtree(destination)
	
	# Create the parent directories if they do not yet exist
	#if (not os.path.exists(destination)):
	#	os.makedirs(destination)
	
	# Copy recursively. Files that haven't changed since the current regions export are hard linked to it instead of copied,
	# since exports are never changed once made
	previous = None
	if export_type == "regions":
		previous = sc4mp_regions_exports.current

	def copy_file(source, destination_file):
		if previous is not None:
			try:
				previous_file = os.path.join(previous, os.path.relpath(source, target))
				source_stat = os.stat(source)
				previous_stat = os.stat(previous_file)
				if source_stat.st_size == previous_stat.st_size and source_stat.st_mtime_ns == previous_stat.st_mtime_ns:
					os.link(previous_file, destination_file)
					return destination_file
			except OSError:
				pass	# eg. a new file, or links aren't supported, so it's copied
		return shutil.copy2(source, destination_file)

	try:
		shutil.copytree(target, destination, ignore=shutil.ignore_patterns('_Backups'), copy_function=copy_file) #, '_Database'))	
	except Exception:
		shutil.rmtree(destination, ignore_errors=True)	# so an export that keeps failing doesn't leave a new folder each time it's retried
		raise

	# Don't send the `Downloads` folder to clients, since it isn't a region
	if export_type == "regions":
		shutil.rmtree(os.path.join(destination, "Downloads"), ignore_errors=True)

	# Generate filetable
	sc4mp_filetables_manager.generate(destination)

	# Serve the new export from now on, and delete old ones nothing is reading from
	if export_type == "regions":
		sc4mp_regions_exports.publish(destination)
		sc4mp_regions_exports.delete_old()


def purge_directory(directory):
	"""TODO

	Arguments:
		TODO

	Returns:
		TODO
	"""
	for filename in os.listdir(directory):
		file_path = os.path.join(directory, filename)
		try:
			if os.path.isfile(file_path) or os.path.islink(file_path):
				os.unlink(file_path)
			elif os.path.isdir(file_path):
				shutil.rmtree(file_path)
		except PermissionError as e:
			raise ServerException('Failed to delete "' + file_path + '" because the file is being used by another process.') from e #\n\n' + str(e)


def send_filestream(c, rootpath):

	# The launcher stops reading for a moment while it writes each file, which isn't a slow client
	if c.gettimeout() is not None and c.gettimeout() < SC4MP_FILESTREAM_TIMEOUT:
		c.settimeout(SC4MP_FILESTREAM_TIMEOUT)

	file_table = get_file_table(rootpath)

	# Receive the filetable from the client and verify it
	ft = [tuple(item) for item in c.recv_json()]
	for item in ft:
		if not item in file_table:
			c.close()
			return
	filetable = ft

	# Loop through the filetable and send the respective data
	for _, size, relpath in filetable:
		with open(os.path.join(rootpath, relpath), "rb") as file:
			size_read = 0
			while True:
				size_remaining = size - size_read
				buffer_size = min(size_remaining, SC4MP_BUFFER_SIZE)
				data = file.read(buffer_size)
				if not data:
					break
				size_read += len(data)
				c.sendall(data)


def get_file_table(rootpath):

	while sc4mp_server_running:
		try:
			filetable = sc4mp_filetables_manager.filetables[rootpath]
			break
		except KeyError:
			print("[WARNING] Waiting for file table to generate...")
			time.sleep(SC4MP_DELAY * 10)
	
	return filetable


def discard_bytes(c, size):
	"""Receives and discards `size` bytes, eg. the files of a rejected save push, so the client gets to read the response."""

	size_read = 0
	while size_read < size:
		data = c.recv(min(size - size_read, SC4MP_BUFFER_SIZE))
		if not data:
			raise ServerException("Connection closed by client.")
		size_read += len(data)


def receive_file(c, filename, filesize):

	# The launcher may stop sending for a moment while it reads the next part of a savegame, which isn't a slow client
	if c.gettimeout() is not None and c.gettimeout() < SC4MP_FILESTREAM_TIMEOUT:
		c.settimeout(SC4MP_FILESTREAM_TIMEOUT)


	report("Receiving " + str(filesize) + " bytes...")
	report("writing to " + filename)

	if os.path.exists(filename):
		os.remove(filename)

	filesize_read = 0
	with open(filename, "wb") as f:
		while filesize_read < filesize:
			filesize_remaining = filesize - filesize_read
			buffersize = SC4MP_BUFFER_SIZE if filesize_remaining > SC4MP_BUFFER_SIZE else filesize_remaining
			bytes_read = c.recv(buffersize)
			if not bytes_read:
				raise ServerException("Connection closed by client.")
			f.write(bytes_read)
			filesize_read += len(bytes_read)


def sleep_while_running(seconds):
	"""Sleeps for `seconds`, or until the server stops, so threads that wait a long time between tasks don't keep the process alive."""

	end = time.time() + seconds
	while sc4mp_server_running and time.time() < end:
		time.sleep(SC4MP_DELAY)


def report(message, obj=None, msg_type="INFO", ): #TODO do this in the logger to make sure output prints correctly
	
	print("[" + msg_type + "] " + message)


def update_config_constants(config):
	

	global SC4MP_HOST
	global SC4MP_PORT
	global SC4MP_SERVER_ID
	global SC4MP_SERVER_NAME
	global SC4MP_SERVER_DESCRIPTION
	
	SC4MP_HOST = config['NETWORK']['host']
	SC4MP_PORT = config['NETWORK']['port']
	SC4MP_SERVER_ID = config['INFO']['server_id']
	SC4MP_SERVER_NAME = config['INFO']['server_name']
	SC4MP_SERVER_DESCRIPTION = config['INFO']['server_description']


def restore(filename):
	
	possible_paths = [
		os.path.join(sc4mp_server_path, "_Backups", filename),
		os.path.join(sc4mp_server_path, "_Backups", filename + ".json"),
		os.path.join(sc4mp_server_path, filename),
		os.path.join(sc4mp_server_path, filename + ".json"),
		filename,
		filename + ".json",
	]
	for path in possible_paths:
		if not os.path.exists(path):
			continue
		else:
			if path[-5:] != ".json":
				raise ServerException("Backup file must be a \".json\" file.")
			print("Restoring backup at \"" + path + "\"")
			data = load_json(path)
			directory, filename = os.path.split(os.path.abspath(path))
			files_entry = data["files"]
			for original_filename, file_entry in files_entry.items():
				hashcode = file_entry["hashcode"]
				size = file_entry["size"]
				data_filename = os.path.join(directory, "data", hashcode + "_" + str(size))
				restore_filename = os.path.join(directory, "restores", filename[:-5], original_filename)
				print("Copying \"" + data_filename + "\" to \"" + restore_filename + "\"")
				restore_directory = os.path.split(restore_filename)[0]
				if not os.path.exists(restore_directory):
					os.makedirs(restore_directory)
				shutil.copy(data_filename, restore_filename)
			print("- done.")
			return
	raise ServerException("File not found.")


def show_error(e, no_ui=False):
	
	message = None
	if isinstance(e, str):
		message = e
	else: 
		message = str(e)

	print("[ERROR] " + message + "\n\n" + traceback.format_exc())


def fatal_error(e):
	

	message = None
	if isinstance(e, str):
		message = e
	else: 
		message = str(e)

	print("[FATAL] " + message + "\n\n" + traceback.format_exc())

	global sc4mp_server_running
	sc4mp_server_running = False

	if sc4mp_system_tray_icon_manager:
		sc4mp_system_tray_icon_manager.status("Stopped", "A fatal error has occurred. Please check the logs at \"Documents\\SimCity 4\\SC4MP Server\\sc4mpserver.log\" for more details.")

	#sys.exit()


def get_bitmap_dimensions(filename):
	"""Returns the width and height of a bitmap file."""

	with open(filename, "rb") as file:
		data = file.read(26)

	return struct.unpack_from("<i", data, 18)[0], abs(struct.unpack_from("<i", data, 22)[0])


def set_savegame_filename(savegameX, savegameY, savegameCityName, savegameMayorName, savegameModeFlag):

	prefix = f"({savegameX:0>{3}}-{savegameY:0>{3}})"

	if savegameModeFlag == 0:

		return f"{prefix} - (Empty).sc4"
	
	else:

		if savegameCityName:
			city_name = filter_non_alpha_numeric(savegameCityName)
			if len(city_name) < 1:
				city_name = "New City"
		else:
			city_name = "(Error)"

		if savegameMayorName:
			mayor_name = filter_non_alpha_numeric(savegameMayorName)
			if len(mayor_name) < 1:
				mayor_name = "Defacto"
		else:
			mayor_name = "(Error)"
		
		return f"{prefix} - {city_name} - {mayor_name}"[:252] + ".sc4"


def open_upnp_port(port, protocol="TCP", description="Port Forwarding via UPnP"):

	def get_gateway():

		devices = upnpclient.discover()
		
		print([device for device in devices])

		for device in devices:
			print(device.services)
			for service in device.services:
				if "WANIPConnection" in service.service_type or "WANPPPConnection" in service.service_type:
					return device
		
		raise ServerException("No UPnP-enabled gateway found.")

	gateway = get_gateway()
	address = socket.gethostbyname(socket.gethostname())

	if address == "127.0.0.1":
		raise ServerException("Unable to determine LAN IP address.")

	for mapping in gateway.WANIPConnection.GetPortMapping():
		if mapping['NewExternalPort'] == str(port) and mapping['NewProtocol'] == protocol:
			print(f"Port {port} ({protocol}) is already mapped to {mapping['NewInternalClient']}.")
			return

	print(f"Opening port {port} ({protocol}) on \"{gateway.friendly_name}\"...")

	gateway.AddPortMapping(
            NewRemoteHost="",
            NewExternalPort=port,
            NewProtocol=protocol,
            NewInternalPort=port,
            NewInternalClient=address,
            NewEnabled=1,
            NewPortMappingDescription=description,
            NewLeaseDuration=0,
        )


def guest_chat_enabled():
	"""Whether players who join without the password (guests) can chat: only on public servers with a password and chat turned on."""

	return sc4mp_config["CHAT"]["guest_chat"] and sc4mp_config["CHAT"]["chat_enabled"] and sc4mp_config["SECURITY"]["password_enabled"] and not sc4mp_config["SECURITY"]["private"]


def set_headers(s):

	return s.set_headers(
		server_id=sc4mp_config["INFO"]["server_id"],
		server_name=sc4mp_config["INFO"]["server_name"],
		server_description=sc4mp_config["INFO"]["server_description"],
		server_url=sc4mp_config["INFO"]["server_url"],
		server_version=SC4MP_VERSION,
		private=sc4mp_config["SECURITY"]["private"],
		password_enabled=sc4mp_config["SECURITY"]["password_enabled"],
		user_plugins_enabled=sc4mp_config["RULES"]["user_plugins"],
		claim_duration=sc4mp_config["RULES"]["claim_duration"],
		max_region_claims=sc4mp_config["RULES"]["max_region_claims"],
		godmode_filter=sc4mp_config["RULES"]["godmode_filter"],
		admin_tools=True,	# so launchers only send `Admin` requests (see `res_admin`) to servers that know them, since older servers close the connection on requests they don't know
		chat_enabled=sc4mp_config["CHAT"]["chat_enabled"],
		guest_chat=guest_chat_enabled(),
		time=datetime.now().strftime("%Y-%m-%d %H:%M:%S")
	)


# Workers

class Server(th.Thread):
	


	def __init__(self):
		

		super().__init__()

		self.BIND_RETRY_DELAY = 5

		self.load_config()
		self.create_subdirectories()
		if self.check_updates():
			# Stop the system tray icon, since its thread would otherwise keep the process running after `sys.exit()`
			if sc4mp_system_tray_icon_manager:
				sc4mp_system_tray_icon_manager.icon.stop()
			sys.exit()	# `updater.bat` installs the update once this server has exited
		self.prep_database()
		self.clear_temp()
		self.prep_filetables()
		self.prep_regions() 
		self.prep_backups()
		self.prep_server_list()
		self.prep_events()
		self.prep_stop_requests()
		self.prep_updates()
		# self.prep_upnp()

	
	def run(self):
		
		try:

			global sc4mp_server_running, sc4mp_server_stopped, sc4mp_request_threads

			report("Starting server...")

			report("- creating socket...")
			s = self.socket()

			# Allow binding the port again right after a restart, while connections from before are in TIME_WAIT (not on Windows, where this would let other programs bind the same port)
			if os.name != "nt":
				s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)

			report("- binding host " + SC4MP_HOST + " and port " + str(SC4MP_PORT) + "...")
			while True:
				try:
					s.bind((SC4MP_HOST, SC4MP_PORT))
					break
				except OSError as e:
					show_error(e)
					print(f"[WARNING] - failed to bind socket, retrying in {self.BIND_RETRY_DELAY} seconds...")
					time.sleep(self.BIND_RETRY_DELAY)

			if sc4mp_system_tray_icon_manager:
				sc4mp_system_tray_icon_manager.status("Running", f"Listening on port {SC4MP_PORT}. You may now use the SC4MP Launcher to join.")

			report("- listening for connections...")
			s.listen(128)

			# Stop waiting for a connection every second, since on Windows Ctrl+C can't interrupt the wait
			s.settimeout(1)
			
			sc4mp_server_running = True

			max_request_threads = sc4mp_config["PERFORMANCE"]["max_request_threads"]

			client_requests = {}
			client_requests_cleared = datetime.now()

			# Connections blocked from each address since `client_requests` was cleared. Only the first is logged, and the rest are summarised, so an address over its limit can't flood the log
			client_blocked = {}

			while sc4mp_server_running:

				if datetime.now() >= client_requests_cleared + timedelta(seconds=60):

					for host, blocked in client_blocked.items():
						if blocked > 1:
							print(f"[WARNING] {blocked - 1} more connections blocked from {host} in the last minute.")
					client_blocked = {}

					client_requests = {}
					client_requests_cleared = datetime.now()
				
				if max_request_threads is None or sc4mp_request_threads < max_request_threads:

					try:

						try:
							c, (host, port) = s.accept()
						except socket.timeout:
							continue

						c.settimeout(sc4mp_config["PERFORMANCE"]["connection_timeout"])

						if (sc4mp_config["PERFORMANCE"]["request_limit"] is not None and host in client_requests and client_requests[host] >= sc4mp_config["PERFORMANCE"]["request_limit"]):
							if host not in client_blocked:
								print("[WARNING] Connection blocked from " + str(host) + ":" + str(port) + ".")
							client_blocked[host] = client_blocked.get(host, 0) + 1
							c.close()
							continue
						else:
							client_requests.setdefault(host, 0)
							client_requests[host] += 1

						# report(f"Connection accepted with {host}.")

						with sc4mp_request_threads_lock:
							sc4mp_request_threads += 1

						RequestHandler(c).start()	

					except Exception as e: #socket.error as e:

						show_error(e)
			
				else:

					print("[WARNING] Request thread limit reached!")

					while not (sc4mp_request_threads < max_request_threads):
						time.sleep(SC4MP_DELAY)
				
		except (SystemExit, KeyboardInterrupt):

			pass

		except Exception as e:

			fatal_error(e)

		finally:

			report("Shutting down...")
			sc4mp_server_running = False
			sc4mp_server_stopped = True

			# Stop waiting for requests on idle connections, so they don't keep the server running until they time out (requests already being handled are left to finish)
			for thread in th.enumerate():
				if isinstance(thread, RequestHandler) and thread.waiting:
					try:
						thread.c.shutdown(socket.SHUT_RDWR)
					except OSError:
						pass


	def socket(self) -> ServerSocket:

		s = ServerSocket()
		set_headers(s)
		return s


	def log_client(self, c):
		

		# Get ip
		ip = c.getpeername()[0]

		# Get clients database
		clients_data = sc4mp_clients_database_manager
		
		# Get data entry that matches ip
		client_entry = None
		try:
			client_entry = clients_data[ip]
		except Exception:
			client_entry = {}
			clients_data[ip] = client_entry

		# Set values
		client_entry.setdefault("users", [])
		client_entry.setdefault("ban", False)
		client_entry.setdefault("first_contact", datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
		client_entry["last_contact"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")


	def create_subdirectories(self):
		

		report("Creating subdirectories...")

		directories = ["_Backups", "_Database", "_Temp", "Plugins", "Regions"]

		for directory in directories:
			new_directory = os.path.join(sc4mp_server_path, directory)
			if not os.path.exists(new_directory):
				try:
					os.makedirs(new_directory)
					if (directory == "Plugins" or directory == "Regions"):
						shutil.unpack_archive(get_sc4mp_path(directory + ".zip"), new_directory)
				except Exception as e:
					show_error(e)
					#report("Failed to create " + directory + " subdirectory.", None, "WARNING")
					#report('(this may have been printed by error, check your sc4mp_server_path subdirectory)', None, "WARNING")

		# Create helper batch files on Windows
		try:

			exec_path = Path(sys.executable)
			exec_file = exec_path.name
			exec_dir = exec_path.parent

			path = exec_dir if sc4mp_server_path == "_SC4MP" else sc4mp_server_path

			if exec_file == "sc4mpserver.exe":

				with open(os.path.join(path, "logs.bat"), "w") as batch_file:
					batch_file.writelines([
						"@echo off\n",
						(f"title {SC4MP_TITLE}\n" if sc4mp_server_path == "_SC4MP" else f"title {SC4MP_TITLE} - {sc4mp_server_path}\n"),
						"PowerShell -NoProfile -ExecutionPolicy Bypass -Command \"gc sc4mpserver.log -wait -tail 1000\"\n",
					])

				with open(os.path.join(path, "run.bat"), "w") as batch_file:
					batch_file.writelines([
						"@echo off\n",
						f"cd /d \"{exec_dir}\"\n",
						f"sc4mpserver.exe -s \"{sc4mp_server_path}\"\n",
					])

				with open(os.path.join(path, "start.bat"), "w") as batch_file:
					batch_file.writelines([
						"@echo off\n",
						f"cd /d \"{exec_dir}\"\n",
						f"start \"\" sc4mpserver.exe -s \"{sc4mp_server_path}\"\n",
					])

				with open(os.path.join(path, "stop.bat"), "w") as batch_file:
					batch_file.writelines([
						"@echo off\n",
						f"cd /d \"{exec_dir}\"\n",
						f"sc4mpserver.exe -s \"{sc4mp_server_path}\" --stop\n",
					])

				with open(os.path.join(path, "prep.bat"), "w") as batch_file:
					batch_file.writelines([
						"@echo off\n",
						f"cd /d \"{exec_dir}\"\n",
						f"sc4mpserver.exe -s \"{sc4mp_server_path}\" --prep\n",
					])

				with open(os.path.join(path, "restore.bat"), "w") as batch_file:
					batch_file.writelines([
						"@echo off\n",
						f"cd /d \"{exec_dir}\"\n",
						"set /p backup=\"Enter a backup to restore...\"\n",
						f"sc4mpserver.exe -s \"{sc4mp_server_path}\" --restore %backup%\n",
						"pause\n",
					])

				if sc4mp_server_path == "_SC4MP":

					with open(os.path.join(path, "new.bat"), "w") as batch_file:
						batch_file.writelines([
							"@echo off\n",
							f"cd /d \"{exec_dir}\"\n",
							"set /p name=\"Enter the name of the new server configuration...\"\n",
							f"sc4mpserver.exe -s \"{sc4mp_server_path}\" -s %name% --prep\n",
							f"C:\Windows\explorer.exe \"{exec_dir}\\%name%\"\n"
						])

					with open(os.path.join(path, "update.bat"), "w") as batch_file:
						batch_file.writelines([
							"@echo off\n",
							f"cd /d \"{exec_dir}\"\n",
							f"sc4mpserver.exe -s \"{sc4mp_server_path}\" -u\n",
						])

		except Exception as e:

			show_error(f"Failed to create helper batch files.\n\n{e}")


	def load_config(self):
		

		global sc4mp_config, SC4MP_CONFIG_PATH
		SC4MP_CONFIG_PATH = os.path.join(sc4mp_server_path, "serverconfig.ini")

		report("Loading config...")

		# The config is written into the server folder, which doesn't exist yet the first time the server runs
		os.makedirs(sc4mp_server_path, exist_ok=True)
		
		sc4mp_config = Config(SC4MP_CONFIG_PATH, SC4MP_CONFIG_DEFAULTS, error_callback=show_error, update_constants_callback=update_config_constants)

		# System tray icon
		global sc4mp_system_tray_icon_manager
		if is_windows() and is_frozen() and sc4mp_config["UI"]['enabled'] and sc4mp_has_pystray and sc4mp_has_pil:
			sc4mp_system_tray_icon_manager = SystemTrayIconManager()
			sc4mp_system_tray_icon_manager.start()
			while not sc4mp_system_tray_icon_manager.icon.visible:
				time.sleep(SC4MP_DELAY)
			sc4mp_system_tray_icon_manager.status("Preparing", "Running in the background. Click on the system tray icon to manage your sever.")
		else:
			sc4mp_system_tray_icon_manager = None


	def check_updates(self, periodic=False) -> bool:
		"""Checks for an update, and starts `updater.bat` to install it. Returns `True` if it did, in which case this server has to exit."""

		# `-k` and `-u` are for the check at startup only (servers are restarted with `-k` after an update, so they still update later)
		force_update = sc4mp_force_update and not periodic

		if force_update or (sc4mp_config["UPDATES"]["auto_update"] and (periodic or not sc4mp_skip_update)):

			print("Checking for updates...")

			try:

				global sc4mp_ui

				PROCESS_NAME = "sc4mpserver.exe"

				# Get the path of the executable file which is currently running
				exec_path = Path(sys.executable)
				exec_file = exec_path.name
				exec_dir = exec_path.parent

				# Only update if running a Windows distribution
				if force_update or exec_file == PROCESS_NAME:

					# Get latest release info
					try:
						with open_url(f"https://api.github.com/repos/{SC4MP_GITHUB_REPO}/releases/latest") as url:
							latest_release_info = json.load(url)
					except urllib.error.URLError as e:
						raise ServerException(f"Unable to reach GitHub ({e.reason}).") from e

					# Download the update if the version doesn't match
					if force_update or unformat_version(latest_release_info["tag_name"]) > unformat_version(SC4MP_VERSION):

						# Only one server running from this executable can install the update (e.g. when several start together); it restarts the others
						if not acquire_update_lock():
							print("Another server running from this executable is installing the update.")
							return

						# Local function for update thread
						def update():
							
							try:

								set_thread_name("UpdtThread", enumerate=False)

								# Function to write to console and update ui
								def report(message):
									print(message)

								# Change working directory to the one where the executable can be found
								if exec_file == PROCESS_NAME:
									os.chdir(exec_dir)

								# Delete updater.bat
								if os.path.exists("updater.bat"):
									os.unlink("updater.bat")

								# Purge update directory
								try:
									if os.path.exists("update"):
										purge_directory(Path("update"))
								except Exception:
									pass

								# Delete uninstaller if exists
								try:
									for filename in ["unins000.dat", "unins000.exe"]:
										if os.path.exists(filename):
											os.unlink(filename)
								except Exception:
									pass

								# Report
								report("Downloading update...")

								# Get download URL
								download_url = None
								for asset in latest_release_info["assets"]:
									if asset["name"].startswith("sc4mp-server-installer-windows"):
										download_url = asset["browser_download_url"]
										destination = os.path.join("update", asset["name"])
										break

								# Raise an exception if the download URL was not found
								if download_url is None:
									raise ServerException("The correct release asset was not found.")

								# Prepare destination
								os.makedirs("update", exist_ok=True)
								if os.path.exists(destination):
									os.unlink(destination)

								# Download file
								download_size = int(open_url(download_url).headers["Content-Length"])
								with open_url(download_url) as rfile:
									with open(destination, "wb") as wfile:
										download_size_downloaded = 0
										while download_size_downloaded < download_size:
											bytes_read = rfile.read(SC4MP_BUFFER_SIZE) 
											download_size_downloaded += len(bytes_read)
											wfile.write(bytes_read)

								# Convert destination to path object
								destination = Path(destination)

								# Report installing update
								report("Installing update...")

								# Arguments to relaunch a server with after the update
								def relaunch_args(args):
									args = [arg for arg in args if arg not in ("-u", "--force-update")]
									if "-k" not in args and "--skip-update" not in args:
										args.append("-k")	# so a failed install relaunches the current version instead of updating again in a loop
									return subprocess.list2cmdline(args)

								# Other servers running from this executable, which have to be stopped for the installer and started again afterwards
								other_instances = get_other_instances()

								# Create `updater.bat`
								lines = [
									"@echo off\n",
									f"cd /d \"{os.getcwd()}\"\n",
									"echo Waiting for the server to exit...\n",
									f":wait{os.getpid()}\n",
									f"tasklist /fi \"PID eq {os.getpid()}\" | find \"{os.getpid()}\" >nul && (timeout /t 1 /nobreak >nul & goto wait{os.getpid()})\n",	# the installer can't replace files the server still has open
								]
								for pid in other_instances:
									lines += [
										f"echo Stopping server {pid}...\n",
										f"TASKKILL /F /PID {pid} >nul 2>&1\n",
										f":wait{pid}\n",
										f"tasklist /fi \"PID eq {pid}\" | find \"{pid}\" >nul && (timeout /t 1 /nobreak >nul & goto wait{pid})\n",
									]
								lines += [
									"echo Running installer...\n",
									f"cd {destination.parent}\n",
									f"{destination.stem} /dir=\"{os.getcwd()}\" /verysilent\n",
									"cd ..\n",
									"del updater.lock\n",
									"echo Relaunching servers...\n",
								]
								for args in other_instances.values():
									lines += [f"start \"\" {PROCESS_NAME} {relaunch_args(args)}\n"]
								lines += [f"{PROCESS_NAME} {relaunch_args(sys.argv[1:])}\n"]
								with open("updater.bat", "w") as batch_file:
									batch_file.writelines(lines)

								# Start installer in very silent mode and exit
								subprocess.Popen(["updater.bat"])

								return True
							
							except Exception as e:

								show_error(f"An error occurred in the update thread.\n\n{e}", no_ui=True)

								# Let this or another server try again next time
								try:
									os.unlink("updater.lock")
								except Exception:
									pass

								return False

						# Run update function (this server keeps running if it failed)
						return update()
				
			except Exception as e:

				# Show error silently and continue as usual
				show_error(f"An error occurred while updating.\n\n{e}", no_ui=True)


	def prep_database(self):
		

		report("Preparing database...")

		# Database directory
		database_directory = os.path.join(sc4mp_server_path, "_Database")

		# Users database
		filename = os.path.join(database_directory, "users.json")
		if not os.path.exists(filename):
			create_empty_json(filename)

		# Clients database
		filename = os.path.join(database_directory, "clients.json")
		if not os.path.exists(filename):
			create_empty_json(filename)

		# Get region directory names
		regions = []
		regions_directory = os.path.join(sc4mp_server_path, "Regions")
		items = os.listdir(regions_directory)
		for item in items:
			if item.lower() == "downloads":
				continue	# SC4 creates a `Downloads` folder that isn't a region
			path = os.path.join(regions_directory, item)
			if not os.path.isfile(path):
				regions.append(item)

		# Create databases for each region
		for region in regions:
			
			# Region directory
			region_directory = os.path.join(regions_directory, region)

			# Create `region.ini` file if not present
			region_ini_path = os.path.join(region_directory, "region.ini")
			if not os.path.exists(region_ini_path):
				print(f"[WARNING] Region \"{region}\" is missing a configuration file. Creating...")
				with open(region_ini_path, "w") as file:
					file.write(f"[Regional Settings]\nName = {region}\nTerrain type = 0\nWater Min = 60\nWater Max = 100\n")

			# Create subdirectories in region directory
			region_subdirectories = ["_Database", "_Backups"]
			for region_subdirectory in region_subdirectories:
				directory = os.path.join(region_directory, region_subdirectory)
				if not os.path.exists(directory):
					os.makedirs(directory)

			# Get database
			filename = os.path.join(region_directory, "_Database", "region.json")
			data = None
			try:
				data = load_json(filename)
			except Exception:
				data = {}
			
			# Get savegame paths
			savegame_paths = []
			items = os.listdir(region_directory)
			for item in items:
				path = os.path.join(region_directory, item)
				if (os.path.isfile(path) and path[-4:] == ".sc4"):
					savegame_paths.append(path)

			# Open savegames as DBPF objects
			savegames: list[SC4Savegame] = []
			for savegame_path in savegame_paths:
				savegames.append(SC4Savegame(savegame_path, error_callback=show_error))

			# Get the region subfile of each DBPF object and update the database
			for savegame in savegames:

				# Get region, budget subfiles
				savegame.get_SC4ReadRegionalCity()

				# Get values from region subfile
				savegameX = savegame.SC4ReadRegionalCity["tileXLocation"]
				savegameY = savegame.SC4ReadRegionalCity["tileYLocation"]
				savegameSize = savegame.SC4ReadRegionalCity["citySizeX"]
				savegameCityName = savegame.SC4ReadRegionalCity["cityName"]
				savegameMayorName = savegame.SC4ReadRegionalCity["mayorName"]
				savegameModeFlag = savegame.SC4ReadRegionalCity["modeFlag"]

				# Get md5 hashcode of date subfile
				#savegame_date_subfile_hash = file_md5(savegame.decompress_subfile("2990c1e5"))

				# Get dictionary for savegame data
				coords = str(savegameX) + "_" + str(savegameY)
				entry = data.get(coords, {})
				if entry is None:
					entry = {}
				data[coords] = entry

				# Create reset savegame file if needed
				if ("reset_filename" not in entry.keys()) or ((entry["reset_filename"] is not None) and (not os.path.exists(os.path.join(region_directory, entry["reset_filename"])))):
					reset_directory = os.path.join("_Backups", coords)
					os.makedirs(os.path.join(region_directory, reset_directory), exist_ok=True)
					reset_filename = os.path.join(reset_directory, "reset.sc4")
					if not os.path.exists(os.path.join(region_directory, reset_filename)):
						shutil.copy(savegame.filename, os.path.join(region_directory, reset_filename))
					entry["reset_filename"] = reset_filename

				# Set entry values
				set_savegame_data(entry, savegame)
					
				# Reserve tiles which the savegame occupies
				for offsetX in range(savegameSize):
					x = savegameX + offsetX
					for offsetY in range(savegameSize):
						y = savegameY + offsetY
						data.setdefault(str(x) + "_" + str(y), None)

				# Close DBPF file
				savegame.close()

				# Rename savegame file to match correct format
				new_filename = set_savegame_filename(savegameX, savegameY, savegameCityName, savegameMayorName, savegameModeFlag)
				if entry["filename"] is not None and entry["filename"] != new_filename:
					print(f"- renaming \"{entry['filename']}\" to \"{new_filename}\"...")
					try:
						os.rename(os.path.join(region_directory, entry["filename"]), os.path.join(region_directory, new_filename))
						entry["filename"] = new_filename
					except Exception as e:
						show_error(e)

			# Cleanup DBPF objects to avoid errors when attempting to delete save files
			savegames = None

			update_json(filename, data)

		if sc4mp_nostart:
			return

		# Users database manager
		global sc4mp_users_database_manager
		sc4mp_users_database_manager = DatabaseManager(os.path.join(sc4mp_server_path, "_Database", "users.json"))
		sc4mp_users_database_manager.start()

		# Clients database manager
		global sc4mp_clients_database_manager
		sc4mp_clients_database_manager = DatabaseManager(os.path.join(sc4mp_server_path, "_Database", "clients.json"))
		sc4mp_clients_database_manager.start()


	def clear_temp(self):
		

		report("Clearing temporary files...")

		try:
			purge_directory(os.path.join(sc4mp_server_path, "_Temp"))
		except Exception as e:
			show_error(e)


	def prep_regions(self):
		

		if sc4mp_nostart:
			return

		report("Preparing regions...")

		global sc4mp_regions_exports
		sc4mp_regions_exports = RegionsExports()

		export("regions")

		# Regions manager
		global sc4mp_regions_manager
		sc4mp_regions_manager = RegionsManager()
		sc4mp_regions_manager.start()


	def prep_backups(self):
		

		report("Preparing backups...")

		# Backups manager
		global sc4mp_backups_manager
		sc4mp_backups_manager = BackupsManager()
		if sc4mp_config["BACKUPS"]["backup_server_on_startup"]:
			sc4mp_backups_manager.backup()
		if not sc4mp_nostart:
			sc4mp_backups_manager.start()


	def prep_filetables(self):

		if not sc4mp_nostart:

			report("Preparing plugins...") #report("Preparing file tables...")

			global sc4mp_filetables_manager
			sc4mp_filetables_manager = FileTablesManager()

			sc4mp_filetables_manager.generate(os.path.join(sc4mp_server_path, "Plugins"))

			sc4mp_filetables_manager.start()


	def prep_stop_requests(self):

		if sc4mp_nostart:
			return

		# A request left over from a server that was ended by force is not for this one
		if os.path.exists(get_stop_request_path()):
			os.unlink(get_stop_request_path())

		StopRequestsManager().start()


	def prep_updates(self):
		

		if sc4mp_nostart:
			return

		# Only the Windows executable can update itself
		if not (is_windows() and is_frozen()):
			return

		report("Preparing updates...")

		UpdatesManager().start()


	def prep_server_list(self):

		if sc4mp_nostart:
			return

		if not sc4mp_config["NETWORK"]["discoverable"]:
			return

		report("Preparing server list...")

		global sc4mp_server_list
		sc4mp_server_list = ServerList()
		sc4mp_server_list.start()


	def prep_events(self):

		if sc4mp_nostart:
			return

		report("Preparing events channel...")

		global sc4mp_event_channel
		sc4mp_event_channel = EventChannel()

		# Recent chat messages (sent to players when they subscribe), kept in `_Database/chat.jsonl` across restarts, and when each user last sent one
		global sc4mp_chat_history, sc4mp_chat_times, sc4mp_chat_lock, sc4mp_chat_filter, sc4mp_chat_appended
		sc4mp_chat_filter = None
		sc4mp_chat_history = deque(maxlen=max(0, int(sc4mp_config["CHAT"]["chat_history"] or 0)))
		sc4mp_chat_times = {}
		sc4mp_chat_appended = 0	# messages added to `chat.jsonl` since it was last rewritten
		sc4mp_chat_lock = th.Lock()
		chat_filename = os.path.join(sc4mp_server_path, "_Database", "chat.jsonl")
		try:
			with open(chat_filename, encoding="utf-8") as file:
				for line in file:
					try:
						sc4mp_chat_history.append(json.loads(line))
					except Exception:
						pass	# skip a line that was cut off
			with open(chat_filename, "w", encoding="utf-8") as file:	# keep only the recent messages
				for event in sc4mp_chat_history:
					file.write(json.dumps(event) + "\n")
		except FileNotFoundError:
			pass
		except Exception as e:
			show_error(f"An error occurred while loading the chat history.\n\n{e}")

		# Message of the day, shown again every `chat_motd_interval` minutes
		if sc4mp_config["CHAT"]["chat_motd"] and sc4mp_config["CHAT"]["chat_motd_interval"]:
			MotdManager().start()


	def prep_upnp(self):

		if sc4mp_config['NETWORK']['upnp']:

			print("Preparing UPnP port...")

			if not sc4mp_has_upnpclient:
				raise ServerException("UPnP requires the `upnpclient` module. Install the module or disable UPnP in `serverconfig.ini`, then restart the server.")

			port = sc4mp_config['NETWORK']['port']

			try:

				open_upnp_port(port, "TCP", "Created by SimCity 4 Multiplayer Project Server.")

			except Exception as e:

				raise ServerException(f"An error occurred while opening a port with UPnP. Disable UPnP in `serverconfig.ini`, forward port {port} manually, then restart the server.\n\n{e}") from e


class MotdManager(th.Thread):
	"""Shows the message of the day in chat again, to everyone online, every `chat_motd_interval` minutes."""


	def __init__(self):

		super().__init__(daemon=True)


	def run(self):

		try:

			set_thread_name("MotdThread", enumerate=False)

			while not sc4mp_server_running:
				time.sleep(SC4MP_DELAY)

			while sc4mp_server_running:
				time.sleep(60 * sc4mp_config["CHAT"]["chat_motd_interval"])
				sc4mp_event_channel.push('motd', {'motd': str(sc4mp_config["CHAT"]["chat_motd"])})

		except Exception as e:

			show_error(e)


class StopRequestsManager(th.Thread):
	"""Stops the server cleanly when asked to by another server process (`--stop`, or a server started from the same folder), instead of being ended by force."""


	def __init__(self):

		super().__init__(daemon=True)


	def run(self):

		try:

			global sc4mp_server_running

			set_thread_name("StopThread", enumerate=False)

			while not sc4mp_server_running:
				time.sleep(SC4MP_DELAY)

			while sc4mp_server_running:

				if os.path.exists(get_stop_request_path()):
					self.stop()

				time.sleep(SC4MP_DELAY)

		except Exception as e:

			show_error(e, no_ui=True)


	def stop(self):

		global sc4mp_server_running

		report("Stopping...")

		os.unlink(get_stop_request_path())

		# Stop accepting connections, and give the requests being handled a minute to finish
		sc4mp_server_running = False
		deadline = time.time() + 60
		while sc4mp_request_threads > 0 and time.time() < deadline:
			time.sleep(SC4MP_DELAY)

		save_databases()

		# Stop the system tray icon, so it doesn't stay in the tray after the process exits
		if sc4mp_system_tray_icon_manager:
			sc4mp_system_tray_icon_manager.icon.stop()

		# The main thread is waiting for a connection, so end the process from here
		os._exit(0)


class BackupsManager(th.Thread):
	


	def __init__(self):
		

		self.backup_dir = Path(sc4mp_server_path) / "_Backups"
		super().__init__()


	def run(self):
		

		try:

			global sc4mp_server_running

			set_thread_name("BakThread", enumerate=False)

			while not sc4mp_server_running and not sc4mp_server_stopped:
				
				time.sleep(SC4MP_DELAY)

			while sc4mp_server_running:

				# Delay
				sleep_while_running(3600 * sc4mp_config["BACKUPS"]["server_backup_interval"])

				while sc4mp_server_running:

					try:

						# Create backup	
						self.backup()

						# Break the loop if the backup was successful
						break

					except Exception as e:

						# Report error
						show_error(e)

						# Wait before retrying backup
						time.sleep(60)

		except Exception as e:

			fatal_error(e)


	def load_json(self, filename):
		
		try:
			with open(filename, 'r') as file:
				return json.load(file)
		except Exception:
			return {}


	def update_json(self, filename, data):
		
		# Write to a temporary file first so a crash or error mid-write can't truncate the original
		temp_filename = f"{filename}.tmp"
		with open(temp_filename, 'w') as file:
			json.dump(data, file, indent=4)
			file.flush()
			os.fsync(file.fileno())
		try:
			os.replace(temp_filename, filename)
		except PermissionError:
			# On Windows, the replace fails while another process or thread has the file open, so fall back to writing in place
			with open(filename, 'w') as file:
				json.dump(data, file, indent=4)
			os.unlink(temp_filename)


	def backup(self): #TODO stop backing up the backups subdirectory
		

		# Prune backups
		try:
			self.prune()
		except Exception as e:
			show_error("An error occurred while pruning backups.")

		# Report creating backups
		report("Creating backup...", self)

		# Loop through all files in server directory and append them to a list
		fullpaths = []
		for path, directories, files in os.walk(sc4mp_server_path):
			for file in files:
				if not os.path.abspath(os.path.join(sc4mp_server_path, "_Backups")) in os.path.abspath(path):
					fullpaths.append(os.path.join(path, file))

		# Create a files entry for the backup dictionary
		files_entry = {}

		# Loop through fullpaths and backup the files and add them to the files entry
		for fullpath in fullpaths:
			hashcode = md5(fullpath)
			filesize = os.path.getsize(fullpath)
			directory = os.path.join(sc4mp_server_path, "_Backups", "data")
			if not os.path.exists(directory):
				os.makedirs(directory)
			filename = os.path.join(directory, hashcode + "_" + str(filesize))
			if not os.path.exists(filename) or hashcode != md5(filename) or filesize != os.path.getsize(filename):
				report('- copying "' + fullpath + '"...', self)
				if os.path.exists(filename):
					os.remove(filename)
				shutil.copy(fullpath, filename)
			fullpath_entry = {}
			fullpath_entry["hashcode"] = hashcode
			fullpath_entry["size"] = filesize
			#fullpath_entry["backup_filename"] = filename
			files_entry[fullpath] = fullpath_entry

		# Create dictionary for backup and add the files entry
		backup_data = {}
		backup_data["files"] = files_entry

		# Update database
		backup_filename = os.path.join(sc4mp_server_path, "_Backups", datetime.now().strftime("%Y%m%d%H%M%S") + ".json")
		self.update_json(backup_filename, backup_data)

		# Report done
		report("- done.", self)


	def prune(self) -> None:
		"""
		Prunes the backup data by first removing any json backup records
		that are older than the retention period, then comparing the backup
		files to the entries in the remaining json files.
		"""
		report('Pruning backups...', self)
		max_server_backup_days = sc4mp_config["BACKUPS"]["max_server_backup_days"]

		if max_server_backup_days is not None:
			self.prune_backup_records(max_server_backup_days)

		self.prune_backup_data()


	def prune_backup_records(self, days: int) -> None:
		"""Delete expired backup records"""

		cutoff = datetime.now() - timedelta(days=days)

		for backup in self.backup_dir.glob('*.json'):
			backup_date = datetime.strptime(backup.stem, "%Y%m%d%H%M%S")
			if backup_date < cutoff:
				backup.unlink()


	def prune_backup_data(self) -> None:
		"""Delete unreferenced backup data"""

		# collect all backup references from json records
		referenced_files = self.get_referenced_files()

		# remove unreferenced backup files
		backup_file_dir = self.backup_dir / 'data'
		if backup_file_dir.exists():
			for file in [f for f in backup_file_dir.iterdir() if f.is_file()]:
				
				# parse hash and filesize from file name
				hashcode, size_str = file.stem.split('_')
				size = int(size_str)

				if (hashcode, size) not in referenced_files:
					file.unlink()


	def get_referenced_files(self) -> set[tuple[str, int]]:
		"""Return all referenced backup files as a set of tuples of (hashcode, size)"""
		# # types
		# FileDetail = TypedDict('FileDetail', {'hashcode': str, 'size': int})
		# BackupJSON = TypedDict('BackupJSON', {'files': "dict[str, FileDetail]"})

		referenced_files: set[tuple[str, int]] = set()

		for json_path in self.backup_dir.glob('*.json'):

			backup_json = load_json(json_path)

			for file_detail in backup_json['files'].values():
				hashcode = file_detail['hashcode']
				size = file_detail['size']
				referenced_files.add((hashcode, size))

		return referenced_files


class UpdatesManager(th.Thread):
	"""Checks for updates every few hours while the server runs, and installs them once the server isn't in use."""


	def __init__(self):

		super().__init__(daemon=True)


	def run(self):

		try:

			global sc4mp_server_running

			set_thread_name("UpdtMgrThread", enumerate=False)

			while not sc4mp_server_running:
				time.sleep(SC4MP_DELAY)

			while sc4mp_server_running:

				time.sleep(SC4MP_UPDATE_CHECK_INTERVAL)

				try:

					# Wait until the server isn't in use
					while sc4mp_server_running and not self.idle():
						time.sleep(60)

					if sc4mp_server_running and sc4mp_server.check_updates(periodic=True):
						self.exit()

				except Exception as e:

					show_error(f"An error occurred while checking for updates.\n\n{e}", no_ui=True)

		except Exception as e:

			show_error(e, no_ui=True)


	def idle(self) -> bool:
		"""Whether no requests are being handled and no city has been saved recently."""

		if sc4mp_request_threads > 0:
			return False

		if sc4mp_last_save is not None and datetime.now() - sc4mp_last_save < timedelta(seconds=SC4MP_UPDATE_IDLE_TIME):
			return False

		return True


	def exit(self):
		"""Exits the server so `updater.bat` can install the update (it starts the server again afterwards)."""

		global sc4mp_server_running

		report("Exiting to install the update...")

		# Stop accepting connections, and give the requests being handled a minute to finish
		sc4mp_server_running = False
		deadline = time.time() + 60
		while sc4mp_request_threads > 0 and time.time() < deadline:
			time.sleep(SC4MP_DELAY)

		save_databases()

		# Stop the system tray icon, so it doesn't stay in the tray after the process exits
		if sc4mp_system_tray_icon_manager:
			sc4mp_system_tray_icon_manager.icon.stop()

		# The main thread is waiting for a connection, so end the process from here
		os._exit(0)


class DatabaseManager(th.Thread, Database):


	def __init__(self, filename):

		th.Thread.__init__(self)
		Database.__init__(self, filename)

	
	def run(self):
	
		try:

			global sc4mp_server_running

			while not sc4mp_server_running and not sc4mp_server_stopped:
				time.sleep(SC4MP_DELAY)

			set_thread_name("DbThread")
			
			while sc4mp_server_running: 
				try:
					time.sleep(SC4MP_DELAY)
					self.update_json()
				except Exception as e:
					show_error(e)

			# Requests still being handled when the server stops can change the database (eg. a new token), so save once they finish
			deadline = time.time() + 60
			while sc4mp_request_threads > 0 and time.time() < deadline:
				time.sleep(SC4MP_DELAY)
			self.update_json()

		except Exception as e:

			fatal_error(e)


class RegionsManager(th.Thread):
	

	
	def __init__(self):
		

		super().__init__()

		self.regions_modified = False
		self.export_regions = False
		self.tasks = []
		self.admin_tasks = []	# admin actions waiting to be done, as (task ID, function, arguments) (see `RequestHandler.res_admin`)
		self.outputs = {}
		self.claims = {}	# accepted save pushes that founded or took over a city, by save ID
		self.md5s = {}	# the md5 of savegames by their path, with the size and modified time it was worked out for (see `get_md5`)
		#self.lastmtime = self.get_mtime()


	def run(self):
		

		try:

			global sc4mp_server_running

			while not sc4mp_server_running and not sc4mp_server_stopped:
				
				time.sleep(SC4MP_DELAY)

			set_thread_name("RgnThread", enumerate=False)
			
			while sc4mp_server_running:

				try:

					# Mark regions as modified if modification time changes
					#mtime = self.get_mtime()
					#if mtime != self.lastmtime:
					#	self.lastmtime = mtime
					#	self.regions_modified = True

					# Export regions if requested, otherwise check for new tasks. Saves and admin actions waiting to be processed go first, since
					# their launchers are waiting for the result (and the export then includes them)
					if self.export_regions and len(self.tasks) == 0 and len(self.admin_tasks) == 0:

						report("Exporting regions as requested...", self)

						export("regions")

						report("- done.", self)

						self.regions_modified = False
						self.export_regions = False

					else:

						# Check for the next task
						if len(self.tasks) > 0:

							# Get the next task
							task = self.tasks.pop(0)

							# Read values from tuple
							save_id, user_id, region, savegame, base_hashcode = task

							report('Processing task "' + save_id + '"...', self)

							# Another layer of exception handling so that the request handler isn't waiting around in the event of an error
							try:

								# Get values from savegame
								filename = savegame.filename
								savegameX = savegame.SC4ReadRegionalCity["tileXLocation"]
								savegameY = savegame.SC4ReadRegionalCity["tileYLocation"]
								savegameSizeX = savegame.SC4ReadRegionalCity["citySizeX"]
								savegameSizeY = savegame.SC4ReadRegionalCity["citySizeY"]
								savegameModeFlag = savegame.SC4ReadRegionalCity["modeFlag"]
								savegameCityName = savegame.SC4ReadRegionalCity["cityName"]
								savegameMayorName = savegame.SC4ReadRegionalCity["mayorName"]

								# Set "coords" variable. Used as a key in the region database and also for the name of the new save file
								coords = f'{savegameX}_{savegameY}'

								# Get region database
								data_filename = os.path.join(sc4mp_server_path, "Regions", region, "_Database", "region.json")
								data = self.load_json(data_filename)
								
								# Get city entry or get & set as empty dict if key does not exist
								entry = data.setdefault(coords, {})

								# Filter out cities that don't match the region configuration
								if entry is None:
									self.outputs[save_id] = "Invalid city location."
									entry = {}

								# Filter out claims on locked tiles
								if entry.get("locked", False):
									self.outputs[save_id] = "Tile is locked."

								# Filter out cities outside the bounds of the region (each pixel of `config.bmp` is one tile)
								try:
									region_width, region_height = get_bitmap_dimensions(os.path.join(sc4mp_server_path, "Regions", region, "config.bmp"))
								except Exception as e:
									show_error(f"Unable to read the region configuration for \"{region}\", skipping bounds check.\n\n{e}")
									region_width, region_height = None, None
								if region_width is not None and (savegameX + savegameSizeX > region_width or savegameY + savegameSizeY > region_height):
									self.outputs[save_id] = "Invalid city location."

								# Filter out godmode savegames if required
								if sc4mp_config["RULES"]["godmode_filter"]:
									if savegameModeFlag == 0:
										self.outputs[save_id] = "You must establish a city before claiming a tile."
								
								# Filter out cities of the wrong size
								if "size" in entry:
									if (savegameSizeX != savegameSizeY or savegameSizeX != entry["size"]):
										self.outputs[save_id] = "Invalid city size."

								# Filter out claims on tiles with unexpired claims of other users
								reclaimed = False
								if "owner" in entry:
									owner = entry["owner"]
									if (owner is not None and owner != user_id):
										if sc4mp_config["RULES"]["claim_duration"] is None:
											self.outputs[save_id] = "City already claimed."
										else:
											expires = datetime.strptime(entry["modified"], "%Y-%m-%d %H:%M:%S") + timedelta(days=sc4mp_config["RULES"]["claim_duration"])
											if expires > datetime.now():
												self.outputs[save_id] = "City already claimed."
										reclaimed = True

								# Filter out claims of savegames SC4 only rewrote as neighbours of the saved city, since their simulation date doesn't change (an older launcher can push one on its own, which skips savegame filter 2)
								if entry.get("owner") != user_id:
									if file_md5(savegame.decompress_subfile("2990c1e5")) in entry.get("date_subfile_hashes", []):
										self.outputs[save_id] = "Unpause the game, then retry."

								# Filter out cliams of users who have exhausted their region claims
								if ("owner" not in entry or entry["owner"] != user_id):
									if sc4mp_config["RULES"]["max_region_claims"] is not None:
										claims = len(list(filter(lambda x: x is not None and x.get("owner") == user_id, data.values())))
										if claims >= sc4mp_config["RULES"]["max_region_claims"]:
											self.outputs[save_id] = "Claim limit reached in this region."

								# Filter out claims of users who have exhausted their total claims
								#TODO

								# Filter out pushes of banned players, eg. banned by an admin while their push was being received
								#  -> Otherwise the push would claim back a city the ban unclaimed or reset
								if (sc4mp_users_database_manager.get(user_id) or {}).get("ban"):
									self.outputs[save_id] = "You are banned from this server."

								# Filter out savegames the region database can't be updated from (eg. a missing or broken budget subfile)
								#  -> This is checked before anything is changed, so a broken push can't change its neighbours or the city's savegame
								if save_id not in self.outputs:
									try:
										savegame.get_cSC4BudgetSimulator()
										file_md5(savegame.decompress_subfile("2990c1e5"))
									except Exception as e:
										print(f"[WARNING] Unable to read the budget or date of \"{savegameCityName}\": {e!r}")
										self.outputs[save_id] = "Invalid savegame."
									if savegameSizeX not in (1, 2, 4) or savegameSizeY != savegameSizeX:
										self.outputs[save_id] = "Invalid city size."

								# Proceed if save push has not been filtered out
								if save_id not in self.outputs:

									# Give the neighbours' savegames this city's deals with them (eg. selling power) and their end of its connections, like SC4 does
									#  -> If that fails, the push is stored as it is, and the neighbours that weren't synced yet aren't synced
									synced_neighbors = []
									kept_savegame = None
									synced_deals = entry.get("synced_deals", [])
									try:
										kept_savegame, synced_neighbors, synced_deals = self.sync_neighbors(save_id, user_id, region, data, coords, savegame, base_hashcode)
									except Exception as e:
										print(f"[WARNING] Unable to sync the neighbours of \"{savegameCityName}\": {e!r}")

									# The neighbours' savegames were replaced, so the region database gets their new hashcodes now
									#  -> That way it matches the files on disk even if storing this city fails
									if synced_neighbors:
										self.update_json(data_filename, data)

									kept_something = kept_savegame is not None
									pushed_filename = savegame.filename
									if kept_something:
										savegame.close()
										savegame = kept_savegame
									filename = savegame.filename

									# Copy save file from temporary directory to backup directory
									backup_directory = os.path.join(sc4mp_server_path, "Regions", region, "_Backups", coords)
									if not os.path.exists(backup_directory):
										os.makedirs(backup_directory)
									self.prune_savegame_backups(backup_directory)
									# Also the savegame as it was pushed, if the server kept something in it
									#  -> The mayor may go on playing from it, and their next push must find the savegame it started from (see `sync_neighbors`)
									#  -> It's copied before the stored one, so the stored one is the newest backup
									if kept_something and base_hashcode is not None:
										shutil.copy(pushed_filename, self.get_backup_filename(backup_directory))
									shutil.copy(filename, self.get_backup_filename(backup_directory))

									# The previous save file, deleted only once the new one is stored and recorded
									previous_filename = entry.get("filename")

									# Set new filename
									new_filename = set_savegame_filename(savegameX, savegameY, savegameCityName, savegameMayorName, savegameModeFlag)
									new_filename_oldscheme = f"{coords}.sc4"

									# Copy save file from temporary directory to regions directory (use old naming scheme if new one causes an error)
									# The copy replaces the old file in one step, so the city always has a whole savegame, even if the server stops midway.
									destination_directory = os.path.join(sc4mp_server_path, "Regions", region)
									try:
										destination = os.path.join(destination_directory, new_filename)
										self.store_file(filename, destination)
									except Exception:
										new_filename = new_filename_oldscheme
										destination = os.path.join(destination_directory, new_filename)
										self.store_file(filename, destination)

									# Whether the new file has another name than the previous one (eg. the city was renamed), so both are on disk for now
									renamed = previous_filename is None or os.path.normcase(previous_filename) != os.path.normcase(new_filename)

									try:

										# Set entry values
										# A city is new if it's established on a tile that never had one: no established savegame (`gamemode`) and no mayor name, which only established cities have
										founded = savegameModeFlag != 0 and not entry.get("gamemode") and not entry.get("mayor_name")
										entry["filename"] = new_filename
										entry["owner"] = user_id
										entry["modified"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
										entry["reclaimed"] = reclaimed or entry.get("reclaimed", False)
										if synced_deals:
											entry["synced_deals"] = synced_deals
										else:
											entry.pop("synced_deals", None)
										if reclaimed:
											entry["last_mayor_name"] = entry.get("mayor_name", None)
										set_savegame_data(entry, savegame)

										# Update database
										self.update_json(data_filename, data)

									except Exception:

										# The region database still has the previous file, so a new file with another name is removed
										#  -> Otherwise the tile would have two savegames, and the game would show two cities on it
										if renamed:
											os.remove(destination)
										raise

									# Delete previous save file if it has another name
									#  -> Only now, so a failure before this leaves the city with its previous savegame
									#  -> A file that can't be deleted is only reported, since the new savegame is already stored and recorded
									if renamed and previous_filename is not None:
										previous_path = os.path.join(destination_directory, previous_filename)
										try:
											if os.path.exists(previous_path):
												os.remove(previous_path)
										except Exception as e:
											print(f"[WARNING] Unable to delete the previous savegame of \"{savegameCityName}\": {e!r}")

									# Mark regions as modified
									self.regions_modified = True

									# Players are called in chat by the mayor name of the last city they founded, since cities they take over keep the previous mayor's name
									if founded and savegameMayorName:
										sc4mp_users_database_manager[user_id]["founded_mayor_name"] = savegameMayorName

									# Report success (and new cities and cities taken over from other mayors, which are announced in chat)
									if founded or reclaimed:
										self.claims[save_id] = {
											'city': savegameCityName,
											'region': region,
											'coords': (savegameX, savegameY),
											'reclaimed': not founded
										}
									self.outputs[save_id] = "ok"

									# Push channel event
									# Also to the mayor who pushed it if the server kept something in it (see `sync_neighbors`), so their launcher downloads it
									#  -> Not with older launchers (no `base_hashcode`), which would replace the city's savegame while the game has it open
									exclude = [user_id]
									if kept_something and base_hashcode is not None:
										exclude = None
									sc4mp_event_channel.push(
										'save', {
											'user_id': user_id,
											'save_id': save_id,
											'region': region,
											'coords': (savegameX, savegameY),
											'filename': entry['filename']
										},
										exclude=exclude
									)

									# And for the neighbours the server changed
									#  -> Not to a neighbour's mayor whose launcher is older or not known yet, since they may have that city open in the game
									#  -> An older launcher would replace its savegame while the game has it open, and newer ones are only known once they push
									#  -> So a mayor with a newer launcher who hasn't pushed to this server yet only gets the change when the launcher next compares all savegames (eg. when it reconnects), and the server keeps its change in their next push either way (see `sync_neighbors`)
									for neighbor_coords in synced_neighbors:
										neighbor_owner = data[neighbor_coords].get("owner")
										neighbor_exclude = None
										if neighbor_owner is not None and not (sc4mp_users_database_manager.get(neighbor_owner) or {}).get("sends_base_hashcodes"):
											neighbor_exclude = [neighbor_owner]
										sc4mp_event_channel.push(
											'save', {
												'user_id': user_id,
												'save_id': save_id,
												'region': region,
												'coords': tuple(int(value) for value in neighbor_coords.split("_")),
												'filename': data[neighbor_coords]['filename']
											},
											exclude=neighbor_exclude
										)

							except Exception as e:

								# Report an error to the request handler
								self.outputs[save_id] = "Unexpected server-side error."

								# Show the error, but carry on with the next task, since the other players' saves are waiting
								show_error(e)

							finally:

								# Close the savegame so its temporary file can be deleted (Windows can't delete open files)
								savegame.close()

							report("- done.", self)

						elif len(self.admin_tasks) > 0:

							# Do the next admin action (see `RequestHandler.res_admin`), and report the result to the request handler, like for saves
							task_id, function, arguments = self.admin_tasks.pop(0)
							try:
								function(*arguments)
								self.outputs[task_id] = "ok"
							except ServerException as e:
								self.outputs[task_id] = str(e)	# why it couldn't be done (eg. there's no city at the tile)
							except Exception as e:
								self.outputs[task_id] = "Unexpected server-side error."
								show_error(e)

						else:

							# Clean up inbound temporary files and outputs
							try:
								path = os.path.join(sc4mp_server_path, "_Temp", "inbound")
								for directory in os.listdir(path):
									if directory in self.outputs:

										shutil.rmtree(os.path.join(path, directory))

										# sleep to allow RequestHandler.save() time to check for success #TODO better solution needed, but this works for now
										time.sleep(2 * SC4MP_DELAY)

										self.outputs.pop(directory)

							except Exception as e:
								pass

							# Delete old exports once the requests reading from them are done
							sc4mp_regions_exports.delete_old()
							
							time.sleep(SC4MP_DELAY)

				except Exception as e:

					show_error(e)

					time.sleep(5)

		except Exception as e:

			fatal_error(e)


	def load_json(self, filename):
		"""
		Returns the region database in `filename`, or an empty one if there's no file yet.

		A file that can't be read raises an error, so the push is refused.
		Otherwise the push would be stored in an empty database, which would then replace the file and lose every other city.
		"""

		try:
			with open(filename, 'r') as file:
				return json.load(file)
		except FileNotFoundError:
			return {}

	
	def update_json(self, filename, data):
		
		# Write to a temporary file first so a crash or error mid-write can't truncate the original
		temp_filename = f"{filename}.tmp"
		with open(temp_filename, 'w') as file:
			json.dump(data, file, indent=4)
			file.flush()
			os.fsync(file.fileno())
		try:
			self.replace_file(temp_filename, filename)
		except Exception:
			os.unlink(temp_filename)
			raise


	REPLACE_ATTEMPTS = 20	# times a file is tried to be replaced before giving up (see `replace_file`)


	def replace_file(self, source, destination):
		"""
		Moves `source` over `destination` in one step, trying again for a moment if it fails with a permission error.

		On Windows, a file can't be replaced while another process or thread has it open (eg. while it's being copied for a download).
		That's only for a moment, so it's tried again.
		If it still fails, the error is raised, and the destination is left as it was.
		"""

		for attempt in range(self.REPLACE_ATTEMPTS):
			try:
				os.replace(source, destination)
				return
			except PermissionError:
				if attempt == self.REPLACE_ATTEMPTS - 1:
					raise
				time.sleep(SC4MP_DELAY)


	def store_file(self, source, destination):
		"""
		Copies `source` to `destination`, replacing it.

		The copy is written next to the destination first, then put in its place in one step.
		So a crash or error can't leave the destination missing or only partly written.
		"""

		temp_filename = f"{destination}.tmp"
		try:
			shutil.copy(source, temp_filename)
			with open(temp_filename, "r+b") as file:	# for writing, since Windows can't flush a file opened only for reading
				file.flush()
				os.fsync(file.fileno())
			self.replace_file(temp_filename, destination)
		except Exception:
			if os.path.exists(temp_filename):
				os.remove(temp_filename)
			raise


	def get_mtime(self):

		return os.path.getmtime(os.path.join(sc4mp_server_path, "Regions"))


	def change_city(self, admin_user_id, action, region, coords):
		"""
		Unclaims, resets, locks or unlocks the city at a tile (`coords`, as in `region.json`), as an admin asked (see `RequestHandler.res_admin`).

		- "unclaim": the city has no owner, and keeps its savegame, so anyone can take it over (its previous mayor too).
		- "reset": see `reset_city`.
		- "lock": nobody can save the city, its owner included, and it keeps its owner. "unlock" lets them again.

		Raises `ServerException` with the reason if it can't (eg. there's no city at the tile), before anything is changed.
		"""

		data_filename = os.path.join(sc4mp_server_path, "Regions", region, "_Database", "region.json")
		data = self.load_json(data_filename)
		entry = data.get(coords)
		if not isinstance(entry, dict) or not entry.get("filename"):
			raise ServerException(f"There's no city at {coords} in \"{region}\".")
		owner = entry.get("owner")

		if action == "unclaim":
			entry["owner"] = None
			self.update_json(data_filename, data)
			report(f"Admin {admin_user_id} unclaimed {coords} in \"{region}\" from {owner}.", self)
		elif action == "reset":
			self.reset_city(region, data_filename, data, coords)
			report(f"Admin {admin_user_id} reset {coords} in \"{region}\" to \"{data[coords]['filename']}\" (owner was {owner}).", self)
		else:
			entry["locked"] = action == "lock"
			self.update_json(data_filename, data)
			report(f"Admin {admin_user_id} {action}ed {coords} in \"{region}\".", self)

		# Players get the change like a save: the next regions request exports the regions again, and a `save` event makes launchers ask for them
		#  -> Not to the tile's mayor if their launcher is older or not known yet, since they may have the city open in the game
		#  -> An older launcher would replace its savegame while the game has it open (the same as for the neighbours a save changes, see `run`)
		self.regions_modified = True
		exclude = None
		if owner is not None and not (sc4mp_users_database_manager.get(owner) or {}).get("sends_base_hashcodes"):
			exclude = [owner]
		sc4mp_event_channel.push(
			'save', {
				'user_id': admin_user_id,
				'region': region,
				'coords': tuple(int(value) for value in coords.split("_")),
				'filename': data[coords]['filename']
			},
			exclude=exclude
		)


	def get_reset_filename(self, region, coords, entry):
		"""
		Returns the savegame the city at `coords` (with its `entry` in the region database) is reset to (see `reset_city`).

		Raises `ServerException` if there's none.
		"""

		reset_filename = entry.get("reset_filename")
		if reset_filename:
			reset_filename = os.path.join(sc4mp_server_path, "Regions", region, reset_filename)
		if not reset_filename or not os.path.isfile(reset_filename):
			raise ServerException(f"There's no savegame to reset {coords} in \"{region}\" to.")
		return reset_filename


	def reset_city(self, region, data_filename, data, coords):
		"""
		Puts back the savegame the tile at `coords` had in the region when the server first ran (`_Backups/<x>_<y>/reset.sc4`), with no owner.

		It's stored and recorded the same way as a pushed savegame (see `run`).
		So the tile always has one whole savegame that matches its entry in the region database (`data`, written to `data_filename`).
		The savegame it replaces is kept as a backup first, so a reset can be undone.
		The neighbours keep their savegames as they are, as when a host puts back a savegame by hand.
		So their deals and connections with the city may not match it until they're next saved.

		Raises `ServerException` if there's no savegame of that tile to put back, before anything is changed.
		"""

		region_path = os.path.join(sc4mp_server_path, "Regions", region)
		entry = data[coords]
		reset_filename = self.get_reset_filename(region, coords, entry)

		# The new entry, worked out from the reset savegame before anything is changed
		#  -> Without the claim, or the neighbours whose deals with the city the server changed (`synced_deals`, see `sync_neighbors`)
		#  -> Those were the replaced city's deals, not the reset savegame's
		new_entry = dict(entry)
		new_entry["date_subfile_hashes"] = list(entry.get("date_subfile_hashes", []))	# a copy, since `set_savegame_data` adds to it
		new_entry["owner"] = None
		new_entry.pop("reclaimed", None)
		new_entry.pop("synced_deals", None)
		with SC4Savegame(reset_filename, error_callback=show_error) as savegame:
			region_view = savegame.get_SC4ReadRegionalCity()
			if f'{region_view["tileXLocation"]}_{region_view["tileYLocation"]}' != coords:
				raise ServerException(f"The savegame to reset {coords} in \"{region}\" to isn't of that tile.")
			set_savegame_data(new_entry, savegame)
			new_filename = set_savegame_filename(region_view["tileXLocation"], region_view["tileYLocation"], region_view["cityName"], region_view["mayorName"], region_view["modeFlag"])
		new_entry["filename"] = new_filename

		# Keep the savegame it replaces as a backup, like a pushed one
		#  -> It may not be one yet (eg. a neighbour's push changed it, and the savegame from before that was backed up)
		previous_filename = entry["filename"]
		previous_path = os.path.join(region_path, previous_filename)
		if os.path.exists(previous_path):
			backup_directory = os.path.join(region_path, "_Backups", coords)
			os.makedirs(backup_directory, exist_ok=True)
			self.prune_savegame_backups(backup_directory)
			shutil.copy(previous_path, self.get_backup_filename(backup_directory))

		# Then store and record it, like a pushed savegame
		destination = os.path.join(region_path, new_filename)
		self.store_file(reset_filename, destination)
		renamed = os.path.normcase(previous_filename) != os.path.normcase(new_filename)
		try:
			data[coords] = new_entry
			self.update_json(data_filename, data)
		except Exception:
			# The region database still has the previous savegame, so a new file with another name is removed
			#  -> Otherwise the tile would have two savegames, and the game would show two cities on it
			data[coords] = entry
			if renamed:
				os.remove(destination)
			raise

		# Delete the previous savegame if it has another name
		#  -> Only now, so a failure before this leaves the city as it was
		#  -> A file that can't be deleted is only reported, since the reset savegame is already stored and recorded
		if renamed and os.path.exists(previous_path):
			try:
				os.remove(previous_path)
			except Exception as e:
				print(f"[WARNING] Unable to delete the previous savegame of {coords} in \"{region}\": {e!r}")


	def ban(self, admin_user_id, target, level):
		"""
		Bans a player (`target`, by the user ID the server knows them by), as an admin asked (see `RequestHandler.res_admin`), at a `level`:
		- "ban": they can't log in, save or chat. Their cities stay theirs.
		- "ip": the IP addresses they've used are banned too, so they can't come back with another user ID.
		- "unclaim": their cities are unclaimed too (see `change_city`).
		- "reset": their cities are reset too (see `reset_city`).

		The ban is checked at every request that logs in (see `RequestHandler.authenticate_user`), and for pushes already received (see `run`).
		Raises `ServerException` if one of their cities can't be reset, before anything is changed.
		See `unban` for lifting it.
		"""

		# Their cities, found first, so a city that can't be reset refuses the ban before anything is changed
		cities = []
		if level in ("unclaim", "reset"):
			regions_path = os.path.join(sc4mp_server_path, "Regions")
			for region in os.listdir(regions_path):
				data_filename = os.path.join(regions_path, region, "_Database", "region.json")
				if not os.path.isfile(data_filename):
					continue	# not a region (eg. the `Downloads` folder SC4 creates)
				for coords, entry in self.load_json(data_filename).items():
					if not isinstance(entry, dict) or not entry.get("filename") or entry.get("owner") != target:
						continue
					if level == "reset":
						self.get_reset_filename(region, coords, entry)
					cities.append((region, coords))

		user_entry = sc4mp_users_database_manager[target]
		user_entry["ban"] = True
		if level == "ip":
			addresses = user_entry.get("clients", [])
			for address in addresses:
				# Each address lists the players whose IP bans it's banned for (`banned_with`), so `unban` can tell which bans it's part of
				#  -> An address two banned players used stays banned until both are unbanned
				#  -> An address the host banned by hand has no list, and is left as it is, so an unban never lifts it
				client_entry = sc4mp_clients_database_manager.setdefault(address, {})
				if not client_entry.get("ban"):
					client_entry["ban"] = True
					client_entry["banned_with"] = [target]
				elif isinstance(client_entry.get("banned_with"), list) and target not in client_entry["banned_with"]:
					client_entry["banned_with"].append(target)
			report(f"Admin {admin_user_id} banned {target} and the IP addresses they've used: {', '.join(addresses) or 'none'}.", self)
		else:
			report(f"Admin {admin_user_id} banned {target}.", self)

		# Each city is changed and recorded on its own
		#  -> If one fails, the ones before it stay done, each with a savegame that matches its entry
		#  -> The ban can then be tried again for the rest, since it only finds the cities the player still owns
		for region, coords in cities:
			self.change_city(admin_user_id, level, region, coords)


	def unban(self, admin_user_id, target):
		"""
		Lifts a player's ban (see `ban`), as an admin asked (see `RequestHandler.res_admin`).

		Also lifts the IP bans their ban added, on the addresses no other player's IP ban is still for (`banned_with`).
		An address the host banned by hand stays banned.
		The cities their ban unclaimed or reset aren't given back, since other players may have taken them over since.
		It's done on this thread, like bans, so a ban and an unban are always done in the order they were asked for.
		"""

		user_entry = sc4mp_users_database_manager[target]
		user_entry["ban"] = False

		# Only the addresses they've used can have their IP ban, since a ban only bans those (and the list only grows)
		lifted = []
		for address in user_entry.get("clients", []):
			client_entry = sc4mp_clients_database_manager.get(address)
			if not isinstance(client_entry, dict) or not isinstance(client_entry.get("banned_with"), list) or target not in client_entry["banned_with"]:
				continue
			client_entry["banned_with"].remove(target)
			if not client_entry["banned_with"]:
				client_entry["ban"] = False
				client_entry.pop("banned_with")
				lifted.append(address)

		if lifted:
			report(f"Admin {admin_user_id} unbanned {target} and lifted the IP ban on: {', '.join(lifted)}.", self)
		else:
			report(f"Admin {admin_user_id} unbanned {target}.", self)


	# The connection types that are networks SC4 builds at the border
	#  -> Rail, road, highway, power line, pipe, subway, light rail, avenue, the NAM's RHW, monorail and ground highway
	#  -> Not 9, which SC4 adds wherever water meets the border, so it isn't a network
	#  -> Streets and one-way roads make no connections, so they have no type
	NETWORK_CONNECTION_TYPES = (1, 2, 3, 4, 5, 6, 7, 8, 10, 11, 12)

	MAX_SYNCED_DEALS = 6	# deals between two cities: one of each type (buying and selling power, water and garbage)

	# Connection changes synced to one neighbour in one push: one for each cell of the longest border two cities can share (4 tiles of 64 cells)
	#  -> That's more than a mayor makes between saves, even a whole border of connections the first time a city is pushed
	#  -> But a broken or malicious push can't fill the neighbour's list
	MAX_SYNCED_CONNECTIONS = 256

	# The amounts (eg. of power) and price of a deal synced to a neighbour. The deals of real savegames are for 1,000 and cost 151
	#  -> So these are far more than a real city's, but not amounts that break the neighbour's budget
	MAX_DEAL_AMOUNT = 1_000_000
	MAX_DEAL_PRICE = 1_000_000

	DEAL_SIZE = 76	# bytes of a deal synced to a neighbour: the size of real ones, which have no properties, so a deal can't carry other data in them

	# A city's newest savegame backups, which pruning never deletes, since a mayor's next push may have started from one (see `sync_neighbors`)
	KEPT_RECENT_BACKUPS = 10


	def get_md5(self, path):
		"""
		Returns the md5 of a savegame.

		It's remembered with the file's size and modified time, and worked out again only if one of them changed.
		Only for backups: they never change once written, and reading whole savegames on every push would make the other pushes wait.
		Not for the cities' savegames, which can be replaced by one of the same size within the modified time's precision.
		"""

		stat = os.stat(path)
		remembered = self.md5s.get(path)
		if remembered is not None and remembered[0] == stat.st_size and remembered[1] == stat.st_mtime_ns:
			return remembered[2]
		hashcode = md5(path)
		self.md5s[path] = (stat.st_size, stat.st_mtime_ns, hashcode)
		return hashcode


	def prune_savegame_backups(self, backup_directory):
		"""
		Deletes random savegame backups in `backup_directory` until there are no more than `max_savegame_backups`.

		Never `reset.sc4`, or the newest few, since a mayor's next push may have started from one of them (see `sync_neighbors`).
		"""

		maximum = sc4mp_config["BACKUPS"]["max_savegame_backups"]
		if maximum is None:
			return
		kept = min(self.KEPT_RECENT_BACKUPS, max(maximum - 1, 0))	# within the maximum, with room for `reset.sc4`
		filenames = self.get_backup_filenames(backup_directory)
		deletable = filenames[:len(filenames) - kept]
		while deletable and len(os.listdir(backup_directory)) > maximum:
			delete_filename = random.choice(deletable)
			deletable.remove(delete_filename)
			os.remove(os.path.join(backup_directory, delete_filename))
			self.md5s.pop(os.path.join(backup_directory, delete_filename), None)


	def get_backup_filenames(self, backup_directory):
		"""
		Returns the names of the savegame backups in `backup_directory`, oldest first, without `reset.sc4`.

		They're sorted by when they were written, not by name.
		The names are in local time, so they go back an hour when the clocks change.
		Backups written within the same moment are sorted by name, which numbers them in order (see `get_backup_filename`).
		"""

		filenames = [filename for filename in os.listdir(backup_directory) if filename != "reset.sc4"]
		return sorted(filenames, key=lambda filename: (os.path.getmtime(os.path.join(backup_directory, filename)), filename))


	def get_backup_filename(self, backup_directory):
		"""
		Returns the path for a new savegame backup in `backup_directory`, named by the time it's made.

		A number is added if a backup was already made in that second (eg. a city pushed right after a neighbour's push synced it).
		So it doesn't replace that one.
		"""

		name = datetime.now().strftime("%Y%m%d%H%M%S")
		filename = os.path.join(backup_directory, f"{name}.sc4")
		number = 1
		while os.path.exists(filename):
			filename = os.path.join(backup_directory, f"{name}_{number:03}.sc4")	# padded, so _010 sorts after _002
			number += 1
		return filename


	def sync_neighbors(self, save_id, user_id, region, data, coords, savegame, base_hashcode):
		"""
		Makes the changes SC4 would make to the neighbours' savegames when it saves this city.

		When SC4 saves a city, it also rewrites the neighbours' savegames.
		It gives them their deals with the saved city (eg. buying its power).
		And it gives them the connections (eg. a power line) made or removed at their border, which SC4 builds or removes on their
		side when they're next loaded.
		Only the saved city is pushed, so on the server a deal cancelled in one city would come back from the other's savegame.
		And a neighbour would never get its end of a connection.
		So the server makes the same changes to the neighbours' savegames, worked out from the pushed savegame.
		Only the cities along its edges are changed.

		A mayor may have had their city open while a neighbour changed the deals with it on the server.
		Then their push doesn't have the change.
		So the launcher sends the md5 of the savegame the game had when it saved (`base_hashcode`).
		That's the one it loaded, or a later copy from the server whose changes the SC4MP DLL made in game.
		What happens depends on which savegame that is:
		- The server's savegame: the push has what the mayor saw, so its deals are synced.
		- An older one of the server's, found in the backups: the deals the mayor changed since are synced.
		  The deals the server changed since (`synced_deals`) that the mayor didn't change are kept as they are on the server.
		  They're also kept in the pushed savegame.
		  So are the connection changes still waiting for the city on the server, other than the ones the game made when it loaded it.
		  And the connections the mayor removed since are removed from the neighbours.
		- Another one: the deals the server changed since are kept as they are on the server.
		  So are the connection changes still waiting for the city there.
		- None (older launchers, or the game monitor didn't see the city load): the same as for another one.
		  Except that a push with deals with that neighbour is synced, since the mayor made or kept them.
		Nothing is kept in a city pushed by a mayor who isn't the tile's owner (eg. on a reclaimed tile).
		That's another city, without the previous one's deals and connections.

		Returns three things:
		- A copy of the pushed savegame with what was kept, or `None` if nothing was.
		- The coordinates of the neighbours whose savegames were replaced.
		- The city's new `synced_deals`, which the caller stores with the city, since they're only true once it's stored.
		The neighbours are changed one by one, and one that can't be changed is skipped.
		Nothing that can fail runs after a neighbour was replaced, so the caller always learns which neighbours were.
		"""

		entry = data[coords]

		region_view = savegame.get_SC4ReadRegionalCity()
		if region_view["neighborDeals"] is None:
			print(f"[WARNING] Unable to read the region view of {coords}, so its neighbours aren't synced.")
			return None, [], entry.get("synced_deals", [])	# eg. a savegame of another version of SC4
		tile = (region_view["tileXLocation"], region_view["tileYLocation"])
		size = region_view["citySizeX"]

		# The cities of the region, by the tiles they're on, to find the city a tile is in
		city_tiles = {}
		for city_coords, city_entry in data.items():
			try:
				x, y = [int(value) for value in city_coords.split("_")]
			except ValueError:
				continue
			if city_coords != coords and city_entry and city_entry.get("filename") and isinstance(city_entry.get("size"), int) and 0 < city_entry["size"] <= 4:
				for tile_x in range(x, x + city_entry["size"]):
					for tile_y in range(y, y + city_entry["size"]):
						city_tiles[(tile_x, tile_y)] = city_coords
		for tile_x in range(tile[0], tile[0] + size):
			for tile_y in range(tile[1], tile[1] + size):
				city_tiles[(tile_x, tile_y)] = coords

		def get_deal_coords(deal):
			"""
			The coordinates of the other city of one of this city's deals.

			`None` if it isn't a deal of a known type between this city and another.
			"""
			if struct.unpack_from("<I", deal, 2)[0] not in range(0x4773ffe0, 0x4773ffe6):
				return None
			deal_cities = [city_tiles.get(deal_tile) for deal_tile in SC4Savegame.get_neighbor_deal_tiles(deal)]
			if coords not in deal_cities:
				return None
			for deal_coords in deal_cities:
				if deal_coords != coords:
					return deal_coords
			return None

		def get_deals(deals, neighbor_coords):
			"""
			This city's deals with a neighbour.
			"""
			return [deal for deal in deals[0] + deals[1] if get_deal_coords(deal) == neighbor_coords]

		def is_valid_deal(deal):
			"""
			Whether a deal of this city can be copied into a neighbour's savegame: it looks exactly like a real city's deal.

			The pushed savegame comes from a player, so a broken or malicious one mustn't give the neighbour a deal that costs or pays
			an absurd amount, or that carries other data in its properties.
			Real deals are 76 bytes, with no properties: the count of properties (after their list's version, at 66) is 0.
			Their amounts (at 14, 18 and 50) and their price (at 22) must be ones a real city's deal can have.
			"""
			if len(deal) != self.DEAL_SIZE or struct.unpack_from("<I", deal, 68)[0] != 0:
				return False
			for offset in (14, 18, 50):
				amount = struct.unpack_from("<i", deal, offset)[0]
				if not 0 <= amount <= self.MAX_DEAL_AMOUNT:
					return False
			price = struct.unpack_from("<q", deal, 22)[0]
			return 0 <= price <= self.MAX_DEAL_PRICE

		def get_deal_meanings(deals):
			"""
			What deals are, as `(type, seller's tile, buyer's tile)`, with the buying type (eg. buying power) for both sides.

			The two cities' records of the same deal differ: one buys what the other sells, and the two tiles are swapped.
			So deals are compared by this, not by their bytes.
			"""
			meanings = set()
			for deal in deals:
				deal_type = struct.unpack_from("<I", deal, 2)[0]
				other_tile, city_tile = SC4Savegame.get_neighbor_deal_tiles(deal)
				if deal_type % 2 == 1:
					meanings.add((deal_type - 1, city_tile, other_tile))	# a selling type, which comes right after its buying type
				else:
					meanings.add((deal_type, other_tile, city_tile))
			return meanings

		def get_neighbor_cell(connection, neighbor_x, neighbor_y, neighbor_size):
			"""
			The cell of the neighbour's end of one of this city's connections, in the neighbour's cells.

			`None` if the connection doesn't go to that neighbour.
			A connection's `x` and `z` are the cell just outside the city's edge, which is just inside the neighbour's edge.
			The neighbour's end is recorded the same way: the cell just outside the neighbour's edge.
			That's the cell just inside this city's edge, counted from the neighbour's corner.
			"""
			_, x, z = connection
			inner_x = min(max(x, 0), size * 64 - 1)
			inner_z = min(max(z, 0), size * 64 - 1)
			if (inner_x == x) == (inner_z == z):
				return None	# not at an edge, or at a corner
			neighbor_cell_x = (tile[0] - neighbor_x) * 64 + inner_x
			neighbor_cell_z = (tile[1] - neighbor_y) * 64 + inner_z
			beside = neighbor_cell_x in (-1, neighbor_size * 64) and 0 <= neighbor_cell_z < neighbor_size * 64
			above_or_below = neighbor_cell_z in (-1, neighbor_size * 64) and 0 <= neighbor_cell_x < neighbor_size * 64
			if not beside and not above_or_below:
				return None
			return neighbor_cell_x, neighbor_cell_z

		temp_directory = os.path.join(sc4mp_server_path, "_Temp", "inbound", save_id, "neighbors")
		os.makedirs(temp_directory, exist_ok=True)

		# The server's savegame of this city, and whether the push started from it
		previous_region_view = None
		started_from_server = True
		if entry.get("filename"):
			previous_filename = os.path.join(sc4mp_server_path, "Regions", region, entry["filename"])
			if os.path.exists(previous_filename):
				with SC4Savegame(previous_filename, error_callback=show_error) as previous:
					previous_region_view = previous.get_SC4ReadRegionalCity()
				if previous_region_view["neighborDeals"] is None or (previous_region_view["tileXLocation"], previous_region_view["tileYLocation"]) != tile:
					print(f"[WARNING] Unable to read the region view of the server's savegame of {coords}, so its neighbours aren't synced.")
					return None, [], entry.get("synced_deals", [])
				started_from_server = base_hashcode == md5(previous_filename)	# not remembered, since this file is replaced in place, maybe within the same second

		# Otherwise the older savegame of the server's that the push started from, if it's in the backups
		#  -> All of the city's backups are checked, newest first, since every neighbour's push that changes this city adds one
		#  -> In a busy region, the savegame a mayor loaded can be many backups old by the time they save
		#  -> Their md5s are remembered (see `get_md5`), so each backup is only read once
		base_region_view = None
		if not started_from_server and base_hashcode is not None:
			backup_directory = os.path.join(sc4mp_server_path, "Regions", region, "_Backups", coords)
			if os.path.isdir(backup_directory):
				for backup_filename in reversed(self.get_backup_filenames(backup_directory)):
					backup_path = os.path.join(backup_directory, backup_filename)
					if os.path.isfile(backup_path) and self.get_md5(backup_path) == base_hashcode:
						with SC4Savegame(backup_path, error_callback=show_error) as base:
							base_region_view = base.get_SC4ReadRegionalCity()
						if base_region_view["neighborDeals"] is None or (base_region_view["tileXLocation"], base_region_view["tileYLocation"]) != tile:
							base_region_view = None
						break

		def get_waiting_connections(view):
			"""
			The connections a city has, or is about to get when it's next loaded.
			"""
			waiting = set(view["neighborConnections"])
			for change in view["pendingConnections"]:
				connection_type, x, z, added = struct.unpack("<IiiB", change)
				if added:
					waiting.add((connection_type, x, z))
				else:
					waiting.discard((connection_type, x, z))
			return waiting

		# Whether to keep what the server changed in this city since it was loaded
		#  -> Not if the push started from the server's savegame, since it has the changes
		#  -> Not if it's from another mayor (eg. on a reclaimed tile), whose city isn't the one the server changed
		keep = not started_from_server and entry.get("owner") == user_id

		# The neighbours whose deals with this city are kept as they are on the server, and those deals
		#  -> They're among the neighbours whose deals with this city the server changed since it was last pushed from the server's savegame
		kept_from = []
		kept_deals = []
		if keep:
			for neighbor_coords in entry.get("synced_deals", []):
				deals = get_deals(region_view["neighborDeals"], neighbor_coords)
				server_deals = get_deals(previous_region_view["neighborDeals"], neighbor_coords)
				if get_deal_meanings(deals) == get_deal_meanings(server_deals):
					continue	# the push has them, so the mayor has them now
				if base_hashcode is None and deals:
					continue	# the mayor made or kept deals with that neighbour
				if base_region_view is not None and get_deal_meanings(deals) != get_deal_meanings(get_deals(base_region_view["neighborDeals"], neighbor_coords)):
					continue	# the mayor changed them since (eg. cancelled one), so theirs are synced
				kept_from.append(neighbor_coords)
				kept_deals += server_deals

		# Keep those deals as they are on the server, and the connection changes still waiting for this city there
		#  -> The game makes waiting changes when it loads the city, so the ones still waiting on the server are the ones it didn't load
		kept_savegame = None
		if keep:
			deals = [[deal for deal in deals_list if get_deal_coords(deal) not in kept_from] for deals_list in region_view["neighborDeals"]]
			deals[1] += kept_deals
			pending = list(region_view["pendingConnections"])
			base_pending = []
			if base_region_view is not None:
				base_pending = base_region_view["pendingConnections"]	# the game made these when it loaded the city
			for change in previous_region_view["pendingConnections"]:
				connection_type, x, z, added = struct.unpack("<IiiB", change)
				if added and base_region_view is None:
					# An assumption, since without the savegame the push started from, the server can't tell what the game loaded
					#  -> A connection waiting on the server that the city doesn't have is taken as one the game built when it loaded the city, and the mayor removed since
					#  -> It may instead be one a neighbour made while the city was open, which the city then doesn't get
					#  -> Taking it as removed means a connection the mayor removed never comes back
					continue
				if change not in pending and change not in base_pending and ((connection_type, x, z) in region_view["neighborConnections"]) != (added != 0):
					# It replaces a change still waiting in the push for the same connection, like for the neighbours below
					#  -> The server's change is the newer one: the push only has what the city had when it was loaded or last synced in game
					pending = [other for other in pending if struct.unpack("<IiiB", other)[:3] != (connection_type, x, z)]
					pending.append(change)
			if deals != region_view["neighborDeals"] or pending != region_view["pendingConnections"]:
				region_view["neighborDeals"] = deals
				region_view["pendingConnections"] = pending
				kept_filename = os.path.join(temp_directory, "kept.sc4")
				savegame.write_SC4ReadRegionalCity(kept_filename)

				# Opened and checked now, before any neighbour is changed
				#  -> If this failed after a neighbour was replaced, the caller wouldn't learn which neighbours were
				kept_savegame = SC4Savegame(kept_filename, error_callback=show_error)
				if kept_savegame.get_SC4ReadRegionalCity()["neighborDeals"] is None:
					kept_savegame.close()
					raise ServerException("The savegame can't be read with what was kept.")
				report(f"- kept what the server changed in {coords} since it was loaded", self)

		# The kept savegame is closed if anything fails before the neighbours are changed, so its file isn't left open
		try:

			# The connections made in this city since it was last pushed
			#  -> Connections already there, or about to be, aren't synced again, so a neighbour that removed its end doesn't get it back
			#  -> And the connections removed since the savegame the push started from, if it's the server's or one of its backups
			#  -> Another savegame may not have the newer connections, so nothing is removed then
			#  -> A connection the city was about to get counts as one it had, because the game made it when it loaded the city, or the SC4MP DLL did while it was open
			connections = set(region_view["neighborConnections"])
			previous_connections = set()
			if previous_region_view is not None:
				previous_connections = get_waiting_connections(previous_region_view)
			added_connections = [connection for connection in region_view["neighborConnections"] if connection not in previous_connections and connection[0] in self.NETWORK_CONNECTION_TYPES]
			removed_connections = []
			base_connections = None
			if started_from_server and previous_region_view is not None:
				base_connections = previous_connections
			elif base_region_view is not None:
				base_connections = get_waiting_connections(base_region_view)
			if base_connections is not None:
				removed_connections = [connection for connection in sorted(base_connections) if connection not in connections and connection[0] in self.NETWORK_CONNECTION_TYPES]

			# Not the connections this city is about to lose (a neighbour removed its end)
			for change in region_view["pendingConnections"]:
				connection_type, x, z, added = struct.unpack("<IiiB", change)
				if not added and (connection_type, x, z) in added_connections:
					added_connections.remove((connection_type, x, z))

		except Exception:
			if kept_savegame is not None:
				kept_savegame.close()
			raise

		synced_neighbors = []
		for neighbor_coords in sorted(set(city_tiles.values())):

			if neighbor_coords == coords:
				continue
			x, y = [int(value) for value in neighbor_coords.split("_")]
			neighbor_entry = data[neighbor_coords]
			neighbor_size = neighbor_entry["size"]

			# Only cities along an edge can have deals and connections
			beside = (x + neighbor_size == tile[0] or tile[0] + size == x) and y < tile[1] + size and tile[1] < y + neighbor_size
			above_or_below = (y + neighbor_size == tile[1] or tile[1] + size == y) and x < tile[0] + size and tile[0] < x + neighbor_size
			if not beside and not above_or_below:
				continue

			try:

				neighbor_filename = os.path.join(sc4mp_server_path, "Regions", region, neighbor_entry["filename"])
				if not os.path.exists(neighbor_filename):
					continue

				temp_filename = os.path.join(temp_directory, f"{neighbor_coords}.sc4")
				with SC4Savegame(neighbor_filename, error_callback=show_error) as neighbor:

					neighbor_region_view = neighbor.get_SC4ReadRegionalCity()
					if neighbor_region_view["neighborDeals"] is None or (neighbor_region_view["tileXLocation"], neighbor_region_view["tileYLocation"]) != (x, y) or neighbor_region_view["citySizeX"] != neighbor_size:
						print(f"[WARNING] Unable to read the region view of {neighbor_coords}, so it isn't synced with {coords}.")
						continue

					# Nothing to do for a city that isn't established (in mayor mode): SC4 builds all its neighbours' connections when it is
					if not neighbor_region_view["modeFlag"]:
						continue

					# Its deals with this city are made the same as this city's deals with it, unless the server's are kept (see above)
					#  -> Like SC4, the deals with other cities go in the first list and the ones with this city in the second
					deals_changed = False
					own_deals = get_deals(region_view["neighborDeals"], neighbor_coords)
					refused = len(own_deals) > self.MAX_SYNCED_DEALS or len(own_deals) != len(set(struct.unpack_from("<I", deal, 2)[0] for deal in own_deals)) or not all(is_valid_deal(deal) for deal in own_deals)
					if refused:
						print(f"[WARNING] The deals of {coords} with {neighbor_coords} aren't ones a real city has (too many, two of a type, an amount or price out of range, or not the size of a real deal), so they aren't synced.")
					if neighbor_coords not in kept_from and not refused:
						neighbor_deals = neighbor_region_view["neighborDeals"][0] + neighbor_region_view["neighborDeals"][1]
						other_deals = [deal for deal in neighbor_deals if coords not in [city_tiles.get(deal_tile) for deal_tile in SC4Savegame.get_neighbor_deal_tiles(deal)]]
						if get_deal_meanings(own_deals) != get_deal_meanings([deal for deal in neighbor_deals if deal not in other_deals]):
							neighbor_region_view["neighborDeals"] = [other_deals, own_deals]
							deals_changed = True

					# What's waiting for each of its connections: `True` if it has it or is about to get it, `False` if it's about to lose it
					waiting = {connection: True for connection in neighbor_region_view["neighborConnections"]}
					for change in neighbor_region_view["pendingConnections"]:
						connection_type, cell_x, cell_z, added = struct.unpack("<IiiB", change)
						waiting[(connection_type, cell_x, cell_z)] = added != 0

					# It gets its end of the connections made to it in this city, and loses its end of the ones removed there
					changes = []
					for connections_list, added in [(added_connections, 1), (removed_connections, 0)]:
						for connection in connections_list:
							neighbor_cell = get_neighbor_cell(connection, x, y, neighbor_size)
							if neighbor_cell is None:
								continue
							neighbor_connection = (connection[0], neighbor_cell[0], neighbor_cell[1])
							if waiting.get(neighbor_connection, False) != (added != 0):
								changes.append(struct.pack("<IiiB", connection[0], neighbor_cell[0], neighbor_cell[1], added))
								waiting[neighbor_connection] = added != 0

					if len(changes) > self.MAX_SYNCED_CONNECTIONS:
						print(f"[WARNING] {coords} made or removed {len(changes)} connections to {neighbor_coords} since it was last pushed, so only the first {self.MAX_SYNCED_CONNECTIONS} are synced.")
						changes = changes[:self.MAX_SYNCED_CONNECTIONS]

					if not deals_changed and not changes:
						continue

					# A change replaces the one still waiting for the same connection (eg. a connection removed before the neighbour got it)
					#  -> So the list doesn't grow with every push
					changed = set(struct.unpack("<IiiB", change)[:3] for change in changes)
					pending = [change for change in neighbor_region_view["pendingConnections"] if struct.unpack("<IiiB", change)[:3] not in changed]
					neighbor_region_view["pendingConnections"] = pending + changes
					neighbor.write_SC4ReadRegionalCity(temp_filename)

				# Never replace a savegame with one that can't be read
				with SC4Savegame(temp_filename, error_callback=show_error) as neighbor:
					if neighbor.get_SC4ReadRegionalCity()["neighborDeals"] is None:
						raise ServerException("The synced savegame can't be read.")

				# Make sure the new savegame is on disk before it replaces the old one
				#  -> So a crash can't leave an empty or partly written savegame
				with open(temp_filename, "r+b") as file:	# for writing, since Windows can't flush a file opened only for reading
					file.flush()
					os.fsync(file.fileno())

				# Its new hashcode is worked out before it's replaced, so nothing after the replace can fail
				#  -> Otherwise the region database wouldn't be told that this neighbour was replaced
				hashcode = md5(temp_filename)

				# Keep a backup, like for pushed savegames, then replace it
				backup_directory = os.path.join(sc4mp_server_path, "Regions", region, "_Backups", neighbor_coords)
				os.makedirs(backup_directory, exist_ok=True)
				self.prune_savegame_backups(backup_directory)
				shutil.copy(neighbor_filename, self.get_backup_filename(backup_directory))
				self.replace_file(temp_filename, neighbor_filename)

			except Exception as e:

				print(f"[WARNING] Unable to sync {neighbor_coords} with {coords}: {e!r}")
				continue

			# The neighbour's mayor may have the city open, so their next push won't have these deals
			neighbor_entry["hashcode"] = hashcode
			if deals_changed:
				neighbor_synced = neighbor_entry.setdefault("synced_deals", [])
				if coords not in neighbor_synced:
					neighbor_synced.append(coords)
			synced_neighbors.append(neighbor_coords)
			report(f"- synced {neighbor_coords} with {coords}", self)

		return kept_savegame, synced_neighbors, kept_from
			

class FileTablesManager(th.Thread):


	def __init__(self):

		super().__init__()

		self.filetables = {}
		self.checksums = {}	# the md5 of each file by its path, size and modified time, from the last file table of each folder (eg. Regions)


	def run(self):

		try:

			while (not sc4mp_server_running and not sc4mp_server_stopped):

				time.sleep(SC4MP_DELAY)

			set_thread_name("FtThread")

			while (sc4mp_server_running):

				try:

					sleep_while_running(sc4mp_config["PERFORMANCE"]["filetable_update_interval"])
					if sc4mp_server_running:
						self.update()

				except Exception as e:

					show_error(e)

		except Exception as e:
	
			fatal_error(e)	
	

	def update(self):

		# Loop through all file tables (iterate over a copy since regions exports add and remove them)
		for rootpath, filetable in list(self.filetables.items()):
			
			# Loop through file table and check for missing files and files which have changed size (iterate over a copy since entries are removed)
			for entry in list(filetable):
				checksum, size, relpath = entry
				fullpath = os.path.join(rootpath, relpath)
				if not os.path.exists(fullpath):
					filetable.remove(entry)
					print(f"Removed deleted file \"{fullpath}\" from file table.")
				elif os.path.getsize(fullpath) != size:
					filetable.remove(entry)
					print(f"Removed old file \"{fullpath}\" from file table.")

			# Get all files in rootpath
			fullpaths = []
			for path, directories, files in os.walk(rootpath):
				for file in files:
					fullpaths.append(os.path.join(path, file))

			# Add new files to the file table
			relpaths = [entry[2] for entry in filetable]
			for fullpath in fullpaths:
				relpath = Path(os.path.relpath(fullpath, rootpath)).as_posix()
				if not relpath in relpaths:
					filetable.append((md5(fullpath), os.path.getsize(fullpath), relpath))
					print(f"Added new file \"{fullpath}\" to file table.")
				

	def generate(self, rootpath):

		print(f"Generating file table for \"{rootpath}\"...")

		fullpaths = []
		for path, directories, files in os.walk(rootpath):
			for file in files:
				fullpaths.append(os.path.join(path, file))

		# Only hash files that changed since the last file table of this folder, since exports keep the files' modified times
		kind = os.path.basename(rootpath).split("-")[0]
		old_checksums = self.checksums.get(kind, {})
		checksums = {}
		filetable = []
		for fullpath in fullpaths:
			relpath = Path(os.path.relpath(fullpath, rootpath)).as_posix()
			stat = os.stat(fullpath)
			key = (relpath, stat.st_size, stat.st_mtime_ns)
			checksum = old_checksums.get(key)
			if checksum is None:
				checksum = md5(fullpath)
			checksums[key] = checksum
			filetable.append((checksum, stat.st_size, relpath))
		self.checksums[kind] = checksums
		self.filetables[rootpath] = filetable

		print("- done.")


	def erase(self, rootpath):

		print(f"Erasing file table for \"{rootpath}\"...")

		self.filetables.pop(rootpath)

		print("- done.")


class RegionsExports():
	"""Keeps each regions export in its own folder (`_Temp/outbound/Regions-<n>`). Requests pin the export they read from, so a
	new export never changes files that are still being sent. Old exports are deleted once no request is using them."""


	def __init__(self):

		self.lock = th.Lock()
		self.outbound = os.path.join(sc4mp_server_path, "_Temp", "outbound")
		self.count = 0
		self.current = None
		self.users = {}		# export path -> number of requests reading from it
		self.retry_time = 0

		# Old exports left over from the last run get deleted after the first export
		os.makedirs(self.outbound, exist_ok=True)
		for name in os.listdir(self.outbound):
			path = os.path.join(self.outbound, name)
			if name.startswith("Regions-") and os.path.isdir(path):
				self.users[path] = 0


	def new_path(self):
		"""Returns a new folder for an export. It's tracked right away, so it gets deleted if the export fails. Exports and
		`delete_old` both run on the regions manager thread, so an export can't be deleted while it's being made."""

		while True:
			self.count += 1
			path = os.path.join(self.outbound, f"Regions-{self.count}")
			if not os.path.exists(path):
				with self.lock:
					self.users[path] = 0
				return path


	def publish(self, path):

		with self.lock:
			self.current = path


	def pin(self):
		"""Returns the current export and keeps it from being deleted until `unpin` is called."""

		with self.lock:
			path = self.current
			self.users[path] += 1
			return path


	def unpin(self, path):

		with self.lock:
			self.users[path] -= 1


	def delete_old(self):
		"""Deletes exports that are not current and that no request is using. Requests only pin the current export, so nothing
		can start using these. If a deletion fails (eg. a file is still open on Windows), it's retried later."""

		if time.time() < self.retry_time:
			return

		with self.lock:
			old = [path for path, users in self.users.items() if path != self.current and users == 0]

		for path in old:
			if path in sc4mp_filetables_manager.filetables:
				sc4mp_filetables_manager.erase(path)
			try:
				shutil.rmtree(path)
			except FileNotFoundError:
				pass
			except Exception as e:
				report(f"Failed to delete old regions export \"{path}\", will retry later. ({e})", self, "WARNING")
				self.retry_time = time.time() + 10
				continue
			with self.lock:
				self.users.pop(path)


class RequestHandler(BaseRequestHandler):
	

	def __init__(self, c):
		
		super().__init__(c, private=sc4mp_config["SECURITY"]["private"])

		self.user_id = None
		self.guest = False

		# Set by `res_save()`, so its temporary files can be purged if the save is rejected
		self.save_id = None

		# Whether it's still waiting for the request, so the connection can be closed when the server stops
		self.waiting = True


	def run(self):

		try:

			global sc4mp_server_running, sc4mp_request_threads

			set_thread_name("ReqThread")

			try:

				sc4mp_server.log_client(self.c)

				self.recv_request()
				self.waiting = False

				# Not pings, which every launcher sends every few seconds, so they'd flood the log
				if self.command != "Ping":
					print(f"{self.address} - {self.command}")

				# The headers are copied from the listening socket, so their time is from when the server started
				self.c.set_headers(time=datetime.now().strftime("%Y-%m-%d %H:%M:%S"))

				try:
					self.handle_request()
				finally:
					self.purge_temp_files()

			except ServerException as e:

				print(f"[WARNING] {e}")

			except Exception as e:

				show_error(e)

			finally:

				self.c.close()	# also when the request failed, so the launcher isn't left waiting for its timeout

		except Exception as e:

			fatal_error(e)

		finally:

			with sc4mp_request_threads_lock:
				sc4mp_request_threads -= 1


	def authenticate(self):

		version = self.get_header('version', str)
		if unformat_version(version)[:2] < unformat_version(SC4MP_VERSION)[:2]:
			self.error("Incorrect version.")

		if sc4mp_config["SECURITY"]["password_enabled"]:
			password = self.headers.get('password')
			if password != sc4mp_config["SECURITY"]["password"]:
				if self.command in [COMMAND_SUBSCRIBE, COMMAND_CHAT] and guest_chat_enabled():
					self.user_id = self.authenticate_guest(self.c, self.headers.get('user_id'))
					return
				self.error("Incorrect password.")

		# Every request that needs logging in needs a user ID
		#  -> a missing ID would otherwise become the user "None", shared by everyone who sends none
		#  -> it would also let anyone download a private server's plugins and regions without one
		user_id = self.headers.get('user_id')
		if not isinstance(user_id, str) or not user_id:
			self.error("Invalid user ID.")

		self.user_id = \
			self.authenticate_user(self.c, self.get_header('user_id', str))


	def authenticate_guest(self, c, user_id):
		"""Lets a player who doesn't have the password subscribe to events and chat, without adding them to the users database."""

		# Older launchers send no user ID for guests
		if not isinstance(user_id, str) or not user_id:
			self.error("Invalid user ID.")

		user_id = hashlib.sha256(user_id.encode()).hexdigest()[:32]

		client_entry = sc4mp_clients_database_manager.get(c.getpeername()[0]) or {}
		user_entry = sc4mp_users_database_manager.get(user_id) or {}
		if user_entry.get("ban") or client_entry.get("ban"):
			self.error("You are banned from this server.")

		# Banned mayors can't chat as guests from the same IP
		for ip_user_id in client_entry.get("users", []):
			if (sc4mp_users_database_manager.get(ip_user_id) or {}).get("ban"):
				self.error("You are banned from this server.")

		self.guest = True

		return user_id


	def authenticate_user(self, c, user_id):

		# Use a hashcode of the user id for extra security
		user_id = hashlib.sha256(user_id.encode()).hexdigest()[:32]

		# Get the ip
		user_ip = c.getpeername()[0]
		
		# Get clients database
		clients_data = sc4mp_clients_database_manager
		
		# Get data entry that matches ip
		client_entry = clients_data[user_ip]

		# Check if the client has exceeded the user limit
		if user_id not in client_entry["users"]:
			if (sc4mp_config["SECURITY"]["max_ip_users"] is None or len(client_entry["users"]) < sc4mp_config["SECURITY"]["max_ip_users"]):
				client_entry["users"].append(user_id)
			else:
				self.error("User limit exceeded.")

		# Get users database
		users_data = sc4mp_users_database_manager
		
		# Get data entry that matches user id or get & set to {}
		user_entry = users_data.setdefault(user_id, {})

		# Set default values if missing
		user_entry.setdefault("clients", [])
		user_entry.setdefault("mayors", [])
		user_entry.setdefault("ban", False)
		user_entry.setdefault("first_contact", datetime.now().strftime("%Y-%m-%d %H:%M:%S"))

		# Close connection and throw error if the user is banned
		if (user_entry["ban"] or client_entry["ban"]): #TODO check for client bans in server loop
			self.error("You are banned from this server.")
		
		# Log the time
		user_entry["last_contact"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

		# Log the IP
		clients_entry = user_entry["clients"]
		if user_ip not in clients_entry:
			clients_entry.append(user_ip)
		
		# Return the user id
		return user_id


	@staticmethod
	def is_admin(user_id):
		"""
		Whether a user is an admin: the host makes them one with `"admin": true` on their entry in `users.json`.

		Only `true` counts, so a value written by mistake (eg. "false" in quotes) doesn't make anyone an admin.
		"""

		return (sc4mp_users_database_manager.get(user_id) or {}).get("admin") is True


	def error(self, message='An error occurred.'):

		self.respond(error=message)

		raise ServerException(
			f"Error for {self.c.getpeername()[0]}: {message!r}"
		)


	def res_user_id(self):

		in_hash = self.get_header('hash', str)

		# Get database
		data = sc4mp_users_database_manager

		# Get the user_id that matches the hash
		found = False
		user_id = None
		for user_id in data:
			try:
				token = data[user_id]["token"]
				if hashlib.sha256((user_id + token).encode()).hexdigest() == in_hash:
					found = True
					break
			except Exception:
				pass

		# Send it if found, otherwise return failure
		if found:
			self.respond(status='success', user_id=user_id)
		else:
			self.respond(status='failure')


	def res_token(self):
		
		user_id = self.user_id

		token = ''.join(random.SystemRandom().choice(string.ascii_letters + string.digits) for i in range(32))

		# Get database
		data = sc4mp_users_database_manager

		# Get database entry for user
		key = user_id
		entry = data.get(key, {})
		if entry is None:
			entry = {}
		data[key] = entry

		# Set token in database entry
		entry["token"] = token

		# So hosts can find a player's user ID in the log, eg. their own, to make themselves an admin (see Readme.html)
		admin = self.is_admin(user_id)
		if admin:
			print(f"{self.address} - logged in as {user_id} (admin)")
		else:
			print(f"{self.address} - logged in as {user_id}")

		# Send token, and whether the user is an admin, so newer launchers can offer the admin tools (older ones only read the token)
		self.respond(token=token, admin=admin)


	def res_admin(self):
		"""
		Does an admin action for a user the host made an admin (see `is_admin`), and answers whether it was done.

		The actions (`action`) are:
		- "unclaim", "reset", "lock" and "unlock" the city at a tile (`region`, and `coords`: its top left tile, as in `region.json`).
		- "ban" a player (`target`: their user ID as the server knows it) at a `level`: "ban", "ip", "unclaim" or "reset", and "unban" them.
		See `RegionsManager.change_city`, `RegionsManager.ban` and `RegionsManager.unban`.

		The headers are checked here, and the action is done on the regions manager thread, which this waits for.
		It's the only thread that writes the regions while the server runs, so an action is done between two saves, never during one.
		"""

		action = self.headers.get('action')

		# Refusals are logged in one line saying who asked, since it may be someone trying what they aren't allowed to
		def refuse(message):
			self.respond(error=message)
			raise ServerException(f"Refused admin action {action!r} from {self.user_id} ({self.address}): {message}")

		# Only for admins
		#  -> Guests never get here, since they don't have the password (see `authenticate`), so they can't use an admin's user ID either
		if not self.is_admin(self.user_id):
			refuse("You're not an admin on this server.")

		if action in ("unclaim", "reset", "lock", "unlock"):

			# One of the server's regions, checked against the folders in `Regions`, so the name can't lead anywhere else
			region = self.headers.get('region')
			regions_path = os.path.join(sc4mp_server_path, "Regions")
			if not isinstance(region, str) or region not in os.listdir(regions_path) or not os.path.isdir(os.path.join(regions_path, region)):
				refuse("Invalid region.")

			# The tile is checked against the region's database by the regions manager, since that's where it's changed
			coords = self.headers.get('coords')
			if not isinstance(coords, list) or len(coords) != 2 or not all(isinstance(value, int) and not isinstance(value, bool) for value in coords):
				refuse("Invalid city location.")

			function = sc4mp_regions_manager.change_city
			arguments = (self.user_id, action, region, f"{coords[0]}_{coords[1]}")

		elif action in ("ban", "unban"):

			# A player who has logged in to this server, by the user ID it knows them by (as in `region.json` and events)
			target = self.headers.get('target')
			if not isinstance(target, str) or not isinstance(sc4mp_users_database_manager.get(target), dict):
				refuse("Unknown player.")

			if action == "ban":

				if target == self.user_id:
					refuse("You can't ban yourself.")

				# Only the host takes away an admin, by editing `users.json`, so one admin can't lock out the others
				if self.is_admin(target):
					refuse("You can't ban another admin.")

				level = self.headers.get('level')
				if level not in ("ban", "ip", "unclaim", "reset"):
					refuse("Invalid ban level.")

				# An IP ban would also keep the admin out if they've used one of the same IP addresses (eg. they live together)
				if level == "ip":
					addresses = sc4mp_users_database_manager[target].get("clients", [])
					admin_addresses = sc4mp_users_database_manager[self.user_id].get("clients", [])
					if any(address in admin_addresses for address in addresses):
						refuse("That player has used your IP address, so an IP ban would ban you too.")

				function = sc4mp_regions_manager.ban
				arguments = (self.user_id, target, level)

			else:

				function = sc4mp_regions_manager.unban
				arguments = (self.user_id, target)

		else:

			refuse("Invalid admin action.")	# eg. one a newer launcher knows

		# Done on the regions manager thread, like saves (see `RegionsManager.run`)
		task_id = os.urandom(8).hex()
		sc4mp_regions_manager.admin_tasks.append((task_id, function, arguments))
		while task_id not in sc4mp_regions_manager.outputs:
			if not sc4mp_regions_manager.is_alive():	# it stops with the server, so an action still waiting won't be done
				refuse("The server is shutting down. Try again once it's back up.")
			time.sleep(SC4MP_DELAY)

		output = sc4mp_regions_manager.outputs.pop(task_id)
		if output != "ok":
			refuse(output)

		self.respond(status='success')


	def res_plugins_table(self):

		self.respond()
		self.c.send_json(
			get_file_table(os.path.join(sc4mp_server_path, "Plugins"))
		)


	def res_plugins_data(self):

		self.respond()
		send_filestream(self.c, os.path.join(sc4mp_server_path, "Plugins"))


	def res_regions_data(self):

		self.export_regions()

		# Send the files from one export, even if a newer one is made meanwhile
		path = sc4mp_regions_exports.pin()
		try:
			self.respond()
			send_filestream(self.c, path)
		finally:
			sc4mp_regions_exports.unpin(path)


	def res_regions_table(self):

		self.export_regions()	# so the table includes saves pushed since the last export

		path = sc4mp_regions_exports.pin()
		try:
			self.respond()
			self.c.send_json(get_file_table(path))
		finally:
			sc4mp_regions_exports.unpin(path)


	def export_regions(self):

		if sc4mp_regions_manager.regions_modified:
			sc4mp_regions_manager.export_regions = True
			while sc4mp_regions_manager.export_regions:
				time.sleep(SC4MP_DELAY)
			time.sleep(SC4MP_DELAY * 2)


	def res_save(self):
		
		c = self.c
		user_id = self.user_id

		self.respond()

		# Receive region name, file sizes
		region, file_sizes = c.recv_json()
		region = sanitize_directory_name(region)
		file_sizes = [int(file_size) for file_size in file_sizes]

		# The md5's of the savegames the game loaded, which the pushed ones started from (see `RegionsManager.sync_neighbors`). Older launchers don't send them
		base_hashcodes = self.headers.get('base_hashcodes')

		# Whether the player's launcher sends them, which newer launchers always do, even when they don't know what the game loaded
		#  -> Those launchers can be sent their open city when the server changes it (see `RegionsManager.run`), older ones can't
		#  -> Remembered with the user, since the launcher's version header is the same for both
		sc4mp_users_database_manager[user_id]["sends_base_hashcodes"] = isinstance(base_hashcodes, list)

		if not isinstance(base_hashcodes, list) or len(base_hashcodes) != len(file_sizes):
			base_hashcodes = [None] * len(file_sizes)

		# Enforce max file count and file sizes
		error = None
		if not file_sizes:
			error = "No files."
		elif len(file_sizes) > 17:
			error = "Too many files."
		elif max(file_sizes) > 500_000_000:
			error = "File too large."
		elif not region or not os.path.isdir(os.path.join(sc4mp_server_path, "Regions", region)):
			error = "Invalid region."

		if error is not None:
			discard_bytes(c, sum(file_sizes))
			self.respond(result=error)
			return

		# Don't install updates right after a city is saved (see `UpdatesManager`)
		global sc4mp_last_save
		sc4mp_last_save = datetime.now()

		# Set save id
		save_id = sanitize_directory_name(datetime.now().strftime("%Y%m%d%H%M%S") + "_" + user_id + "_" + os.urandom(4).hex())	# unique, even for pushes by the same user in the same second
		self.save_id = save_id

		# Receive files
		count = 0
		for file_size in file_sizes:

			# Receive file
			path = os.path.join(sc4mp_server_path, "_Temp", "inbound", save_id, region)
			if not os.path.exists(path):
				os.makedirs(path)
			filename = os.path.join(path, str(count) + ".sc4")
			receive_file(c, filename, file_size)

			count += 1

		# Get path to save directory
		path = os.path.join(sc4mp_server_path, "_Temp", "inbound", save_id)

		# Get regions in save directory
		regions = os.listdir(path)

		# Only allow save pushes of one region
		if len(regions) > 1:
			self.respond(result="Too many regions.")
			return

		# Loop through regions. Should only loop once since save pushes of multiple regions are filtered out.
		for region in regions:

			# Get region path
			region_path = os.path.join(path, region)

			# Create DBPF objects for each file, and extract the region subfile from each DBPF
			savegames = []
			try:
				for filename in os.listdir(region_path):
					filename = os.path.join(region_path, filename)
					savegames.append(SC4Savegame(filename, error_callback=show_error))
				for savegame in savegames:
					savegame.get_SC4ReadRegionalCity()
			except Exception as e:
				print(f"[WARNING] Invalid savegame: {e!r}")
				for savegame in savegames:
					savegame.close()
				self.respond(result="Invalid savegame.")
				return
			
			# Filter out tiles that do not border every other tile
			report("Savegame filter 1", self)
			new_savegames = []
			for savegame in savegames:
				add = True
				savegameX = savegame.SC4ReadRegionalCity["tileXLocation"]
				savegameY = savegame.SC4ReadRegionalCity["tileYLocation"]
				savegameSizeX = savegame.SC4ReadRegionalCity["citySizeX"]
				savegameSizeY = savegame.SC4ReadRegionalCity["citySizeY"]
				for neighbor in savegames:
					if neighbor == savegame:
						continue
					neighborX = neighbor.SC4ReadRegionalCity["tileXLocation"]
					neighborY = neighbor.SC4ReadRegionalCity["tileYLocation"]
					neighborSizeX = neighbor.SC4ReadRegionalCity["citySizeX"]
					neighborSizeY = neighbor.SC4ReadRegionalCity["citySizeY"]
					conditionX1 = (neighborX == savegameX - neighborSizeX)
					conditionX2 = (neighborX == savegameX + savegameSizeX)
					conditionY1 = (neighborY == savegameY - neighborSizeY)
					conditionY2 = (neighborY == savegameY + savegameSizeY)
					conditionX = xor(conditionX1, conditionX2) and ((neighborY + neighborSizeY > savegameY) or (neighborY < savegameY + savegameSizeY))
					conditionY = xor(conditionY1, conditionY2) and ((neighborX + neighborSizeX > savegameX) or (neighborX < savegameX + savegameSizeX))
					condition = xor(conditionX, conditionY)
					if not condition:
						add = False
				if add:
					new_savegames.append(savegame)
					report("YES (" + str(savegameX) + ", " + str(savegameY) + ")", self)
				else:
					report("NO (" + str(savegameX) + ", " + str(savegameY) + ")", self)
			savegames = new_savegames

			# Filter out tiles which have identical date subfiles as their previous versions
			if len(savegames) > 1:
				report("Savegame filter 2", self)
				new_savegames = []
				for savegame in savegames:
					savegameX = savegame.SC4ReadRegionalCity["tileXLocation"]
					savegameY = savegame.SC4ReadRegionalCity["tileYLocation"]
					coords = str(savegameX) + "_" + str(savegameY)
					data = load_json(os.path.join(sc4mp_server_path, "Regions", region, "_Database", "region.json"))
					if coords in data:
						entry = data[coords] or {}
						date_subfile_hashes = entry.get("date_subfile_hashes", [])
						new_date_subfile_hash = file_md5(savegame.decompress_subfile("2990c1e5"))
						if new_date_subfile_hash not in date_subfile_hashes:
							new_savegames.append(savegame)
							report("YES (" + str(savegameX) + ", " + str(savegameY) + ")", self)
						else:
							report("NO (" + str(savegameX) + ", " + str(savegameY) + ")", self)
					else:
						new_savegames.append(savegame)
						report("YES (" + str(savegameX) + ", " + str(savegameY) + ")", self)
					savegame = None
				savegames = new_savegames
			else:
				report("Skipping savegame filter 2", self)

			# If one savegame remains, pass it to the regions manager, otherwise report to the client that the save push is invalid
			if len(savegames) == 1:

				# Get the savegame, and the md5 of the one it started from (the files are named by their order)
				savegame = savegames[0]
				base_hashcode = base_hashcodes[int(os.path.splitext(os.path.basename(savegame.filename))[0])]
				if not isinstance(base_hashcode, str):
					base_hashcode = None

				# Send the task to the regions manager
				sc4mp_regions_manager.tasks.append((save_id, user_id, region, savegame, base_hashcode))

				# Wait for the output
				while save_id not in sc4mp_regions_manager.outputs:
					if not sc4mp_regions_manager.is_alive():	# it stops with the server, so a save still waiting won't be processed
						self.respond(result="The server is shutting down. Try again once it's back up.")
						return
					time.sleep(SC4MP_DELAY)

				# Send the output to the client
				self.respond(result=sc4mp_regions_manager.outputs[save_id])

				# Announce new cities in chat
				claim = sc4mp_regions_manager.claims.pop(save_id, None)
				if claim is not None:
					try:
						self.announce_city(claim)
					except Exception as e:
						show_error(f"An error occurred while announcing a new city in chat.\n\n{e}")

			else:

				# Report to the client that the save push is invalid
				self.respond(result="Unpause the game, then retry.")

			# Delete savegame arrays to avoid file deletion errors
			savegames = None
			new_savegames = None


	def purge_temp_files(self):
		"""Deletes the temporary files of a save push that was never passed to the regions manager."""

		# Saves passed to the regions manager are cleaned up by the regions manager
		if self.save_id is not None and self.save_id not in sc4mp_regions_manager.outputs:
			shutil.rmtree(os.path.join(sc4mp_server_path, "_Temp", "inbound", self.save_id), ignore_errors=True)

		# The connection can be reused for more requests
		self.save_id = None


	def res_add_server(self):
		
		if sc4mp_config["NETWORK"]["discoverable"]:

			host = self.get_header('host', str) or self.c.getpeername()[0]
			port = self.get_header('port', int)

			server = (host, port)

			if len(sc4mp_server_list.server_queue) < sc4mp_server_list.SERVER_LIMIT:
				sc4mp_server_list.server_queue.enqueue(server, left=True) # skip to the front of the queue

			self.respond(status='success')

		else:

			self.error("Server is not discoverable.")


	def res_server_list(self):

		if sc4mp_config["NETWORK"]["discoverable"]:
			self.respond()
		else:
			self.error("Server is not discoverable.")

		server_dict = sc4mp_server_list.servers.copy()
		
		servers = set()
		for server_info in server_dict.values():
			servers.add((server_info["host"], server_info["port"]))

		self.c.send_json(list(servers))


	def res_check_password(self):

		password = self.get_header('password', str)

		if password == sc4mp_config["SECURITY"]["password"]:
			status = 'success'
		else:
			status = 'failure'

		self.respond(status=status)


	def res_loading_background(self):

		background_image_filename = \
			os.path.join(sc4mp_server_path, "background.png")

		if os.path.exists(background_image_filename):
			data = open(background_image_filename, "rb").read()
			self.respond(size=len(data))
			self.c.sendall(data)
		else:
			self.error("Server has no loading background.")


	def res_subscribe(self):

		if not self.user_id:
			self.error("Invalid user ID.")

		with sc4mp_chat_lock:
			chat_history = list(sc4mp_chat_history)

		# After the recent messages, welcome the player (only them) with the message of the day
		welcome = {'event': 'welcome', 'server_name': sc4mp_config["INFO"]["server_name"]}
		if sc4mp_config["CHAT"]["chat_motd"]:
			welcome['motd'] = str(sc4mp_config["CHAT"]["chat_motd"])

		subscription_id = sc4mp_event_channel.subscribe(
			self.user_id, events=chat_history + [welcome],
			context={'name': self.get_chat_name(self.user_id)}	# so other players' chats can say who joined and left
		)

		try:

			self.respond(status='success')

			while sc4mp_server_running:
				try:
					for events in self.split_events(sc4mp_event_channel.listen(subscription_id)):
						self.respond(events=events)
				except NetworkException:
					break

		except Exception:

			self.error(
				message='An unexpected error occurred in the event channel.'
			)

		finally:

			sc4mp_event_channel.unsubscribe(subscription_id)


	@staticmethod
	def split_events(events, max_size=50000):
		"""Splits events into lists small enough for a message header (eg. the chat history sent when subscribing). Always yields at least one list, so clients get an empty list when there are no events."""

		chunk = []
		size = 0
		for event in events:
			event_size = len(json.dumps(event)) + 2
			if event_size > max_size:
				print(f"[WARNING] Skipping an event too large to send ({event_size} bytes).")	# eg. from before names were shortened, which would end every subscription
				continue
			if chunk and size + event_size > max_size:
				yield chunk
				chunk = []
				size = 0
			chunk.append(event)
			size += event_size
		yield chunk


	def res_chat(self):

		if not sc4mp_config["CHAT"]["chat_enabled"]:
			self.error("Chat is disabled on this server.")

		message = self.headers.get('message')
		if not isinstance(message, str) or len(message) > 10 * SC4MP_CHAT_MAX_LENGTH:
			self.error("Invalid message.")

		# Remove control characters and extra whitespace
		message = " ".join(
			"".join(
				character if character.isprintable() else " "
				for character in message
			).split()
		)

		if not message:
			self.error("Empty message.")
		if len(message) > SC4MP_CHAT_MAX_LENGTH:
			self.error(f"Messages can't be longer than {SC4MP_CHAT_MAX_LENGTH} characters.")

		now = time.time()
		count, seconds = SC4MP_CHAT_RATE
		rate_key = self.user_id
		if self.guest:
			rate_key = self.address	# so guests can't get past the rate limit with a new user ID
		with sc4mp_chat_lock:	# so simultaneous requests can't get past the rate limit
			times = [t for t in sc4mp_chat_times.get(rate_key, []) if now - t < seconds]
			too_fast = len(times) >= count
			if not too_fast:
				sc4mp_chat_times[rate_key] = times + [now]
		if too_fast:
			self.error("You're sending messages too quickly. Wait a few seconds.")

		message = self.filter_chat(message)

		# The name comes from the user's claims, so players can't pretend to be someone else
		name = self.get_chat_name(self.user_id)

		report(f"{name} ({self.user_id[:8]}): {message}")

		event = {
			'user_id': self.user_id,
			'name': name,
			'message': message,
			'time': now	# seconds since the epoch, so clients can show it in their own time zone
		}

		# The city the player saved most recently, shown next to their name
		if not self.guest:
			region, entry = self.get_latest_claim(self.user_id, "city_name")
			city = self.filter_chat(self.clean_chat_text((entry or {}).get("city_name"), SC4MP_CHAT_MAX_LENGTH))
			if city:
				event.update(city=city, region=region)
		self.push_chat_event('chat', event)

		self.respond(status='success')


	@staticmethod
	def push_chat_event(event_type, event):
		"""Adds an event to the chat history (and `chat.jsonl`) and pushes it to every player."""

		global sc4mp_chat_appended

		with sc4mp_chat_lock:
			sc4mp_chat_history.append({'event': event_type, **event, 'history': True})	# not new for players who join later
			try:
				chat_filename = os.path.join(sc4mp_server_path, "_Database", "chat.jsonl")
				sc4mp_chat_appended += 1
				if sc4mp_chat_appended < sc4mp_chat_history.maxlen:
					with open(chat_filename, "a", encoding="utf-8") as file:
						file.write(json.dumps(sc4mp_chat_history[-1]) + "\n")
				else:
					# Keep only the recent messages every so often, so the file doesn't keep growing while the server runs
					with open(chat_filename, "w", encoding="utf-8") as file:
						for history_event in sc4mp_chat_history:
							file.write(json.dumps(history_event) + "\n")
					sc4mp_chat_appended = 0
			except Exception as e:
				show_error(f"An error occurred while saving the chat history.\n\n{e}")
		sc4mp_event_channel.push(event_type, event)


	def announce_city(self, claim):
		"""Tells everyone in chat that a player founded (or took over) a city."""

		if not sc4mp_config["CHAT"]["chat_enabled"]:
			return

		name = self.get_chat_name(self.user_id)
		city = self.filter_chat(self.clean_chat_text(claim['city'], SC4MP_CHAT_MAX_LENGTH)) or "a city"

		action = "founded"
		if claim['reclaimed']:
			action = "took over"
		report(f"{name} ({self.user_id[:8]}) {action} {city} in {claim['region']}.")

		self.push_chat_event('city_founded', {
			'user_id': self.user_id,
			'name': name,
			'time': time.time(),
			**claim,
			'city': city,
		})


	@staticmethod
	def clean_chat_text(text, max_length):
		"""Removes control characters and extra whitespace from a name (eg. a city or mayor name from a savegame), and shortens it to `max_length` characters."""

		return " ".join(
			"".join(
				character if character.isprintable() else " "
				for character in str(text or "")
			).split()
		)[:max_length]


	@staticmethod
	def filter_chat(text):
		"""Replaces the words in `chat_filter.txt` with asterisks, if the chat filter is turned on. The file is created from the default list if missing, and reloaded when it changes."""

		global sc4mp_chat_filter

		if not sc4mp_config["CHAT"]["chat_filter"]:
			return text

		try:

			filename = os.path.join(sc4mp_server_path, "chat_filter.txt")
			if not os.path.exists(filename):
				shutil.copy(get_sc4mp_path("chat_filter.txt"), filename)

			mtime = os.path.getmtime(filename)
			if sc4mp_chat_filter is None or sc4mp_chat_filter[0] != mtime:
				words = []
				with open(filename, encoding="utf-8") as file:
					for line in file:
						word = line.strip()
						if not word or word.startswith("#"):
							continue
						if word.endswith("*"):
							words.append(re.escape(word[:-1].strip()) + r"\w*")
						else:
							words.append(re.escape(word))
				words.sort(key=len, reverse=True)
				pattern = re.compile(r"(?<!\w)(?:" + "|".join(words) + r")(?!\w)", re.IGNORECASE) if words else None
				sc4mp_chat_filter = (mtime, pattern)

			pattern = sc4mp_chat_filter[1]
			if pattern is None:
				return text
			return pattern.sub(lambda match: "*" * len(match.group(0)), text)

		except Exception as e:
			show_error(f"An error occurred while filtering a chat message.\n\n{e}")
			return text


	def get_chat_name(self, user_id):
		"""Returns the user's name in chat: the mayor name of the last city they founded, or else of their latest claim (or "Defacto", SC4's default mayor name). Players with the same name are told apart by their name colors, which come from their user IDs."""

		# Guests can't use a mayor's name, and keep theirs while they're connected
		if self.guest:
			return f"Guest {user_id[:4]}"

		mayor_name = self.get_mayor_name(user_id)

		with sc4mp_chat_lock:

			entry = sc4mp_users_database_manager.get(user_id) or {}

			# Keep the name if no claim was found, since a `region.json` may not be readable while it's being written
			if mayor_name is None and entry.get("chat_mayor_name"):
				return self.clean_chat_text(entry["chat_mayor_name"], SC4MP_CHAT_NAME_MAX_LENGTH) or "Defacto"

			mayor_name = self.filter_chat(self.clean_chat_text(mayor_name, SC4MP_CHAT_NAME_MAX_LENGTH)) or "Defacto"

			if entry.get("chat_mayor_name") != mayor_name or "chat_name" in entry:
				entry["chat_mayor_name"] = mayor_name
				entry.pop("chat_name", None)	# numbered names from before are no longer used
				sc4mp_users_database_manager[user_id] = entry

		return mayor_name


	def get_mayor_name(self, user_id):

		# The name given when founding a city, since cities taken over keep the previous mayor's name
		user_entry = sc4mp_users_database_manager.get(user_id) or {}
		mayor_name = user_entry.get("founded_mayor_name")
		if mayor_name:
			return mayor_name

		# Players who haven't founded a city since the server started keeping track: the latest of the mayor names they've saved with
		mayor_names = user_entry.get("mayors")
		if mayor_names:
			return mayor_names[-1]

		return None


	@staticmethod
	def get_latest_claim(user_id, key):
		"""Returns the region and database entry of the user's most recently saved city that has a value for `key` (eg. "mayor_name"), or `(None, None)`."""

		latest = (None, None)
		modified = ""

		regions_path = os.path.join(sc4mp_server_path, "Regions")
		for region in os.listdir(regions_path):
			try:
				data = load_json(os.path.join(regions_path, region, "_Database", "region.json"))
			except Exception:
				continue
			for entry in data.values():
				if entry is None or entry.get("owner") != user_id or not entry.get(key):
					continue
				if (entry.get("modified") or "") >= modified:
					latest = (region, entry)
					modified = entry.get("modified") or ""

		return latest


class ServerList(th.Thread):


	class ServerQueue:
		"""
		Queue for server scanning that implements membership check before enqueuing.
		Can optionally enqueue to the front (left) of the queue.
		The queue contains (host, port) tuples.
		"""

		def __init__(self, servers: Iterable[tuple[str,int]]) -> None:
			self._queue = deque(servers)

		def __len__(self):
			return len(self._queue)

		def enqueue(self, server: tuple[str,int], left=False) -> None:
			"""
			Adds a server to the queue, defaulting to the tail end (right).
			left=True adds the server to the front of the queue.
			Servers are only enqueued if they are not already in queue.
			"""
			if server in self._queue:
				return
			if left:
				self._queue.appendleft(server)
				return
			self._queue.append(server)

		def dequeue(self) -> tuple[str,int]:
			"""Gets the server at the front of the queue"""
			return self._queue.popleft()


	def __init__(self):

		super().__init__()

		self.SERVER_LIMIT = 1 + len(SC4MP_SERVERS) + 100 #TODO make configurable

		try:
			self.servers = load_json(os.path.join(sc4mp_server_path, "_Database", "servers.json"))
		except Exception:
			self.servers = {}

		self.servers["root"] = {"host": SC4MP_SERVERS[0][0], "port": SC4MP_SERVERS[0][1]}

		self.server_queue = self.ServerQueue(SC4MP_SERVERS.copy())


	def run(self):

		try:

			# Wait until the server starts
			while not sc4mp_server_running and not sc4mp_server_stopped:
				time.sleep(SC4MP_DELAY)

			set_thread_name("SLThread", enumerate=False)

			# Run while the server is running
			while sc4mp_server_running:
				
				# Wait to ping the next server
				sleep_while_running(random.randint(1,60))

				# Remove servers from the server list if the limit has been reached
				while len(self.servers) > self.SERVER_LIMIT:
					server_id = random.choice(list(self.servers.keys()))
					if (self.servers[server_id]["host"], self.servers[server_id]["port"]) not in SC4MP_SERVERS:
						self.servers.pop(server_id)

				if len(self.server_queue) > 0 or len(self.servers) > 0:

					# Get the next server
					server = None
					if len(self.server_queue) > 0:
						server = self.server_queue.dequeue()
					else:
						server_id = random.choice(list(self.servers.keys()))
						server_entry = self.servers.pop(server_id)
						server = (server_entry["host"], server_entry["port"])
					print("Synchronizing server list with " + server[0] + ":" + str(server[1]) + "...")

					# Ping the next server
					try:

						# Get the server's server id
						server_id = self.request_server_id(server)

						# Skip it if it matches the server id of this server
						if server_id == sc4mp_config["INFO"]["server_id"]:
							#print("- \"" + server_id + "\" is our server_id!")
							continue

						# Resolve server id confilcts
						if server_id in self.servers:
							#print("- \"" + server_id + "\" already found in our server list")
							old_server = (self.servers[server_id]["host"], self.servers[server_id]["port"])

							if server != old_server:
								
								print(f"[WARNING] The server at {server[0]}:{server[1]} is using a server ID, \"{server_id}\", which is already used by {old_server[0]}:{old_server[1]}. Resolving server ID conflict...")
								
								try:
									old_server_id = self.request_server_id(old_server)
								except Exception:
									old_server_id = None

								if old_server_id == server_id:
									print(f"[WARNING] - keeping the old server ({old_server[0]}:{old_server[1]}) and discarding the new one ({server[0]}:{server[1]}).")
								else:
									print(f"[WARNING] - keeping the new server ({server[0]}:{server[1]}) and discarding the old one ({old_server[0]}:{old_server[1]}).")
									self.servers[server_id] = {"host": server[0], "port": server[1]}

						else:
							#print("- adding \"" + server_id + "\" to our server list")
							self.servers[server_id] = {"host": server[0], "port": server[1]}

						# Request to be added to the server's server list
						#print("- requesting to be added to their server list...")
						self.add_server(server)

						# Get the server's server list
						#print("- receiving their server list...")
						self.server_list(server)

						#print("- done.")

					except Exception as e:
						
						#show_error(e)

						print(f"[WARNING] Failed to synchronize server list with {server[0]}:{server[1]}! " + str(e))
				
				# Update database
				#report('Updating "' + os.path.join(sc4mp_server_path, "_Database", "servers.json") + '"...')
				update_json(os.path.join(sc4mp_server_path, "_Database", "servers.json"), self.servers)
				#print("- done.")

		except Exception as e:
			
			show_error(e)


	def create_socket(self, server):

		try:
			s = ClientSocket(server)
			set_headers(s)
			return s
		except Exception as e:
			raise ServerException("Server not found.") from e

	
	def request_server_id(self, server):
		
		SERVER_ID = 'server_id'

		with self.create_socket(server) as s:
			server_id = s.info().get(SERVER_ID)

		if server_id:
			return server_id
		else:
			raise ServerException(f"Headers missing {SERVER_ID!r}")


	def ping(self, server):

		try:
			with self.create_socket(server) as s:
				start = time.time()
				s.ping()
				end = time.time()
				return round(1000 * (end - start))
		except (NetworkException, OSError):
			return None


	def add_server(self, server):

		with self.create_socket(server) as s:
			s.add_server(
				host=sc4mp_config['NETWORK']['domain'],
				port=SC4MP_PORT
			)



	def server_list(self, server):

		with self.create_socket(server) as s:
			server_list = s.server_list()
			for host, port in server_list:
				if isinstance(host, str) and isinstance(port, int) and len(self.server_queue) < self.SERVER_LIMIT:	# the list comes from another server
					self.server_queue.enqueue((host, port))


class SystemTrayIconManager(th.Thread):


	def __init__(self):
		
		super().__init__()

		if sc4mp_server_path == "_SC4MP":
			self.helper_batch_directory = os.getcwd()
		else:
			self.helper_batch_directory = sc4mp_server_path

		Menu = pystray.Menu
		Item = pystray.MenuItem
		Icon = pystray.Icon

		self.server_name = sc4mp_config['INFO']['server_name']

		address = "localhost"
		if sc4mp_config['NETWORK']['host'] != "127.0.0.1":
			public_address = get_public_ip_address(timeout=5)
			if public_address:
				address = public_address

		if address == "localhost":
			connect = Item("Connect", lambda: self.connect("localhost"))
		else:
			connect = Item("Connect...", Menu(
				Item("Via LAN", lambda: self.connect("localhost")),
				Item("Via internet", lambda: self.connect(address)),
			))

		name = "system_tray_icon"
		icon = Image.open(SC4MP_ICON)
		title = self.server_name
		menu = Menu(
			# Item("Details...", Menu(*details)),
			Item("Actions...", Menu(
				connect,
				# Item("Trigger FATAL ERROR", lambda: fatal_error(Exception())),
				# Item("Update", self.update),
				Item("Restart", self.restart),
				Item("Stop", self.stop),
			)),
			Item("Manage...", Menu(
				Item("Plugins", self.plugins),
				Item("Regions", self.regions),
			)),
			Item("Edit...", Menu(
				Item("Config", self.config),
				# Item("Router settings", self.router),
				# Item("Firewall settings", self.firewall),
			)),
			Item("View...", Menu(
				Item("Logs", self.logs),
				# Item("Invite", self.invite),
				Item("Readme", self.readme),
			)),
			# Item("Help...", Menu(
			# 	Item("Readme", self.readme),
			# )),
		)

		self.icon = Icon(name, icon, title, menu)


	def status(self, status="", notification=""):

		title = self.icon.title

		if notification and self.icon.HAS_NOTIFICATION:
			self.icon.title = self.server_name
			self.icon.notify(notification)
		if status:
			self.icon.title = f"{self.server_name} ({status})"
		else:
			self.icon.title = title


	def error(self, e, notification=""):

		show_error(e)

		if not notification:
			notification = "An error occurred. Please check the logs at \"Documents\\SimCity 4\\SC4MP Server\\sc4mpserver.log\" for more details."

		self.status(notification=notification)


	def run(self):

		try:

			set_thread_name("TrayThread")

			self.icon.run()

		except Exception as e:

			fatal_error(e)


	def restart(self, icon, item):

		try:

			subprocess.Popen([os.path.join(self.helper_batch_directory, "start.bat")])

		except Exception as e:

			self.error(e)
	

	def stop(self, icon, item):

		try:

			subprocess.Popen([os.path.join(self.helper_batch_directory, "stop.bat")])

		except Exception as e:

			fatal_error(e)

	
	def connect(self, address="localhost"):

		try:

			os.startfile(f"sc4mp://{address}:{sc4mp_config['NETWORK']['port']}")

		except Exception as e:

			self.error(e, notification="Unable to connect. Ensure the SC4MP Launcher is installed, then try again.")


	def logs(self, icon, item):

		try:

			logs_bat = os.path.join(self.helper_batch_directory, "logs.bat")

			if int(platform.version().split('.')[0]) >= 10 and os.path.exists(logs_bat):
				os.startfile(logs_bat)
			else:
				os.startfile(SC4MP_LOG_PATH)

		except Exception as e:

			self.error(e)


	def plugins(self, icon, item):

		try:

			self.status(notification="Add plugins by pasting the plugin files here.")

			os.startfile(os.path.join(sc4mp_server_path, "Plugins"))

		except Exception as e:

			self.error(e)


	def regions(self, icon, item):

		try:

			self.status(notification="Add regions by pasting the region folders here. When you're done, restart the server for the changes to take effect.")

			os.startfile(os.path.join(sc4mp_server_path, "Regions"))

		except Exception as e:

			self.error(e)


	def config(self, icon, item):

		try:

			self.status(notification="Edit the server configuration settings here, then restart the server for the changes to take effect.")

			os.startfile(os.path.join(sc4mp_server_path, "serverconfig.ini"))

		except Exception as e:

			self.error(e)


	def invite(self, icon, item):

		try:

			os.startfile(f"https://{SC4MP_INVITES_DOMAIN}/{sc4mp_config['INFO']['server_id']}")

		except Exception as e:

			self.error(e)


	def readme(self, icon, item):

		try:

			os.startfile("Readme.html")

		except Exception as e:

			self.error(e)


	def update(self, icon, item):

		try:

			subprocess.Popen(["update.bat"])

		except Exception as e:

			self.error(e)


	def router(self):

		try:

			# Run 'ipconfig' and capture the output
			output = subprocess.run("ipconfig", capture_output=True, text=True, check=True)

			# Search for 'Default Gateway' in the output
			match = re.search(r"Default Gateway[ .:]+([\d.]+)", output.stdout)
			
			if match:
				router_ip = match.group(1)
				os.startfile(f"http://{router_ip}")
			
		except Exception as e:
			
			self.error(e)
	

	def firewall(self):

		try:

			os.startfile("C:\Windows\system32\WF.msc")
	
		except Exception as e:

			self.error(e)


# Exceptions

class ServerException(Exception):
	


	def __init__(self, message, *args):
		
		super().__init__(args)
		self.message = message
	

	def __str__(self):
		
		return self.message


# Logger

class Logger():
	
	

	def __init__(self):
		
		self.terminal = sys.stdout
		if self.terminal is not None:
			self.terminal.reconfigure(errors="replace")	# characters the console can't show (eg. emoji on a cp1252 console) are printed as "?"
		self.log = SC4MP_LOG_PATH if sc4mp_server_path == "_SC4MP" else os.path.join(sc4mp_server_path, SC4MP_LOG_PATH)
		if os.path.exists(self.log):
			os.remove(self.log)
		self.lock = th.Lock()
		self.lines = {}
   

	def write(self, message):
		

		output = message

		if message != "\n":

			# Timestamp
			timestamp = datetime.now().strftime("[%H:%M:%S] ")

			# Label
			label = "[SC4MP/" + th.current_thread().getName() + "] "
			for item in inspect.stack()[1:]:
				try:
					label += "(" + item[0].f_locals["self"].__class__.__name__ + ") "
					break
				except Exception:
					pass
			

			# Type and color
			msg_type = "[INFO] "
			color = '\033[90m '
			TYPES_COLORS = [
				("[INFO] ", '\033[90m '), #'\033[94m '
				("[PROMPT]", '\033[01m '),
				("[WARNING] ", '\033[93m '),
				("[ERROR] ", '\033[91m '),
				("[FATAL] ", '\033[91m ')
			]
			for index in range(len(TYPES_COLORS)):
				current_type = TYPES_COLORS[index][0]
				current_color = TYPES_COLORS[index][1]
				if message[:len(current_type)] == current_type:
					message = message[len(current_type):]
					msg_type = current_type
					color = current_color
					break
			if (th.current_thread().getName() == "Main" and msg_type == "[INFO] "):
				color = '\033[00m '
			
			# Assemble
			output = color + timestamp + label + msg_type + message

		# Hold the text until its line ends, so lines from other threads don't run into it (`print()` writes the message and the "\n" separately)
		thread = th.current_thread()
		output = self.lines.pop(thread, "") + output
		if not output.endswith("\n"):
			self.lines[thread] = output
			return

		self.print(output)


	def flush(self):
		
		output = self.lines.pop(th.current_thread(), "")
		if len(output) > 0:
			self.print(output)

		self.terminal.flush()


	def print(self, output):

		with self.lock:
			try:
				self.terminal.write(output)
			except UnicodeEncodeError:
				# The console can't show some characters (eg. emoji in a chat message on a cp1252 console)
				encoding = getattr(self.terminal, "encoding", None) or "ascii"
				self.terminal.write(output.encode(encoding, errors="replace").decode(encoding))
			with open(self.log, "a", encoding='utf-8') as log:
				log.write(output)
				log.close()  


# Main

if __name__ == '__main__':
	main()
