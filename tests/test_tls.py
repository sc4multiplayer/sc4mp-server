"""Connections encrypted with TLS, with a certificate the server makes for itself, while launchers from before TLS still connect without it."""

import hashlib
import ssl
import unittest
from pathlib import Path

import harness
from core.networking import client_tls_context


class TLSTest(harness.ServerTestCase):


	def connect_tls(self, user_id=None, password=None):
		"""Returns a connection wrapped in TLS, as the launcher makes them."""

		return self.server.connect(user_id, password).start_tls(client_tls_context())


	def test_certificate(self):

		# Made when the server first started, and the one it uses for every connection
		certificate = (self.server.path / "_Database" / "tls_certificate.pem").read_text()
		fingerprint = hashlib.sha256(ssl.PEM_cert_to_DER_cert(certificate)).hexdigest()
		self.assertTrue((self.server.path / "_Database" / "tls_key.pem").exists())

		for _ in range(2):
			with self.connect_tls() as s:
				self.assertEqual(s.fingerprint(), fingerprint)
				self.assertEqual(s.info()["server_id"], self.server.info["server_id"])


	def test_plain_connection(self):

		# Launchers from before TLS send plain messages
		with self.server.connect() as s:
			self.assertEqual(s.info()["server_id"], self.server.info["server_id"])


	def test_download(self):

		expected_files = harness.files_on_disk(self.server.path / "Plugins")

		with self.connect_tls() as s:
			file_table = s.plugins_table()

		downloaded = set()
		with self.connect_tls() as s:
			for checksum, size, relpath, chunks in s.plugins_data(file_table):
				data = b"".join(chunks)
				downloaded.add((hashlib.md5(data).hexdigest(), len(data), relpath))

		self.assertTrue(expected_files)
		self.assertEqual(downloaded, expected_files)


	def test_save(self):

		path = self.temporary_directory() / "city.sc4"
		savegame = harness.make_savegame(self.server.savegame_path(0, 0), path, city="Llamaville", mayor="Alice")

		with self.connect_tls("alice") as s:
			s.save()
			s.send_json([harness.DEFAULT_REGION, [path.stat().st_size]])
			s.sendall(Path(savegame).read_bytes())
			self.assertEqual(s.save_result(), "ok")

		self.assertEqual(self.server.tile(0, 0)["owner"], harness.hash_user_id("alice"))


if __name__ == "__main__":
	unittest.main()
