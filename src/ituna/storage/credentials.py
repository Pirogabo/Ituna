from __future__ import annotations

import keyring
from keyring.errors import KeyringError


class CredentialStoreError(Exception):
    """The desktop keyring could not securely store or retrieve a token."""


class KeyringCredentialStore:
    service_name = "ituna"

    def store_access_token(self, server_id: str, user_id: str, token: str) -> None:
        try:
            keyring.set_password(self.service_name, self._account(server_id, user_id), token)
        except KeyringError as error:
            raise CredentialStoreError("The desktop keyring could not save the token") from error

    def access_token(self, server_id: str, user_id: str) -> str | None:
        try:
            return keyring.get_password(self.service_name, self._account(server_id, user_id))
        except KeyringError as error:
            raise CredentialStoreError(
                "The desktop keyring could not retrieve the token"
            ) from error

    def delete_access_token(self, server_id: str, user_id: str) -> None:
        try:
            keyring.delete_password(
                self.service_name, self._account(server_id, user_id)
            )
        except KeyringError as error:
            raise CredentialStoreError(
                "The desktop keyring could not delete the token"
            ) from error

    @staticmethod
    def _account(server_id: str, user_id: str) -> str:
        if not server_id or not user_id:
            raise ValueError("Server and user IDs are required")
        return f"{server_id}:{user_id}"

