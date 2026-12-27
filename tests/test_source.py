import unittest
import urllib.error
from unittest import mock

from wikisync.source import FETCH_TIMEOUT, fetch_tarball


class Response:
    def __init__(self, data):
        self.data = data

    def read(self, size):
        return self.data[:size]

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class FetchTarballTests(unittest.TestCase):
    def urlopen(self, **behaviour):
        patcher = mock.patch("wikisync.source.urllib.request.urlopen", **behaviour)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def test_url_headers_and_timeout(self):
        opened = self.urlopen(return_value=Response(b"daten"))
        self.assertEqual(fetch_tarball("pkr-lab", "docs", "main", "geheim"), b"daten")
        request = opened.call_args.args[0]
        self.assertEqual(request.full_url, "https://api.github.com/repos/pkr-lab/docs/tarball/main")
        self.assertEqual(request.get_header("Authorization"), "Bearer geheim")
        self.assertEqual(request.get_header("Accept"), "application/vnd.github+json")
        self.assertEqual(request.get_header("X-github-api-version"), "2022-11-28")
        self.assertEqual(opened.call_args.kwargs["timeout"], FETCH_TIMEOUT)

    def test_no_authorization_without_token(self):
        opened = self.urlopen(return_value=Response(b""))
        fetch_tarball("o", "r", "b", "")
        self.assertIsNone(opened.call_args.args[0].get_header("Authorization"))

    def test_size_limit(self):
        with mock.patch("wikisync.source.MAX_BYTES", 4):
            self.urlopen(return_value=Response(b"1234"))
            self.assertEqual(fetch_tarball("o", "r", "b", ""), b"1234")
            self.urlopen(return_value=Response(b"12345"))
            with self.assertRaisesRegex(ValueError, "größer als erlaubt"):
                fetch_tarball("o", "r", "b", "")

    def test_network_errors_propagate(self):
        self.urlopen(side_effect=urllib.error.URLError("weg"))
        with self.assertRaises(OSError):
            fetch_tarball("o", "r", "b", "")


if __name__ == "__main__":
    unittest.main()
