"""Stopping the server: it exits cleanly, with what it knew about its players written to its databases."""

import hashlib
import os
import signal
import time
import unittest

import harness


class ShutdownTest(harness.ServerTestCase):

	new_server_for_each_test = True


	def log_in(self):
		"""Changes the databases right before the server is stopped. Returns the user's name on the server and their token."""

		# The server's threads take up to a tenth of a second to notice it's running, and a server stopped before that never exits
		time.sleep(0.5)

		with self.server.connect("shutdown-user") as s:
			return harness.hash_user_id("shutdown-user"), s.token("shutdown-user")


	def check_clean_stop(self, hashed_user_id, token):

		self.assertEqual(self.server.wait(), 0)

		log = self.server.log()
		for problem in ("[ERROR]", "[FATAL]", "Traceback"):
			self.assertNotIn(problem, log)

		self.assertEqual(self.server.json("_Database", "users.json")[hashed_user_id]["token"], token)
		self.assertIn(harness.HOST, self.server.json("_Database", "clients.json"))
		self.assertIn("0_0", self.server.region_database())


	@unittest.skipIf(os.name == "nt", "Windows has no SIGTERM")
	def test_sigterm(self):

		# eg. `docker stop`, or stopping a service
		login = self.log_in()
		self.server.process.send_signal(signal.SIGTERM)

		self.check_clean_stop(*login)


	@unittest.skipIf(os.name == "nt", "can't be sent to just the server on Windows")
	def test_ctrl_c(self):

		login = self.log_in()
		self.server.process.send_signal(signal.SIGINT)

		self.check_clean_stop(*login)


	def test_stop_request(self):

		# What `--stop` (and `stop.bat`) asks a running server to do
		login = self.log_in()
		request_path = self.server.path / "stop.json"
		request_path.with_suffix(".tmp").write_text("{}")
		os.replace(request_path.with_suffix(".tmp"), request_path)	# so the server never finds the file while it's still open here

		self.check_clean_stop(*login)


if __name__ == "__main__":
	unittest.main()
