"""Stopping the server: it exits cleanly, with what it knew about its players written to its databases."""

import os
import signal
import unittest

import harness


class ShutdownTest(harness.ServerTestCase):

	new_server_for_each_test = True


	def log_in(self):
		"""Changes the databases right before the server is stopped. Returns the user's name on the server and their token."""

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
		"""Guards against a server stopped with SIGTERM never exiting, or losing what it knew about its players."""

		# eg. `docker stop`, or stopping a service
		login = self.log_in()
		self.server.process.send_signal(signal.SIGTERM)

		self.check_clean_stop(*login)


	@unittest.skipIf(os.name == "nt", "can't be sent to just the server on Windows")
	def test_ctrl_c(self):
		"""Guards against a server stopped with Ctrl+C never exiting, or losing what it knew about its players."""

		login = self.log_in()
		self.server.process.send_signal(signal.SIGINT)

		self.check_clean_stop(*login)


	def test_stop_request(self):
		"""Guards against a server asked to stop by `--stop` never exiting, or losing what it knew about its players."""

		# What `--stop` (and `stop.bat`) asks a running server to do
		login = self.log_in()
		self.server.request_stop()

		self.check_clean_stop(*login)


if __name__ == "__main__":
	unittest.main()
