"""Chat: messages reach the players who are listening, with the rate limit and the word filter applied."""

import unittest

import harness
from core.networking import RefusedException


class ChatTest(harness.ServerTestCase):

	server_config = {
		"CHAT": {
			"chat_motd": "Welcome to the test server.",
		},
	}

	# The server's own word list isn't used, so the tests don't depend on what's in it
	server_files = {
		"chat_filter.txt": "alpaca\n",
	}


	def test_chat_reaches_subscribers(self):

		listener = self.server.subscribe("chat-listener")
		self.addCleanup(listener.close)

		# Players are welcomed with the message of the day when they join
		self.assertEqual(listener.wait_for("welcome")["motd"], "Welcome to the test server.")

		self.server.chat("chat-sender", "hello everyone")

		event = listener.wait_for("chat", message="hello everyone")
		self.assertEqual(event["user_id"], harness.hash_user_id("chat-sender"))
		self.assertNotIn("history", event)

		# Players who join later get it as an old message
		latecomer = self.server.subscribe("chat-latecomer")
		self.addCleanup(latecomer.close)
		self.assertIs(latecomer.wait_for("chat", message="hello everyone")["history"], True)


	def test_rate_limit(self):

		for count in range(5):
			self.server.chat("chat-spammer", f"message {count}")

		with self.assertRaises(RefusedException) as refusal:
			self.server.chat("chat-spammer", "one too many")
		self.assertEqual(str(refusal.exception), "You're sending messages too quickly. Wait a few seconds.")

		# Only that player is slowed down
		self.server.chat("chat-bystander", "still works")


	def test_filter(self):

		listener = self.server.subscribe("filter-listener")
		self.addCleanup(listener.close)

		self.server.chat("filter-sender", "my Alpaca ate the llama's lunch")

		listener.wait_for("chat", message="my ****** ate the llama's lunch")


if __name__ == "__main__":
	unittest.main()
