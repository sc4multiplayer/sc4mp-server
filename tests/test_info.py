"""The server starts and answers the requests the launcher's server list sends."""

import unittest
from datetime import datetime, timedelta

import harness


class InfoTest(harness.ServerTestCase):

	server_config = {
		"INFO": {
			"server_id": "test-server-id",
			"server_name": "Test Server",
			"server_description": "A server for the tests.",
			"server_url": "example.com",
		},
	}


	def test_info(self):

		with self.server.connect() as s:
			info = s.info()

		self.assertEqual(info["server_id"], "test-server-id")
		self.assertEqual(info["server_name"], "Test Server")
		self.assertEqual(info["server_description"], "A server for the tests.")
		self.assertEqual(info["server_url"], "example.com")
		self.assertTrue(info["server_version"])
		self.assertIs(info["private"], False)
		self.assertIs(info["password_enabled"], False)
		self.assertIs(info["chat_enabled"], True)


	def test_ping(self):

		with self.server.connect() as s:
			s.ping()	# raises an error if the server doesn't answer


	def test_readme_files(self):

		# Each of the server's own folders says what it holds, and whether it's safe to delete
		for folder in ("_Backups", "_Database", "_Temp"):
			text = self.server.path.joinpath(folder, "_README.txt").read_text()
			self.assertIn("This folder holds", text)
			self.assertIn("safe to delete", text)


	def test_time(self):

		# Once the second the server started in has passed, the time it gives has to be later
		started = datetime.strptime(self.server.info["time"], "%Y-%m-%d %H:%M:%S")

		def second_passed():
			return datetime.now() >= started + timedelta(seconds=1)

		harness.wait_for(second_passed)

		with self.server.connect() as s:
			server_time = s.time()

		self.assertGreater(server_time, started)
		self.assertLess(abs((datetime.now() - server_time).total_seconds()), 5)


if __name__ == "__main__":
	unittest.main()
