"""The server list: which address is kept when a server is found at two addresses."""

import sys
import unittest

import harness


class HostnameTest(unittest.TestCase):

	@classmethod
	def setUpClass(cls):

		server_path = harness.find_server_path()
		if server_path is None:
			raise unittest.SkipTest("No server to test with. Put the sc4mp-server repository next to this one, or set SC4MP_SERVER_PATH to its folder.")

		# Only the server list's code is used, so no server is started
		if str(server_path) not in sys.path:
			sys.path.insert(0, str(server_path))
		import sc4mpserver
		cls.is_hostname_of = staticmethod(sc4mpserver.ServerList.is_hostname_of)


	def test_hostname_replaces_ip(self):

		# Eg. a server listed by IP address that sets its `domain`
		self.assertTrue(self.is_hostname_of(("localhost", 7240), ("127.0.0.1", 7240)))


	def test_other_addresses_dont(self):

		# Another port
		self.assertFalse(self.is_hostname_of(("localhost", 7241), ("127.0.0.1", 7240)))

		# A hostname that doesn't resolve to the IP address
		self.assertFalse(self.is_hostname_of(("localhost", 7240), ("192.0.2.1", 7240)))
		self.assertFalse(self.is_hostname_of(("does-not-exist.invalid", 7240), ("127.0.0.1", 7240)))

		# Two IP addresses, or a hostname that's already listed
		self.assertFalse(self.is_hostname_of(("127.0.0.2", 7240), ("127.0.0.1", 7240)))
		self.assertFalse(self.is_hostname_of(("127.0.0.1", 7240), ("localhost", 7240)))
		self.assertFalse(self.is_hostname_of(("localhost", 7240), ("localhost", 7240)))


if __name__ == "__main__":
	unittest.main()
