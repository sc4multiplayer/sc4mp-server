"""
The server's updates: downloading the installer of a release. Only the Windows executable updates itself, so these call the update
code directly, without starting a server, and with a web server on this computer instead of GitHub. Nothing is installed.
"""

import http.server
import shutil
import tempfile
import threading
import unittest
from pathlib import Path

import harness	# puts the repository on the path
import sc4mpserver

DOWNLOAD_TIMEOUT = 10	# seconds a download gets before the test counts it as hung


class DownloadCutShortHandler(http.server.BaseHTTPRequestHandler):
	"""
	Sends half of a file and closes the connection, though it says the file is twice as big, like a download that's cut short.
	"""

	DATA = b"installer" * 1000


	def do_GET(self):

		self.send_response(200)
		self.send_header("Content-Length", str(2 * len(self.DATA)))
		self.end_headers()
		self.wfile.write(self.DATA)


	def log_message(self, format, *args):

		pass	# keeps the tests' output clean


class UpdateDownloadTest(unittest.TestCase):


	def setUp(self):

		self.web_server = http.server.ThreadingHTTPServer((harness.HOST, 0), DownloadCutShortHandler)
		threading.Thread(target=self.web_server.serve_forever, daemon=True).start()
		self.addCleanup(self.web_server.server_close)
		self.addCleanup(self.web_server.shutdown)

		self.directory = Path(tempfile.mkdtemp(prefix="sc4mp-test-"))
		self.addCleanup(shutil.rmtree, self.directory, ignore_errors=True)


	def test_download_cut_short_fails(self):
		"""Guards against the updater hanging forever when the connection closes before the whole installer has arrived."""

		url = f"http://{harness.HOST}:{self.web_server.server_port}/installer.exe"
		errors = []

		def download():
			try:
				sc4mpserver.download_update(url, str(self.directory / "installer.exe"))
			except Exception as e:
				errors.append(e)

		# In a thread, so a download that hangs fails the test instead of stopping the tests
		thread = threading.Thread(target=download, daemon=True)
		thread.start()
		thread.join(DOWNLOAD_TIMEOUT)

		self.assertFalse(thread.is_alive(), "The download hung.")
		self.assertEqual([type(e) for e in errors], [sc4mpserver.ServerException])


if __name__ == "__main__":
	unittest.main()
