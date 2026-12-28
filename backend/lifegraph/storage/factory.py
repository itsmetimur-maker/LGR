"""Construct the Dropbox API adapter from a validated local profile."""
from __future__ import annotations

from .base import StorageProvider, StorageError
from .credentials import CredentialVault, OAuthTokenManager
from .dropbox import DropboxApiStorage
from .profile import ProviderProfile


def create_storage_provider(
    profile: ProviderProfile,
    vault: CredentialVault,
    *,
    transport=None,
) -> tuple[StorageProvider, OAuthTokenManager]:
    """Build a Dropbox adapter and lazy token supplier without network calls."""
    if profile.provider_id != "dropbox-api":
        raise StorageError("Неизвестный провайдер облачного хранилища.")
    tokens = OAuthTokenManager(profile.provider_id, vault, transport=transport)
    provider = DropboxApiStorage(
        tokens.get_access_token,
        root=profile.root,
        transport=transport,
    )
    return provider, tokens
