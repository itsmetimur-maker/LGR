# LGR encrypted single-snapshot synchronization v1

## Scope

The active cloud exchange uses one encrypted SQLite snapshot and a three-way merge.
It does not replay the former per-device event journal. The old root-level
`lifegraph.lgrsync`, `lifegraph.lgrsync.seg-*`, and the old local
`cloud-sync-state.json` are legacy data and are not modified by this protocol.

The new protocol uses a dedicated folder containing one persistent canonical file:

```text
<configured Dropbox folder>/lifegraph-snapshots-v1/lifegraph.lgrsync
```

No UUID-named version files are accumulated. A short-lived temporary sibling is
created only while writing a replacement and is removed after the atomic rename.

## Atomic replacement

Each new version contains authenticated metadata with a random version ID,
the shared database fingerprint, schema version, payload checksum, and a
bounded list of authenticated ancestor IDs and hashes.

The program creates the complete encrypted payload, writes and flushes a temporary
file beside the canonical file, and then atomically replaces
`lifegraph.lgrsync`. The previous permanent file is replaced, not retained as
another LGR-managed cloud file. The temporary file is cleaned up.

A local digest check prevents publishing after the canonical file has changed
since it was read. This is a stale-read guard on one machine, not a distributed
lock or an atomic compare-and-swap across Dropbox clients.

## Dropbox concurrency requirement

The configured Dropbox folder is an asynchronous file transport. It does not
provide this application with a distributed lock or conditional atomic write.
Therefore devices must exchange sequentially:

1. Finish the LifeGraph session and publish from one PC.
2. Wait until Dropbox has fully uploaded the canonical `lifegraph.lgrsync`.
3. Only then start the next PC and let it download/merge/publish.
4. Wait for its upload before switching back.

Do not run synchronization simultaneously on two PCs. A provider-generated
conflict copy with different content is detected and stops the exchange; the
program does not select a winner or delete the conflict copy. Partial or damaged
files fail authentication or checksum/database validation before they can replace
the local database.

## Three-way merge

When one computer has advanced the shared snapshot and the other has independent
local changes, the client uses the verified common base for a three-way merge.
Independent record changes can be combined. Conflicting edits to the same record,
settings, or unsupported shared tables stop the exchange and preserve the local
database and current cloud file.

## Device-local data

The cloud projection excludes the local AI library, its derived indexes, local
suggestions/messages/queues, the audit log, and incremental-journal tables.
Receiving a snapshot restores the receiving device's own local-only tables.
The local Overview layout is retained per computer.

## First initialization and recovery

Initialize the new history only from a local database that has already been
reconciled and backed up. The new history starts independently; it does not
automatically import or merge the old incremental event journal.

The `adopt` command replaces the local shared data with the cloud version, but
creates a verified local recovery copy before accepting the snapshot. Use it
only after confirming that the cloud history is authoritative.

LGR maintains only the current canonical cloud file. It does not accumulate a
cloud archive of every publication. Use the cloud provider's own file version
history if older provider-side versions need to be restored.
