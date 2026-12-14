import unittest

from app.rate_limit import RequestWindow


class WindowTests(unittest.TestCase):
    def test_clients_and_expiry(self):
        now = 0
        window = RequestWindow(clock=lambda: now)
        self.assertTrue(window.allow("a"))
        now = 1
        for _ in range(19):
            self.assertTrue(window.allow("a"))
        self.assertFalse(window.allow("a"))
        self.assertTrue(window.allow("b"))
        now = 60
        self.assertTrue(window.allow("a"))
        self.assertFalse(window.allow("a"))
        now = 121
        self.assertTrue(window.allow("c"))
        self.assertEqual(list(window._clients), ["c"])
