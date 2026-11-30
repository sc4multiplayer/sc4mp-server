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


	def test_new_token(self):

		user_id = "new-token-user"
		hashed_user_id = harness.hash_user_id(user_id)

		with self.server.connect(user_id) as s:
			old_token = s.token(user_id)
		with self.server.connect(user_id) as s:
			new_token = s.token(user_id)

		# Only the newest token is known
		old_proof = hashlib.sha256((hashed_user_id + old_token).encode()).hexdigest()
		new_proof = hashlib.sha256((hashed_user_id + new_token).encode()).hexdigest()
		with self.server.connect() as s:
			self.assertIsNone(s.user_id(old_proof))
		with self.server.connect() as s:
			self.assertEqual(s.user_id(new_proof), hashed_user_id)


class SavedTokenTest(harness.ServerTestCase):

	TOKEN = "a" * 32
	SAVED_USER_ID = harness.hash_user_id("saved-user")
	BANNED_USER_ID = harness.hash_user_id("banned-user")

	# Users from before the server started
	server_files = {
		"_Database/users.json": json.dumps({
			SAVED_USER_ID: {"token": TOKEN},
			BANNED_USER_ID: {"token": TOKEN, "ban": True},
			harness.hash_user_id("no-token-user"): {},
		}),
	}


	def test_saved_token(self):

		proof = hashlib.sha256((self.SAVED_USER_ID + self.TOKEN).encode()).hexdigest()
		with self.server.connect() as s:
			self.assertEqual(s.user_id(proof), self.SAVED_USER_ID)


	def test_banned_user(self):

		proof = hashlib.sha256((self.BANNED_USER_ID + self.TOKEN).encode()).hexdigest()
		with self.server.connect() as s:
			self.assertIsNone(s.user_id(proof))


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


if __name__ == "__main__":
	unittest.main()
