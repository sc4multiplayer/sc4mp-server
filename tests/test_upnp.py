"""UPnP: with the `upnp` setting on, the server forwards its port on the router while it runs, and keeps running when it can't."""

import http.server
import os
import signal
import socket
import threading
import time
import unittest
import xml.etree.ElementTree as ElementTree

import harness

EXTERNAL_ADDRESS = "203.0.113.5"	# the fake router's internet address

SOAP_ENVELOPE = "<?xml version=\"1.0\"?>\r\n<s:Envelope xmlns:s=\"http://schemas.xmlsoap.org/soap/envelope/\" s:encodingStyle=\"http://schemas.xmlsoap.org/soap/encoding/\"><s:Body>{}</s:Body></s:Envelope>"


class FakeRouter:
	"""
	A router with UPnP on this computer: it answers UPnP discovery, describes itself and forwards ports (only on paper), and records what it's asked.

	`service` is the UPnP service it forwards ports with: "WANIPConnection", or "WANPPPConnection" like DSL routers. With `answer_discovery` false, it never answers discovery, like a network without a router with UPnP. `refuse` is a UPnP error it refuses every forwarding with (eg. 606 for a router that doesn't let UPnP change its settings), `permanent_only` makes it refuse forwardings that end after a while (error 725), and `refuse_again` makes it refuse to forward a port it already forwards, even to the same computer (error 718), as some routers do. `forwarded_to` is a computer it already forwards every port to.

	Like a device on the network that only pretends to be a router: `location_host` is the host its answers to discovery give for its description (eg. "localhost", which isn't the address it answers from), `control_url` the control URL its description gives, and `slow` makes it send its description a byte at a time.
	"""


	def __init__(self, service="WANIPConnection", answer_discovery=True, refuse=None, permanent_only=False, refuse_again=False, forwarded_to=None, location_host=harness.HOST, control_url="/ctl/Conn", slow=False):

		self.service_type = f"urn:schemas-upnp-org:service:{service}:1"
		self.answer_discovery = answer_discovery
		self.refuse = refuse
		self.permanent_only = permanent_only
		self.refuse_again = refuse_again
		self.forwarded_to = forwarded_to
		self.control_url = control_url
		self.slow = slow

		self.searches = []	# the discovery requests it received
		self.requests = []	# the UPnP actions it was sent: (action, its values by name, the address it came from)
		self.forwardings = {}	# the ports it forwards, by port: the values of the `AddPortMapping` that forwarded it
		self.lock = threading.Lock()	# the server's requests are answered on other threads than the test's

		self.discovery = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
		self.discovery.bind((harness.HOST, 0))
		self.discovery.settimeout(0.1)
		self.discovery_address = self.discovery.getsockname()	# what the server sends discovery to, instead of the network's routers

		self.http = http.server.ThreadingHTTPServer((harness.HOST, 0), FakeRouterRequestHandler)
		self.http.router = self
		self.location = f"http://{location_host}:{self.http.server_address[1]}/rootDesc.xml"

		self.running = True
		self.threads = [
			threading.Thread(target=self.answer_discovery_requests, daemon=True),
			threading.Thread(target=self.http.serve_forever, daemon=True),
		]
		for thread in self.threads:
			thread.start()


	def close(self):

		self.running = False
		self.http.shutdown()
		self.http.server_close()
		for thread in self.threads:
			thread.join()
		self.discovery.close()


	def find(self, action):
		"""Returns the first request for an action that the router received, or `None`."""

		with self.lock:
			for request in self.requests:
				if request[0] == action:
					return request
		return None


	def count(self, action):

		with self.lock:
			return len([request for request in self.requests if request[0] == action])


	def is_forwarded(self, port):

		with self.lock:
			return str(port) in self.forwardings


	def answer_discovery_requests(self):

		while self.running:

			try:
				data, address = self.discovery.recvfrom(4096)
			except socket.timeout:
				continue

			text = data.decode("latin-1")
			with self.lock:
				self.searches.append(text)

			if not self.answer_discovery:
				continue

			search_target = ""
			for line in text.split("\r\n"):
				if line.lower().startswith("st:"):
					search_target = line[3:].strip()

			self.discovery.sendto((
				"HTTP/1.1 200 OK\r\n"
				"CACHE-CONTROL: max-age=120\r\n"
				f"ST: {search_target}\r\n"
				f"USN: uuid:fake-router::{search_target}\r\n"
				"EXT:\r\n"
				"SERVER: Linux UPnP/1.1 FakeRouter/1.0\r\n"
				f"LOCATION: {self.location}\r\n"
				"\r\n"
			).encode(), address)


	def description(self):
		"""The router's description, laid out like real ones: the port forwarding service is two devices down, after services that don't forward ports."""

		return (
			"<?xml version=\"1.0\"?>\r\n"
			"<root xmlns=\"urn:schemas-upnp-org:device-1-0\"><specVersion><major>1</major><minor>0</minor></specVersion>"
			"<device><deviceType>urn:schemas-upnp-org:device:InternetGatewayDevice:1</deviceType><friendlyName>Fake router</friendlyName>"
			"<serviceList><service><serviceType>urn:schemas-upnp-org:service:Layer3Forwarding:1</serviceType><serviceId>urn:upnp-org:serviceId:L3Forwarding1</serviceId><controlURL>/ctl/L3F</controlURL><eventSubURL>/evt/L3F</eventSubURL><SCPDURL>/L3F.xml</SCPDURL></service></serviceList>"
			"<deviceList><device><deviceType>urn:schemas-upnp-org:device:WANDevice:1</deviceType>"
			"<serviceList><service><serviceType>urn:schemas-upnp-org:service:WANCommonInterfaceConfig:1</serviceType><serviceId>urn:upnp-org:serviceId:WANCommonIFC1</serviceId><controlURL>/ctl/CmnIfCfg</controlURL><eventSubURL>/evt/CmnIfCfg</eventSubURL><SCPDURL>/WANCfg.xml</SCPDURL></service></serviceList>"
			"<deviceList><device><deviceType>urn:schemas-upnp-org:device:WANConnectionDevice:1</deviceType>"
			f"<serviceList><service><serviceType>{self.service_type}</serviceType><serviceId>urn:upnp-org:serviceId:WANConn1</serviceId><controlURL>{self.control_url}</controlURL><eventSubURL>/evt/Conn</eventSubURL><SCPDURL>/WANConn.xml</SCPDURL></service></serviceList>"
			"</device></deviceList></device></deviceList></device></root>"
		)


	def answer(self, action, values, client):
		"""Does what a router does for a UPnP action. Returns the HTTP status and body of the answer."""

		with self.lock:

			self.requests.append((action, values, client))

			port = values.get("NewExternalPort")

			if action == "AddPortMapping":
				if self.refuse:
					return self.error(self.refuse, "Action not authorized")
				if self.permanent_only and values["NewLeaseDuration"] != "0":
					return self.error(725, "OnlyPermanentLeasesSupported")
				if self.forwarded_to or (self.refuse_again and port in self.forwardings):
					return self.error(718, "ConflictInMappingEntry")
				self.forwardings[port] = values
				return self.response(action)

			if action == "DeletePortMapping":
				if port not in self.forwardings:
					return self.error(714, "NoSuchEntryInArray")
				del self.forwardings[port]
				return self.response(action)

			if action == "GetSpecificPortMappingEntry":
				if self.forwarded_to:
					return self.response(action, NewInternalPort=port, NewInternalClient=self.forwarded_to, NewEnabled=1, NewPortMappingDescription="Another program", NewLeaseDuration=0)
				if port not in self.forwardings:
					return self.error(714, "NoSuchEntryInArray")
				forwarding = self.forwardings[port]
				return self.response(action, NewInternalPort=forwarding["NewInternalPort"], NewInternalClient=forwarding["NewInternalClient"], NewEnabled=1, NewPortMappingDescription=forwarding["NewPortMappingDescription"], NewLeaseDuration=forwarding["NewLeaseDuration"])

			if action == "GetExternalIPAddress":
				return self.response(action, NewExternalIPAddress=EXTERNAL_ADDRESS)

			return self.error(401, "Invalid Action")


	def response(self, action, **values):

		body = "".join(f"<{name}>{value}</{name}>" for name, value in values.items())
		return 200, SOAP_ENVELOPE.format(f"<u:{action}Response xmlns:u=\"{self.service_type}\">{body}</u:{action}Response>")


	def error(self, code, description):

		return 500, SOAP_ENVELOPE.format(
			"<s:Fault><faultcode>s:Client</faultcode><faultstring>UPnPError</faultstring><detail>"
			f"<UPnPError xmlns=\"urn:schemas-upnp-org:control-1-0\"><errorCode>{code}</errorCode><errorDescription>{description}</errorDescription></UPnPError>"
			"</detail></s:Fault>"
		)


class FakeRouterRequestHandler(http.server.BaseHTTPRequestHandler):
	"""Answers the server's requests for the fake router's description, and its UPnP actions."""


	def do_GET(self):

		router = self.server.router

		if self.path != "/rootDesc.xml":
			self.reply(404, "")
			return

		# A byte every half second, until the server stops waiting for it or the test ends
		if router.slow:
			data = router.description().encode()
			self.send_response(200)
			self.send_header("Content-Length", str(len(data)))
			self.end_headers()
			for byte in data:
				if not router.running:
					return
				try:
					self.wfile.write(bytes([byte]))
				except OSError:
					return
				time.sleep(0.5)
			return

		self.reply(200, router.description())


	def do_POST(self):

		router = self.server.router
		body = self.rfile.read(int(self.headers["Content-Length"]))

		# Like a real router, it only answers actions sent to its service's control URL, for its own type of service
		service_type, _, action = self.headers.get("SOAPAction", "").strip("\"").rpartition("#")
		request = ElementTree.fromstring(body).find(f".//{{{service_type}}}{action}")
		if self.path != "/ctl/Conn" or service_type != router.service_type or request is None:
			self.reply(*router.error(401, "Invalid Action"))
			return

		values = {value.tag: value.text or "" for value in request}
		self.reply(*router.answer(action, values, self.client_address[0]))


	def reply(self, status, body):

		data = body.encode()
		self.send_response(status)
		self.send_header("Content-Type", "text/xml; charset=\"utf-8\"")
		self.send_header("Content-Length", str(len(data)))
		self.end_headers()
		self.wfile.write(data)


	def log_message(self, format, *args):

		pass	# so the tests' output isn't cluttered with every request


class UPnPTestCase(harness.ServerTestCase):
	"""A server and a fake router, which each test starts with `start`."""

	new_server_for_each_test = True


	def setUp(self):

		pass	# each test starts its server with `start`, since the server needs the address of the test's router


	def start(self, upnp=True, constants=None, **router_options):
		"""Starts a fake router (see `FakeRouter` for `router_options`), and a server that sends UPnP discovery to it instead of the network. `constants` are other constants of the server to change, by name."""

		self.router = FakeRouter(**router_options)
		self.addCleanup(self.router.close)

		server_constants = {"SC4MP_UPNP_DISCOVERY_ADDRESS": self.router.discovery_address}
		server_constants.update(constants or {})

		self.server = harness.ServerProcess({"NETWORK": {"upnp": upnp}}, constants=server_constants)
		self.addCleanup(self.server.cleanup)
		self.server.start()


	def wait_for_request(self, action, timeout=20):
		"""Returns the first request for an action that the router received, waiting for it if it wasn't received yet."""

		request = harness.wait_for(lambda: self.router.find(action), timeout)
		self.assertIsNotNone(request, f"The router wasn't sent {action}. It was sent: {self.router.requests}")
		return request


	def upnp_warnings(self):

		return [line for line in self.server.log().splitlines() if "[WARNING]" in line and "UPnP" in line]


	def check_still_running(self):
		"""Checks that the server warned once that it couldn't forward the port, and that players can still join."""

		self.assertTrue(harness.wait_for(self.upnp_warnings), "The server didn't warn that it couldn't forward the port.")

		with self.server.connect("upnp-user") as s:
			self.assertTrue(s.token("upnp-user"))

		self.assertEqual(len(self.upnp_warnings()), 1)
		for problem in ("[ERROR]", "[FATAL]", "Traceback"):
			self.assertNotIn(problem, self.server.log())


class PortForwardingTest(UPnPTestCase):


	def test_forwarded_while_running(self):

		self.start()

		action, values, client = self.wait_for_request("AddPortMapping")

		# To this computer as the router sees it, for the server's port
		self.assertEqual(values["NewInternalClient"], client)
		self.assertEqual(values["NewExternalPort"], str(self.server.port))
		self.assertEqual(values["NewInternalPort"], str(self.server.port))
		self.assertEqual(values["NewProtocol"], "TCP")
		self.assertEqual(values["NewEnabled"], "1")
		self.assertTrue(self.router.is_forwarded(self.server.port))

		# Ending by itself, so one left by a server that was ended by force goes away
		self.assertGreater(int(values["NewLeaseDuration"]), 0)

		with self.server.connect() as s:
			s.ping()


	def test_removed_when_stopped(self):

		# What `--stop` (and `stop.bat`) asks a running server to do
		self.start()
		self.wait_for_request("AddPortMapping")

		self.server.request_stop()
		self.assertEqual(self.server.wait(), 0)

		action, values, client = self.wait_for_request("DeletePortMapping", timeout=0)
		self.assertEqual(values["NewExternalPort"], str(self.server.port))
		self.assertEqual(values["NewProtocol"], "TCP")
		self.assertFalse(self.router.is_forwarded(self.server.port))


	@unittest.skipIf(os.name == "nt", "Windows has no SIGTERM")
	def test_removed_on_sigterm(self):

		# eg. `docker stop`, or Ctrl+C, which stop the server the same way
		self.start()
		self.wait_for_request("AddPortMapping")

		self.server.process.send_signal(signal.SIGTERM)
		self.assertEqual(self.server.wait(), 0)

		self.assertFalse(self.router.is_forwarded(self.server.port))


	def test_forwarded_again_after_router_restart(self):

		# Routers forget their forwardings when they restart (the server renews it every half lease, so every second here)
		self.start(constants={"SC4MP_UPNP_LEASE": 2})
		self.wait_for_request("AddPortMapping")

		with self.router.lock:
			self.router.forwardings.clear()

		self.assertTrue(harness.wait_for(lambda: self.router.is_forwarded(self.server.port), timeout=10))


	def test_forwarded_by_hand(self):

		# The host may have forwarded the port to this computer in the router's settings too
		self.start(forwarded_to=harness.HOST)
		self.wait_for_request("GetSpecificPortMappingEntry")

		self.server.request_stop()
		self.assertEqual(self.server.wait(), 0)

		self.assertEqual(self.upnp_warnings(), [])
		self.assertIsNone(self.router.find("DeletePortMapping"))	# it isn't the server's to remove


class RouterDifferencesTest(UPnPTestCase):


	def test_ppp_connection(self):

		# DSL routers forward ports with a `WANPPPConnection` service instead of `WANIPConnection`
		self.start(service="WANPPPConnection")

		self.assertTrue(harness.wait_for(lambda: self.router.is_forwarded(self.server.port)), f"The port wasn't forwarded. The router was sent: {self.router.requests}")


	def test_permanent_forwardings_only(self):

		# Some routers refuse a forwarding that ends after a while
		self.start(permanent_only=True)

		self.assertTrue(harness.wait_for(lambda: self.router.is_forwarded(self.server.port)), f"The port wasn't forwarded. The router was sent: {self.router.requests}")
		self.assertEqual(self.router.forwardings[str(self.server.port)]["NewLeaseDuration"], "0")


	def test_refuses_to_forward_again(self):

		# Some routers refuse to forward a port again to the same computer, which the server does to renew the forwarding (every second here)
		self.start(refuse_again=True, constants={"SC4MP_UPNP_LEASE": 2})
		self.assertTrue(harness.wait_for(lambda: self.router.count("GetSpecificPortMappingEntry") >= 2), f"The server didn't renew the forwarding twice. The router was sent: {self.router.requests}")

		self.server.request_stop()
		self.assertEqual(self.server.wait(), 0)

		self.assertEqual(self.upnp_warnings(), [])
		self.assertFalse(self.router.is_forwarded(self.server.port))	# it's still the server's forwarding, so it's removed


class UPnPFailureTest(UPnPTestCase):


	def test_no_router(self):

		# Many home networks have no router with UPnP, or it's turned off
		self.start(answer_discovery=False, constants={"SC4MP_UPNP_TIMEOUT": 1})

		self.assertTrue(harness.wait_for(lambda: self.router.searches), "The server didn't look for a router.")
		self.check_still_running()


	def test_forwarding_refused(self):

		# The server tries again every second here, which mustn't log the warning again each time
		self.start(refuse=606, constants={"SC4MP_UPNP_LEASE": 2})

		self.assertTrue(harness.wait_for(lambda: self.router.count("AddPortMapping") >= 4), "The server didn't try to forward the port twice.")
		self.check_still_running()


	def test_forwarded_to_another_computer(self):

		self.start(forwarded_to="192.168.1.23")

		self.wait_for_request("GetSpecificPortMappingEntry")
		self.check_still_running()

		# Removing the other computer's forwarding when the server stops would break whatever uses it
		self.server.request_stop()
		self.assertEqual(self.server.wait(), 0)
		self.assertIsNone(self.router.find("DeletePortMapping"))


	def test_description_on_another_host(self):

		# Any device on the network can answer discovery, and mustn't be able to make the server send requests to another address (eg. to programs on the host's computer)
		self.start(location_host="localhost", constants={"SC4MP_UPNP_TIMEOUT": 1})

		self.check_still_running()
		self.assertEqual(self.router.requests, [])


	def test_broken_control_url(self):

		# An address in a description that can't be read mustn't end the UPnP thread, which would stop the server looking for the router again (every second here)
		self.start(control_url="http://[", constants={"SC4MP_UPNP_LEASE": 2})

		self.assertTrue(harness.wait_for(lambda: len(self.router.searches) >= 4), "The server didn't look for a router again.")
		self.check_still_running()


	def test_stops_while_router_answers_slowly(self):

		# A device that answers discovery and then sends its description slowly mustn't keep the server from stopping (eg. to install an update)
		self.start(slow=True, constants={"SC4MP_UPNP_TIMEOUT": 1})
		time.sleep(1)	# so the server is reading the description

		self.server.request_stop()
		self.assertEqual(self.server.wait(), 0)


class UPnPOffTest(UPnPTestCase):


	def test_nothing_sent(self):

		# Hosts who haven't turned UPnP on don't have their router changed
		self.start(upnp=False)

		time.sleep(1)	# the server would have looked for the router right after it started

		with self.server.connect() as s:
			s.ping()

		self.assertEqual(self.router.searches, [])
		self.assertEqual(self.router.requests, [])


if __name__ == "__main__":
	unittest.main()
