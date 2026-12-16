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
revision-conditional replacement. To update the canonical snapshot, it creates
a fixed sibling lock object using create-only upload, reads the current
resource revision while holding that lock, and only then uploads the replacement.
All LifeGraph clients must respect the same lock path.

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
- The provider adapters are intentionally content-agnostic: they transport
  bytes and never decrypt them. The synchronization orchestration layer must
  pass only the already encrypted snapshot artifact.
- Downloaded objects are still required to pass the existing authenticated
  metadata, payload checksum, SQLite integrity, and shared-database validation
  before the local database may be replaced.

## Migration status

This commit introduces the provider contract and independently tested
transport adapters. It does not change `start-sync.bat`, `run.py`, or the
current Dropbox-folder synchronization path. Existing installations therefore
continue using their current configuration and encrypted snapshot unchanged.

The next migration stage must move `single_sync.exchange` to a provider-backed
transaction boundary. In particular, the local baseline must only advance
after the provider confirms the remote publish; a failed upload must leave the
previous baseline intact. Only after that stage is tested should the UI expose
provider selection and OAuth connection flows.

A storage migration between providers must be an explicit copy-and-verify
operation: read and authenticate the source snapshot, write it create-only to
the destination, read it back, verify identical encrypted bytes and metadata,
and only then allow the device to switch providers. It must never merge or
reinitialize a LifeGraph history implicitly.
