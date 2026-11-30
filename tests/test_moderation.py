"""Moderation: muted players can't chat, and players can report something to the host with "/report" in chat."""

import json
import unittest
from datetime import datetime, timedelta

import harness
from core.networking import RefusedException


class ReportTest(harness.ServerTestCase):


	def test_report(self):

		listener = self.server.subscribe("report-listener")
		self.addCleanup(listener.close)
		self.server.chat("report-bob", "something rude")
		listener.wait_for("chat", message="something rude")

		# Players report with any launcher, from the chat
		with self.assertRaises(RefusedException) as refusal:
			self.server.chat("report-alice", "/report Bob was rude")
		self.assertEqual(str(refusal.exception), "It went to the server's host as a report instead.")

		# The host gets it with what was said, and nobody else sees it
		with open(self.server.path / "_Database" / "reports.jsonl", encoding="utf-8") as file:
			reports = [json.loads(line) for line in file]
		report = [report for report in reports if report["user_id"] == harness.hash_user_id("report-alice")][-1]
		self.assertEqual(report["reason"], "Bob was rude")
		self.assertIn("something rude", [event["message"] for event in report["chat"]])
		self.server.chat("report-bob", "after the report")
		listener.wait_for("chat", message="after the report")
		self.assertNotIn("/report Bob was rude", [event.get("message") for event in listener.events])
		self.assertIn("Report from", self.server.log())


	def test_report_limits(self):

		with self.assertRaises(RefusedException) as refusal:
			self.server.chat("report-carol", "/report")
		self.assertEqual(str(refusal.exception), "Say what you're reporting, eg. \"/report Bob keeps spamming\".")

		for count in range(3):
			with self.assertRaises(RefusedException) as refusal:
				self.server.chat("report-carol", f"/report number {count}")
			self.assertEqual(str(refusal.exception), "It went to the server's host as a report instead.")

		with self.assertRaises(RefusedException) as refusal:
			self.server.chat("report-carol", "/report one too many")
		self.assertEqual(str(refusal.exception), "You've sent too many reports. Try again later.")


	def test_reports_header(self):

		# Launchers only offer reporting when the server's info says it takes reports
		self.assertIs(self.server.info["reports_enabled"], True)


class ReportsDisabledTest(harness.ServerTestCase):
	"""Reports are sent through the chat, so a server with chat turned off doesn't take them."""

	server_config = {
		"CHAT": {
			"chat_enabled": False,
		},
	}


	def test_reports_header(self):

		self.assertIs(self.server.info["reports_enabled"], False)
		with self.assertRaises(RefusedException) as refusal:
			self.server.chat("report-dave", "/report Bob was rude")
		self.assertEqual(str(refusal.exception), "Chat is disabled on this server.")


class MuteTest(harness.ServerTestCase):
	"""Muting a player, by editing `users.json` before the server starts."""

	MUTE_END = (datetime.now() + timedelta(days=1)).strftime("%Y-%m-%d %H:%M:%S")

	server_files = {
		"_Database/users.json": json.dumps({
			harness.hash_user_id("muted-forever"): {"mute": True},
			harness.hash_user_id("muted-for-a-day"): {"mute": MUTE_END},
			harness.hash_user_id("mute-ended"): {"mute": "2000-01-01 00:00:00"},
		}),
	}


	def test_muted_player_cant_chat(self):

		with self.assertRaises(RefusedException) as refusal:
			self.server.chat("muted-forever", "hello")
		self.assertEqual(str(refusal.exception), "You're muted on this server.")

		with self.assertRaises(RefusedException) as refusal:
			self.server.chat("muted-for-a-day", "hello")
		self.assertEqual(str(refusal.exception), f"You're muted on this server until {self.MUTE_END[:16]}.")

		self.server.chat("mute-ended", "hello again")


	def test_muted_player_still_plays_and_reports(self):

		# They can still read chat
		listener = self.server.subscribe("muted-forever")
		self.addCleanup(listener.close)
		self.server.chat("mute-bystander", "can you read this")
		listener.wait_for("chat", message="can you read this")

		with self.assertRaises(RefusedException) as refusal:
			self.server.chat("muted-forever", "/report I was muted by mistake")
		self.assertEqual(str(refusal.exception), "It went to the server's host as a report instead.")


class IpMuteTest(harness.ServerTestCase):
	"""Muting everyone on an IP (eg. guests) in `clients.json`. Every player in the tests connects from this computer."""

	server_files = {
		"_Database/clients.json": json.dumps({harness.HOST: {"mute": True}}),
	}


	def test_muted_ip_cant_chat(self):

		with self.assertRaises(RefusedException) as refusal:
			self.server.chat("ip-muted", "hello")
		self.assertEqual(str(refusal.exception), "You're muted on this server.")



if __name__ == "__main__":
	unittest.main()
