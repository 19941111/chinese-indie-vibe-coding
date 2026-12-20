import unittest

from bot.web import fetch, is_public_host


class PublicHostTest(unittest.TestCase):
    def test_blocks_private_loopback_linklocal_cgnat_multicast(self):
        for ip in ("10.0.0.1", "127.0.0.1", "169.254.169.254", "100.64.0.1", "224.0.0.1", "192.168.1.1"):
            self.assertFalse(is_public_host(ip), ip)

    def test_allows_public_ip(self):
        self.assertTrue(is_public_host("8.8.8.8"))

    def test_malformed_hosts_do_not_raise(self):
        for host in ("a..b", "a" * 70 + ".com", ""):
            self.assertIn(is_public_host(host), (True, False))


class FetchRobustnessTest(unittest.TestCase):
    def test_malformed_urls_return_failure_instead_of_raising(self):
        for url in ("http://a..b/", "http://[abc/", "http://" + "a" * 70 + ".com/"):
            self.assertFalse(fetch(url, attempts=1).ok, url)


if __name__ == "__main__":
    unittest.main()
