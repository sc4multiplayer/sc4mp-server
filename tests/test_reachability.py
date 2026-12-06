"""The server warns the host that players probably can't reach it from the internet when nothing from the internet connects soon after another server accepts its `AddSrv`."""

import time
import unittest

import harness

TIMEOUT = 2	# seconds the servers wait for a request from the internet in these tests, instead of a few minutes
SYNC_TIMEOUT = 75	# seconds a server can take to contact its first official server, since it waits up to a minute before each
WARNING = "Nobody from the internet has connected to port"


class ReachabilityTest(harness.ServerTestCase):
	"""Discoverable servers whose official servers are on this computer, so every request they get comes from this computer, never from the internet."""

	new_server_for_each_test = True


	def setUp(self):

		pass	# each test starts its servers with `start`, since a server needs the port of its official server


	def start(self, official_server_port):
		"""Starts a discoverable server whose only official server is the one on this computer at `official_server_port`."""

		server = harness.ServerProcess({"NETWORK": {"discoverable": True}}, constants={
			"SC4MP_SERVERS": [(harness.HOST, official_server_port)],
			"SC4MP_REACHABILITY_TIMEOUT": TIMEOUT,
		})
		self.addCleanup(server.cleanup)
		server.start()
		return server


	def test_warns_when_nobody_connects_from_the_internet(self):
		"""Guards against the host not being told that players outside their network can't join, or being told they can after requests from their own network."""

		official_server = self.start(harness.free_port())	# accepts `AddSrv` and connects back, but from this computer
		self.server = self.start(official_server.port)

		self.assertTrue(harness.wait_for(lambda: WARNING in self.server.log(), SYNC_TIMEOUT + TIMEOUT), "The server didn't warn that players probably can't join.")


	def test_no_warning_when_no_official_server_answers(self):
		"""Guards against telling the host that players can't join when it's the official servers that are down, or this computer that's offline."""

		port = harness.free_port()	# nothing listens on it
		self.server = self.start(port)

		self.assertTrue(harness.wait_for(lambda: f"Failed to synchronize server list with {harness.HOST}:{port}" in self.server.log(), SYNC_TIMEOUT), "The server didn't try to contact its official server.")
		time.sleep(TIMEOUT + 2)
		self.assertNotIn(WARNING, self.server.log())


if __name__ == "__main__":
	unittest.main()
