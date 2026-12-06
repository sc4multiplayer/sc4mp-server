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
		"""Guards against chat messages not reaching the players listening, or the message of the day and the old messages not reaching players who join."""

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
		"""Guards against a player flooding the chat with more messages than the rate limit allows, or slowing down the other players."""

		for count in range(5):
			self.server.chat("chat-spammer", f"message {count}")

		with self.assertRaises(RefusedException):
			self.server.chat("chat-spammer", "one too many")

		# Only that player is slowed down
		self.server.chat("chat-bystander", "still works")


	def test_filter(self):
		"""Guards against the words in `chat_filter.txt` reaching the other players, whatever their case."""

		listener = self.server.subscribe("filter-listener")
		self.addCleanup(listener.close)

		self.server.chat("filter-sender", "my Alpaca ate the llama's lunch")

		listener.wait_for("chat", message="my ****** ate the llama's lunch")


class ChatDisabledTest(harness.ServerTestCase):

	server_config = {
		"CHAT": {
			"chat_enabled": False,
		},
	}


	def test_chat_is_refused(self):
		"""Guards against players still being able to chat on a server where the host turned the chat off."""

		# The launcher hides the chat when the server says it's off
		self.assertIs(self.server.info["chat_enabled"], False)

		with self.assertRaises(RefusedException):
			self.server.chat("muted-player", "is anyone there?")


class ChatHistoryTest(harness.ServerTestCase):

	server_config = {
		"CHAT": {
			"chat_history": 2,	# fewer than the messages each test sends
		},
	}


	def history(self, user_id):
		"""Returns the messages a player who joins now gets as chat history."""

		listener = self.server.subscribe(user_id)
		self.addCleanup(listener.close)

		# The history is sent before the welcome, so it's all here once the welcome is
		listener.wait_for("welcome")

		history = []
		for event in listener.events:
			if event.get("event") != "chat":
				continue
			history.append(event["message"])
		return history


	def test_only_recent_messages_are_sent(self):
		"""Guards against players who join getting more old messages than `chat_history`, or none of them."""

		for count in range(3):
			self.server.chat("history-sender", f"recent message {count}")

		self.assertEqual(self.history("history-latecomer"), ["recent message 1", "recent message 2"])


	def test_history_is_kept_across_restarts(self):
		"""Guards against the chat history being lost when the server restarts."""

		for count in range(3):
			self.server.chat("restart-sender", f"before the restart {count}")

		self.server.restart()

		self.assertEqual(self.history("restart-latecomer"), ["before the restart 1", "before the restart 2"])


class NoMotdTest(harness.ServerTestCase):

	server_config = {
		"CHAT": {
			"chat_motd": "",
		},
	}


	def test_empty_motd_is_not_sent(self):
		"""Guards against players being welcomed with a blank message of the day when the host left `chat_motd` empty."""

		listener = self.server.subscribe("motd-listener")
		self.addCleanup(listener.close)

		self.assertNotIn("motd", listener.wait_for("welcome"))


if __name__ == "__main__":
	unittest.main()
