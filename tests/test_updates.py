"""
The server's updates: which releases a running server installs. Only the Windows executable updates itself, so these call the update
code directly, without starting a server.
"""

import unittest
from datetime import datetime, timedelta

import harness	# puts the repository on the path
import sc4mpserver


def published(hours_ago):
	"""The time a release published `hours_ago` hours ago came out, as GitHub's API gives it."""

	return (datetime.utcnow() - timedelta(hours=hours_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")


class UpdateDelayTest(unittest.TestCase):


	def test_new_release_waits_for_the_delay(self):
		"""Guards against servers installing a release before there's been time to take a bad one down."""

		for hours_ago in (0, 1, 5.9):
			with self.subTest(hours_ago=hours_ago):
				self.assertFalse(sc4mpserver.is_release_old_enough(published(hours_ago), 6))


	def test_release_out_for_the_delay_is_installed(self):
		"""Guards against servers never installing a release, including hosts who turned the delay off."""

		for hours_ago, delay in ((6.1, 6), (48, 6), (0, 0)):
			with self.subTest(hours_ago=hours_ago, delay=delay):
				self.assertTrue(sc4mpserver.is_release_old_enough(published(hours_ago), delay))


if __name__ == "__main__":
	unittest.main()
