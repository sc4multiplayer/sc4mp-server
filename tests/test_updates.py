"""Updates: the command lines `updater.bat` relaunches servers with, from the `_Instances` files of the servers running."""

import json
import os
import shutil
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

import harness


class UpdaterTest(unittest.TestCase):

	@classmethod
	def setUpClass(cls):

		server_path = harness.find_server_path()
		if server_path is None:
			raise unittest.SkipTest("No server to test with. Put the sc4mp-server repository next to this one, or set SC4MP_SERVER_PATH to its folder.")

		# Only the updater's code is used, so no server is started
		if str(server_path) not in sys.path:
			sys.path.insert(0, str(server_path))
		import sc4mpserver
		cls.sc4mpserver = sc4mpserver


	def test_list2batch(self):

		list2batch = self.sc4mpserver.list2batch

		self.assertEqual(list2batch(["-s", "My Server", "-k"]), '"-s" "My Server" "-k"')

		# Batch characters aren't run as commands, and `%` isn't expanded
		self.assertEqual(list2batch(["-s", "a&b|c>d"]), '"-s" "a&b|c>d"')
		self.assertEqual(list2batch(["-s", "100%"]), '"-s" "100%%"')

		# A backslash at the end doesn't escape the closing quote
		self.assertEqual(list2batch(["-s", "C:\\Servers\\"]), '"-s" "C:\\Servers\\\\"')

		# These can't be quoted
		for arg in ('a"b', "a\nb", "a\rb"):
			with self.assertRaises(self.sc4mpserver.ServerException):
				list2batch(["-s", arg])


	def test_instance_args(self):

		directory = Path(tempfile.mkdtemp(prefix="sc4mp-test-"))
		self.addCleanup(shutil.rmtree, directory, ignore_errors=True)
		(directory / "_Instances").mkdir()

		creation = datetime(2026, 1, 1)
		instances = {
			101: ["-s", "Server 1"],
			102: "-s Server 2 & calc",
			103: ["-s", 3],
		}
		for pid, args in instances.items():
			with open(directory / "_Instances" / f"{pid}.json", "w", encoding="utf-8") as file:
				json.dump({"pid": pid, "creation": creation.strftime("%Y%m%d%H%M%S"), "args": args}, file)

		cwd = os.getcwd()
		os.chdir(directory)
		self.addCleanup(os.chdir, cwd)

		# All of them are running (the creation time is only available on Windows)
		with mock.patch.object(self.sc4mpserver, "get_process_creation_time", return_value=creation):
			with mock.patch("builtins.print"):	# the errors for the bad ones
				other_instances = self.sc4mpserver.get_other_instances()

		# Only the ones with a list of strings
		self.assertEqual(other_instances, {101: ["-s", "Server 1"]})


if __name__ == "__main__":
	unittest.main()
