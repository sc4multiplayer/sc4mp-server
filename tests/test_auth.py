"""Logging in: tokens, passwords, guests, private servers, bans and the limit of users on one IP address."""

import hashlib
import json
import unittest

import harness
from core.networking import RefusedException


class TokenTest(harness.ServerTestCase):


	def test_token(self):

		user_id = "token-user"
		hashed_user_id = harness.hash_user_id(user_id)

		with self.server.connect(user_id) as s:
			token = s.token(user_id)

		self.assertEqual(len(token), 32)

		# The launcher checks the server still knows it before logging in again
		proof = hashlib.sha256((hashed_user_id + token).encode()).hexdigest()
		with self.server.connect() as s:
			self.assertEqual(s.user_id(proof), hashed_user_id)
		with self.server.connect() as s:
			self.assertIsNone(s.user_id("0" * 64))

		def saved_token():
			return self.server.json("_Database", "users.json").get(hashed_user_id, {}).get("token")

		self.assertEqual(harness.wait_for(saved_token), token)


	def test_token_without_user_id_is_refused(self):
		"""Guards against every launcher that sends no user ID logging in as one shared user, "None"."""

		with self.server.connect() as s:
			with self.assertRaises(RefusedException) as refusal:
				s.token(None)
		self.assertEqual(str(refusal.exception), "Invalid user ID.")

		self.assertNotIn(harness.hash_user_id("None"), self.server.json("_Database", "users.json"))


class PrivateTest(harness.ServerTestCase):

	server_config = {
		"SECURITY": {
			"private": True,
		},
	}


	def test_files_need_a_user_id(self):
		"""Guards against a private server's plugins and regions being downloaded by anyone who sends no user ID."""

		with self.server.connect() as s:
			with self.assertRaises(RefusedException) as refusal:
				s.regions_table()
		self.assertEqual(str(refusal.exception), "Invalid user ID.")

		with self.server.connect("private-member") as s:
			self.assertTrue(s.regions_table())


	def test_file_downloads_need_a_user_id(self):
		"""Guards against a private server sending its plugins and regions themselves, not just their lists, to anyone who sends no user ID."""

		for target in ("plugins", "regions"):

			# The server only sends files it lists, but their md5s are easy to know
			#  -> the default files are the same on every server
			#  -> players who joined before they were locked out still have the list
			with self.server.connect("private-member") as s:
				file_table = s.file_table(target)[:1]

			with self.server.connect() as s:
				with self.assertRaises(RefusedException):
					list(s.file_table_data(target, file_table))


class PrivatePasswordTest(harness.ServerTestCase):

	PASSWORD = "llama"

	server_config = {
		"SECURITY": {
			"private": True,
			"password_enabled": True,
			"password": PASSWORD,
		},
	}


	def test_files_need_the_password(self):
		"""Guards against a private server's plugins and regions being downloaded by players who don't have its password."""

		with self.server.connect("private-outsider", "alpaca") as s:
			with self.assertRaises(RefusedException) as refusal:
				s.plugins_table()
		self.assertEqual(str(refusal.exception), "Incorrect password.")

		with self.server.connect("private-member", self.PASSWORD) as s:
			self.assertTrue(s.regions_table())


	def test_file_downloads_need_the_password(self):
		"""Guards against a private server sending its plugins and regions themselves, not just their lists, to players who don't have its password."""

		for target in ("plugins", "regions"):

			# A member's list, since the server only sends files it lists (see `PrivateTest`)
			with self.server.connect("private-member", self.PASSWORD) as s:
				file_table = s.file_table(target)[:1]

			with self.server.connect("private-outsider", "alpaca") as s:
				with self.assertRaises(RefusedException):
					list(s.file_table_data(target, file_table))


	def test_guests_cant_chat(self):
		"""Guards against players without the password chatting on a private server, which Readme.html says guests can't."""

		self.assertIs(self.server.info["guest_chat"], False)

		with self.assertRaises(RefusedException) as refusal:
			self.server.chat("private-guest", "hello", password="")
		self.assertEqual(str(refusal.exception), "Incorrect password.")


class PasswordTest(harness.ServerTestCase):

	PASSWORD = "llama"

	server_config = {
		"SECURITY": {
			"password_enabled": True,
			"password": PASSWORD,
		},
	}


	def test_info(self):

		self.assertIs(self.server.info["password_enabled"], True)
		self.assertIs(self.server.info["private"], False)
		self.assertIs(self.server.info["guest_chat"], True)


	def test_right_password(self):

		with self.server.connect() as s:
			self.assertTrue(s.check_password(self.PASSWORD))

		with self.server.connect("member", self.PASSWORD) as s:
			self.assertEqual(len(s.token("member")), 32)


	def test_files_dont_need_the_password(self):
		"""Guards against a server that isn't private hiding its plugins and regions, and so its stats in the server list, from players who haven't entered the password yet."""

		with self.server.connect() as s:
			self.assertTrue(s.plugins_table())
		with self.server.connect() as s:
			self.assertTrue(s.regions_table())


	def test_wrong_password(self):

		with self.server.connect() as s:
			self.assertFalse(s.check_password("alpaca"))

		with self.server.connect("intruder", "alpaca") as s:
			with self.assertRaises(RefusedException) as refusal:
				s.token("intruder")
		self.assertEqual(str(refusal.exception), "Incorrect password.")

		self.assertNotIn(harness.hash_user_id("intruder"), self.server.json("_Database", "users.json"))


	def test_guest_can_chat_but_not_log_in(self):

		# The launcher sends an empty password for players who join as guests
		member = self.server.subscribe("guest-test-member", self.PASSWORD)
		self.addCleanup(member.close)
		guest = self.server.subscribe("guest-test-guest", "")
		self.addCleanup(guest.close)

		self.server.chat("guest-test-guest", "hello from a guest", password="")

		event = member.wait_for("chat", message="hello from a guest")
		self.assertTrue(event["name"].startswith("Guest "), event)

		# But no token, so no saving cities
		with self.server.connect("guest-test-guest", "") as s:
			with self.assertRaises(RefusedException) as refusal:
				s.token("guest-test-guest")
		self.assertEqual(str(refusal.exception), "Incorrect password.")

		with self.server.connect("guest-test-guest", "") as s:
			with self.assertRaises(RefusedException) as refusal:
				s.save()
		self.assertEqual(str(refusal.exception), "Incorrect password.")


class BannedUserTest(harness.ServerTestCase):

	# Hosts ban a player by setting "ban" on their entry in the users database
	server_files = {
		"_Database/users.json": json.dumps({harness.hash_user_id("banned-player"): {"ban": True}}),
	}


	def test_banned_player_cant_log_in(self):
		"""Guards against a banned player getting a token (and so saving cities) or chatting."""

		with self.server.connect("banned-player") as s:
			with self.assertRaises(RefusedException) as refusal:
				s.token("banned-player")
		self.assertEqual(str(refusal.exception), "You are banned from this server.")

		with self.assertRaises(RefusedException) as refusal:
			self.server.chat("banned-player", "hello")
		self.assertEqual(str(refusal.exception), "You are banned from this server.")

		# Other players on the same IP address aren't affected
		with self.server.connect("innocent-player") as s:
			self.assertEqual(len(s.token("innocent-player")), 32)


class BannedAddressTest(harness.ServerTestCase):

	# Hosts ban an IP address by setting "ban" on its entry in the clients database
	server_files = {
		"_Database/clients.json": json.dumps({harness.HOST: {"ban": True}}),
	}


	def test_nobody_can_log_in_from_a_banned_address(self):
		"""Guards against a banned IP address getting around the ban with a new user ID."""

		with self.server.connect("new-player") as s:
			with self.assertRaises(RefusedException) as refusal:
				s.token("new-player")
		self.assertEqual(str(refusal.exception), "You are banned from this server.")


class BannedMayorAddressTest(harness.ServerTestCase):

	PASSWORD = "llama"

	server_config = {
		"SECURITY": {
			"password_enabled": True,
			"password": PASSWORD,
		},
	}

	# A banned player who has logged in from this IP address before
	server_files = {
		"_Database/users.json": json.dumps({harness.hash_user_id("banned-mayor"): {"ban": True}}),
		"_Database/clients.json": json.dumps({harness.HOST: {"users": [harness.hash_user_id("banned-mayor")]}}),
	}


	def test_guests_cant_chat_from_a_banned_mayors_address(self):
		"""Guards against a banned player coming back to chat as a guest, which needs no password and no known user ID."""

		with self.assertRaises(RefusedException) as refusal:
			self.server.chat("guest-alias", "hello", password="")
		self.assertEqual(str(refusal.exception), "You are banned from this server.")


class UserLimitTest(harness.ServerTestCase):

	server_config = {
		"SECURITY": {
			"max_ip_users": 2,
		},
	}


	def test_user_limit(self):
		"""Guards against one IP address making more user IDs than `max_ip_users` allows, or a known one being locked out."""

		for user_id in ["limit-player-1", "limit-player-2"]:
			with self.server.connect(user_id) as s:
				s.token(user_id)

		with self.server.connect("limit-player-3") as s:
			with self.assertRaises(RefusedException) as refusal:
				s.token("limit-player-3")
		self.assertEqual(str(refusal.exception), "User limit exceeded.")

		# The ones it already knows can still log in
		with self.server.connect("limit-player-1") as s:
			self.assertEqual(len(s.token("limit-player-1")), 32)


class NoUserLimitTest(harness.ServerTestCase):

	server_config = {
		"SECURITY": {
			"max_ip_users": None,
		},
	}


	def test_no_user_limit(self):
		"""Guards against an empty `max_ip_users` limiting players instead of meaning no limit."""

		for count in range(5):
			user_id = f"unlimited-player-{count}"
			with self.server.connect(user_id) as s:
				self.assertEqual(len(s.token(user_id)), 32)


if __name__ == "__main__":
	unittest.main()
