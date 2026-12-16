"""Construct cloud storage adapters from a validated local provider profile."""
from __future__ import annotations

from .base import StorageError, StorageProvider
from .credentials import CredentialVault, OAuthTokenManager
from .dropbox import DropboxApiStorage
from .profile import ProviderProfile
from .yandex_disk import YandexDiskStorage


def create_storage_provider(
    profile: ProviderProfile,
    vault: CredentialVault,
    *,
    transport=None,
) -> tuple[StorageProvider, OAuthTokenManager]:
    """Build a provider and token supplier without performing network requests."""
    tokens = OAuthTokenManager(
        profile.provider_id,
        vault,
        transport=transport,
    )
    if profile.provider_id == "dropbox-api":
        provider = DropboxApiStorage(
            tokens.get_access_token,
            root=profile.root,
            transport=transport,
        )
    elif profile.provider_id == "yandex-disk":
        provider = YandexDiskStorage(
            tokens.get_access_token,
            root=profile.root,
            device_name=profile.device_name,
            transport=transport,
        )
    else:
        raise StorageError("Неизвестный провайдер облачного хранилища.")
    return provider, tokens
