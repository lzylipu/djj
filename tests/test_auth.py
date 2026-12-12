import time
import unittest
from unittest.mock import patch

from api import auth


class TestAuthTokens(unittest.TestCase):
    def setUp(self):
        auth._token_map.clear()
        auth._path_map.clear()
        auth._remote_map.clear()
        auth._token_expire.clear()

    def test_local_token_register_resolve_and_expire(self):
        t0 = 1_700_000_000.0
        with patch.object(auth, "_now", return_value=t0):
            tok = auth.register_file("/media/a.mp4")
            self.assertEqual(auth.resolve_token(tok), "/media/a.mp4")
            self.assertFalse(auth.is_remote_token(tok))

        # Before TTL expires, resolve touches and keeps token alive
        with patch.object(auth, "_now", return_value=t0 + auth.TOKEN_TTL - 10):
            self.assertEqual(auth.resolve_token(tok), "/media/a.mp4")

        # After TTL expires without touch, resolve returns None and drops token
        with patch.object(auth, "_now", return_value=t0 + 2 * auth.TOKEN_TTL + 10):
            self.assertIsNone(auth.resolve_token(tok))
            self.assertNotIn(tok, auth._token_map)
            self.assertNotIn("/media/a.mp4", auth._path_map)

    def test_remote_token_register_info_and_expire(self):
        t0 = 1_700_000_000.0
        with patch.object(auth, "_now", return_value=t0):
            tok = auth.register_remote("https://example.com/v.m3u8", name="demo", is_m3u8=True)
            self.assertTrue(tok.startswith("r_"))
            self.assertTrue(auth.is_remote_token(tok))
            info = auth.get_remote_info(tok)
            self.assertIsNotNone(info)
            self.assertEqual(info["url"], "https://example.com/v.m3u8")
            self.assertTrue(info["is_m3u8"])

        with patch.object(auth, "_now", return_value=t0 + auth.TOKEN_TTL + 5):
            self.assertFalse(auth.is_remote_token(tok))
            self.assertIsNone(auth.get_remote_info(tok))


if __name__ == "__main__":
    unittest.main()
