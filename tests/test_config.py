import os
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("DJJ_DATA", tempfile.mkdtemp(prefix="djj-config-test-"))

from api.config import _is_placeholder_secret, _runtime_secret


class RuntimeSecretTests(unittest.TestCase):
    def test_custom_secret_is_unchanged(self):
        self.assertEqual(_runtime_secret("my-fixed-secret"), "my-fixed-secret")

    def test_default_secret_is_replaced(self):
        with patch("api.config.secrets.token_urlsafe", return_value="generated-secret"), patch("api.config._GENERATED_SECRET", ""):
            self.assertEqual(_runtime_secret("change-me-to-random-string"), "generated-secret")
            self.assertEqual(_runtime_secret("change-me-to-random-string"), "generated-secret")

    def test_empty_secret_is_replaced(self):
        with patch("api.config.secrets.token_urlsafe", return_value="generated-secret"), patch("api.config._GENERATED_SECRET", ""):
            self.assertEqual(_runtime_secret(""), "generated-secret")

    def test_placeholder_detection_keeps_admin_disabled(self):
        self.assertTrue(_is_placeholder_secret("change-me-to-random-string"))
        self.assertTrue(_is_placeholder_secret(""))
        self.assertFalse(_is_placeholder_secret("my-fixed-secret"))


if __name__ == "__main__":
    unittest.main()
