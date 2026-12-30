import socket
import struct
import unittest
import urllib.error
import urllib.request

from elsewhere.network import ProxyAirgap, dns_question, hosts_in, is_foreign
from elsewhere.sandbox import Sandbox


def query(name: str) -> bytes:
    labels = b"".join(bytes([len(label)]) + label.encode() for label in name.split("."))
    return struct.pack("!HHHHHH", 7, 0x0100, 1, 0, 0, 0) + labels + b"\0" + struct.pack("!HH", 1, 1)


class NamesTest(unittest.TestCase):
    def test_reads_dns_questions(self):
        packet = query("API.Example.com")
        self.assertEqual(dns_question(packet), ("api.example.com", len(packet)))

    def test_survives_broken_packets(self):
        for packet in (b"", b"\0" * 5, query("example.com")[:15]):
            dns_question(packet)

    def test_knows_which_names_are_local(self):
        self.assertTrue(is_foreign("example.com"))
        for name in ("localhost", "app.localhost", socket.gethostname(), "1.0.0.127.in-addr.arpa"):
            self.assertFalse(is_foreign(name), name)

    def test_finds_hosts_in_error_messages(self):
        messages = {
            "Error: getaddrinfo ENOTFOUND api.example.com": "api.example.com",
            "curl: (6) Could not resolve host: example.com": "example.com",
            "Failed to resolve 'pypi.org' ([Errno -3] Temporary failure": "pypi.org",
            "HTTPSConnectionPool(host='example.com', port=443)": "example.com",
            "dial tcp: lookup proxy.example.org on 10.0.0.2:53: no such host": "proxy.example.org",
        }
        for message, host in messages.items():
            self.assertEqual(hosts_in(message), [host])
        self.assertEqual(hosts_in("getaddrinfo ENOTFOUND localhost"), [])


class ProxyAirgapTest(unittest.TestCase):
    def test_refuses_and_remembers(self):
        box = Sandbox({}, None)
        airgap = ProxyAirgap({})
        airgap.attach(box)
        try:
            handler = urllib.request.ProxyHandler({"http": box.env["http_proxy"]})
            with self.assertRaises(urllib.error.HTTPError) as refusal:
                urllib.request.build_opener(handler).open("http://example.com/some/page")
            refusal.exception.close()
        finally:
            airgap.close()
        self.assertEqual(airgap.hosts, ["example.com"])
        self.assertIn("localhost", box.env["NO_PROXY"])
