import unittest
from unittest.mock import patch

from keyring.errors import KeyringError

from ituna.storage.credentials import CredentialStoreError, KeyringCredentialStore


class KeyringCredentialStoreTests(unittest.TestCase):
    @patch("ituna.storage.credentials.keyring.set_password")
    def test_saves_token_using_server_and_user_ids(self, set_password) -> None:
        KeyringCredentialStore().store_access_token("server-1", "user-2", "secret-token")

        set_password.assert_called_once_with("ituna", "server-1:user-2", "secret-token")

    @patch("ituna.storage.credentials.keyring.get_password", return_value="secret-token")
    def test_loads_token_from_keyring(self, get_password) -> None:
        token = KeyringCredentialStore().access_token("server-1", "user-2")

        self.assertEqual(token, "secret-token")
        get_password.assert_called_once_with("ituna", "server-1:user-2")

    @patch(
        "ituna.storage.credentials.keyring.set_password",
        side_effect=KeyringError("backend unavailable"),
    )
    def test_reports_keyring_failure_without_plain_text_fallback(self, _set_password) -> None:
        with self.assertRaises(CredentialStoreError):
            KeyringCredentialStore().store_access_token(
                "server-1", "user-2", "secret-token"
            )


if __name__ == "__main__":
    unittest.main()

