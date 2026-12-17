"""Provider-independent cloud storage adapters for LifeGraph.

The active snapshot protocol is migrated to these adapters in a later step.
Importing this package has no network or credential side effects.
"""
from .base import (
    ProviderCapabilities,
    StorageConflict,
    StorageError,
    StorageLocked,
    StorageMetadata,
    StorageProvider,
    StorageUnavailable,
)
from .dropbox import DropboxApiStorage
from .credentials import CredentialVault, OAuthTokenManager
from .oauth import AuthorizationRequest, build_authorization_request, exchange_authorization_code, parse_authorization_response
from .local_folder import LocalFolderStorage
from .profile import ProviderProfile, build_profile, load_profile, save_profile
from .factory import create_storage_provider
from .yandex_disk import YandexDiskStorage

__all__ = [
    "ProviderCapabilities",
    "StorageConflict",
    "StorageError",
    "StorageLocked",
    "StorageMetadata",
    "StorageProvider",
    "StorageUnavailable",
    "DropboxApiStorage",
    "LocalFolderStorage",
    "YandexDiskStorage",
    "CredentialVault",
    "OAuthTokenManager",
    "AuthorizationRequest",
    "build_authorization_request",
    "exchange_authorization_code",
    "parse_authorization_response",
    "ProviderProfile",
    "build_profile",
    "load_profile",
    "save_profile",
    "create_storage_provider",
]
