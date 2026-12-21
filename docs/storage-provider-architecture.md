# Storage provider architecture

## Goal

The snapshot engine must not know whether bytes are stored in Dropbox, Yandex
Disk, a local cloud-client folder, or a future self-hosted service. Provider
adapters own authentication, object addressing, transport, remote revisions, and
write coordination. Snapshot encryption, payload validation, merge logic,
recovery copies, and local checkpoints remain provider-independent.

## Contract

The first provider contract lives in `backend/lifegraph/storage/`.

Every adapter implements:

- `stat(key)`: observe the current remote revision, size, and optional hash.
- `download(key, destination)`: download one complete object and report the
  revision observed before and after transfer.
- `publish(key, source, expected_revision)`: create only when the expected
  revision is `None`, or replace only the observed revision otherwise.
- `close()`: release local adapter resources.

The `StorageMetadata.revision` value is opaque to the snapshot engine. It must
be passed back unchanged to `publish`. A stale revision must raise
`StorageConflict`; it must never become an unconditional overwrite.

## Providers and guarantees

| Provider | Concurrency mechanism | Multi-device guarantee |
|---|---|---|
| Dropbox API | Server-side revision-conditional upload (`WriteMode.Update`) and create-only (`WriteMode.Add`) | Native compare-and-swap |
| Yandex Disk REST | A create-only sibling lock object, followed by a revision check and replacement while the lock is held | Cooperative among LifeGraph clients; stale locks fail closed |
| Local cloud-client folder | Local SHA-256 check and atomic local replace | Sequential use only; no distributed guarantee |

### Dropbox API

The adapter uses the Dropbox files API directly and uses the server revision
returned by metadata/download operations as the update condition. It does not
depend on the Dropbox desktop client. An access token is supplied to the
adapter at construction time; token issuance, refresh-token storage, and the
interactive account-connection UI are separate integration work.

### Yandex Disk

The public Disk REST API exposes the resource `revision` and an upload option
`overwrite=false`, but the adapter does not assume a server-side
revision-conditional replacement. It first creates missing parent folders
idempotently, then creates a fixed sibling lock object using create-only upload,
reads the current resource revision while holding that lock, and only then
uploads the replacement. All LifeGraph clients must respect the same lock path.

The adapter waits until the uploaded resource is visible with the exact expected
size and SHA-256 before releasing the lock. If the upload response is lost, the
server reports an uncertain result, or the exact bytes cannot be confirmed, the
lock is deliberately left in place. A later client fails closed instead of
guessing whether the previous upload committed. A manually confirmed orphan lock
can be inspected and removed with `provider-settings.bat unlock`; the command
shows the owner/device/time and requires both PCs to be stopped plus exact entry
of the lock owner ID. There is no age-based auto-unlock.

A lock is not automatically expired or removed based on age. If a process
crashes, the next client stops and reports the lock. An operator must first
confirm that no other LifeGraph session is publishing, inspect the lock owner,
and then explicitly remove the abandoned lock. This avoids two clients deciding
simultaneously that a slow or disconnected writer is dead.

The lock protects cooperating LifeGraph clients. It does not prevent a user or
unrelated application from changing the same Yandex Disk object outside this
protocol. The adapter verifies revision and checksum before accepting a result.

### Local folder

The local-folder adapter exists only to preserve the legacy desktop-client
workflow and to support tests. A local `os.replace()` is atomic on that
machine, but does not provide a server-side compare-and-swap across computers.
Its capability declaration therefore rejects any caller that requires a
multi-device-safe provider.

## Security

- Snapshot encryption remains in the LifeGraph synchronization engine. Providers
  receive encrypted snapshot bytes only.
- Access tokens are held in adapter memory and are never included in status
  messages or exception text.
- OAuth access/refresh tokens and optional app secrets are stored per provider
  in separate DPAPI CurrentUser-protected blobs named
  `storage-credentials-<provider>.bin`. Those files are ignored by Git and
  must not be copied between Windows user profiles or PCs.
- The token manager refreshes short-lived access tokens before use. Yandex
  refresh-token rotation is persisted before the new access token is returned.
- The provider interface does not accept a plaintext database as a cloud
  payload; callers pass the encrypted snapshot artifact.
- Downloaded objects are still required to pass the existing authenticated
  metadata, payload checksum, SQLite integrity, and shared-database validation
  before the local database may be replaced.

## Migration status

The provider-backed exchange boundary is now implemented in
`single_sync.exchange_with_provider` and exposed internally as
`cloud_sync.synchronize_with_provider`.

Each provider keeps an independent local checkpoint file
`snapshot-sync-state-<provider-id>.json` and matching
`snapshot-sync-base-<provider-id>/` directory. These are never shared with the
legacy desktop-client checkpoint `snapshot-sync-state.json` or with another
provider. Switching providers therefore cannot accidentally make one server's
revision ID look like an ancestor on another server.

For each exchange the orchestration layer:

1. Reads the provider's opaque server revision.
2. Downloads the authenticated encrypted snapshot into a disposable local stage.
3. Runs the existing snapshot validation and three-way merge engine.
4. Publishes with the revision observed before the exchange as the write precondition.
5. Reads the object back and verifies both the exact server revision and byte-for-byte
   equality with the staged encrypted artifact.
6. Advances the local baseline only after those checks succeed.

A stale revision, failed publication, or failed read-back leaves the previous
local baseline untouched. The provider instance and its credentials remain
owned by the caller; access tokens are not persisted by this layer.

The existing `start-sync.bat`, `run.py`, and Dropbox-folder launcher are
intentionally unchanged. Existing installations therefore continue using
their current configuration and encrypted snapshot. The new API is tested with
an in-memory revision-CAS provider, while the actual adapters have independent
HTTP-contract tests.

PKCE authorization URL and code-exchange helpers are implemented for Dropbox
and Yandex Disk. They validate OAuth state, require an offline refresh token,
and store it only after successful code exchange. The protected credential
vault and refresh-token manager are implemented; adapters accept a token
supplier so an expired access token can be refreshed transparently.

The PKCE helpers build provider-specific authorization URLs and exchange
authorization codes. When a registered redirect URI is used, the callback URL
and OAuth `state` are validated. Dropbox also supports manual one-time-code
entry with no redirect URI: the request omits both `redirect_uri` and
`state`, while the local PKCE verifier still binds the code exchange to the
authorization request. Yandex API-access apps use the verification-code
redirect URI specified by their app registration. The interactive local
callback listener, app-registration UX, and provider-selection UI are still
outstanding. Real Dropbox API authorization and encrypted snapshot exchange
have been tested manually outside CI; CI does not connect to real accounts.

A storage migration between providers must be an explicit copy-and-verify
operation: read and authenticate the source snapshot, write it create-only to
the destination, read it back, verify identical encrypted bytes and metadata,
and only then allow the device to switch providers. It must never merge or
reinitialize a LifeGraph history implicitly.


## OAuth application setup references

- Dropbox clients use Authorization Code + PKCE with
  `token_access_type=offline`. The app needs `files.content.read`,
  `files.content.write`, and `files.metadata.read` scopes. Register the exact
  redirect URI in the Dropbox Developer Console when using callback mode.
  Leave it blank to use manual one-time-code entry. For App Folder access,
  leave the adapter root empty so object keys remain relative to the app folder.
  See https://docs.dropboxapi.com/dropbox-api/docs/oauth and
  https://docs.dropboxapi.com/dropbox-api/docs/get-started/authorization.
- Yandex Disk connections use an API-access OAuth app, the Disk read/write
  permissions, PKCE, and the verification-code redirect URI registered for the
  app (currently `https://oauth.yandex.ru/verification_code`).
  See https://www.yandex.com/dev/id/doc/en/register-api and
  https://www.yandex.com/dev/id/doc/en/codes/code-url.
- Each Windows PC stores its own OAuth tokens under the current Windows user.
  The encrypted credential blob is not intended to be copied to another PC;
  each device authorizes separately against the same LifeGraph cloud object.
