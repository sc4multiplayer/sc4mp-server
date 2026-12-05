"""
The server's updates: checking the installer of a release before it's run. Only the Windows executable updates itself, so these call
the update code directly, without starting a server. Nothing is installed.
"""

import hashlib
import shutil
import tempfile
import unittest
from pathlib import Path

import harness	# puts the repository on the path
from core.util import check_release_asset_digest

INSTALLER = b"installer" * 1000


class ReleaseAssetDigestTest(unittest.TestCase):
	"""
	The check of a downloaded release file against the SHA-256 GitHub published for it. It's in core/, which the launcher shares, so
	this covers the launcher's updater and the SC4MP DLL it bundles too.
	"""


	def setUp(self):

		directory = Path(tempfile.mkdtemp(prefix="sc4mp-test-"))
		self.addCleanup(shutil.rmtree, directory, ignore_errors=True)
		self.path = directory / "installer.exe"
		self.path.write_bytes(INSTALLER)


	def asset(self, digest):
		"""A release asset as GitHub's API gives it, with `digest`."""

		return {"name": "installer.exe", "digest": digest}


	def test_matching_file_passes(self):
		"""Guards against every update being refused."""

		check_release_asset_digest(self.path, self.asset("sha256:" + hashlib.sha256(INSTALLER).hexdigest()))


	def test_file_without_its_sha256_is_refused(self):
		"""Guards against running an installer that isn't the one published, or that GitHub has no SHA-256 to check it against."""

		other_file = "sha256:" + hashlib.sha256(b"another installer").hexdigest()
		not_sha256 = "sha512:" + hashlib.sha512(INSTALLER).hexdigest()
		for digest in (other_file, None, not_sha256):
			with self.subTest(digest=digest):
				with self.assertRaises(ValueError):
					check_release_asset_digest(self.path, self.asset(digest))


if __name__ == "__main__":
	unittest.main()
