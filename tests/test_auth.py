"""Logging in: tokens, passwords and guests."""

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


class BanTest(harness.ServerTestCase):

	BANNED_USER_ID = harness.hash_user_id("banned-user")

	server_files = {
		"_Database/users.json": json.dumps({
			BANNED_USER_ID: {"ban": True},
		}),
	}


	def test_banned_user(self):

		with self.server.connect("banned-user") as s:
			with self.assertRaises(RefusedException) as refusal:
				s.token("banned-user")
		self.assertEqual(str(refusal.exception), "You are banned from this server.")

		# Not added to the address's users, so it doesn't count towards `max_ip_users`
		def address_users():
			return self.server.json("_Database", "clients.json").get(harness.HOST, {}).get("users")

		with self.server.connect("other-user") as s:
			s.token("other-user")
		self.assertEqual(harness.wait_for(address_users), [harness.hash_user_id("other-user")])


class BannedAddressTest(harness.ServerTestCase):

	server_files = {
		"_Database/clients.json": json.dumps({
			harness.HOST: {"users": [], "ban": True},
		}),
	}


	def test_banned_address(self):

		with self.server.connect("banned-address-user") as s:
			with self.assertRaises(RefusedException) as refusal:
				s.token("banned-address-user")
		self.assertEqual(str(refusal.exception), "You are banned from this server.")

		# No user entry is made, and the user isn't added to the address
		def saved():
			return self.server.json("_Database", "clients.json").get(harness.HOST, {}).get("last_contact")

		self.assertTrue(harness.wait_for(saved))
		self.assertEqual(self.server.json("_Database", "clients.json")[harness.HOST]["users"], [])
		self.assertNotIn(harness.hash_user_id("banned-address-user"), self.server.json("_Database", "users.json"))


if __name__ == "__main__":
	unittest.main()
