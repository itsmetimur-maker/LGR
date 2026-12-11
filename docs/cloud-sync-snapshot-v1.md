# LGR encrypted snapshot synchronization v1

## Scope

The active cloud exchange uses full encrypted SQLite snapshots and a three-way merge.
It does not replay the former per-device event journal. The old root-level
`lifegraph.lgrsync`, `lifegraph.lgrsync.seg-*`, and the old local
`cloud-sync-state.json` are legacy data and are not modified by this protocol.

New protocol files live only in:

```text
<configured Dropbox folder>/lifegraph-snapshots-v1/
```

This separation is intentional. The new client must never interpret an old
incremental journal as a snapshot or try to compact, migrate, or delete it.

## Publication and conflict safety

Each publication is a new encrypted file named by a random 128-bit version ID.
Its authenticated metadata contains the parent version ID, the shared database
fingerprint, the schema version, and a checksum of the encrypted payload.

Published files are immutable. The client creates a new file without replacing
an existing file. A stale or concurrent writer can therefore create a second
child of the same parent, but cannot overwrite the other child. The next exchange
detects multiple heads and stops without modifying either branch or the local
database.

A missing parent is treated as an incomplete Dropbox transfer. The exchange stops
until the full history has arrived. It never interprets a partial history as the
latest complete version.

When one computer has advanced the history and the other has independent local
changes, the client uses the verified common base for a three-way merge.
Independent record changes can be combined. Conflicting edits to the same record,
settings, or unsupported shared tables stop the exchange and preserve both
databases.

## Device-local data

The cloud projection excludes the local AI library, its derived indexes, local
suggestions/messages/queues, the audit log, and incremental-journal tables.
Receiving a snapshot restores the receiving computer's own local-only tables.
The local Overview layout is retained per computer.

## Operating procedure

1. Close LifeGraph on the computer that is about to exchange data.
2. Run `start-sync.bat` or `sync.bat`.
3. Wait until Dropbox has finished uploading or downloading the complete contents
   of `lifegraph-snapshots-v1` before switching to the other computer.
4. If the client reports an incomplete history or parallel branches, stop.
   Do not delete, rename, or manually select snapshot files. Keep both local
   databases and the complete cloud folder for diagnosis.

The protocol does not claim that a local write is a Dropbox delivery receipt.
The user must wait for the cloud client to finish transferring the version files.

## First initialization and recovery

Initialize the new history only from a local database that has already been
reconciled and backed up. The new history starts independently; it does not
automatically import or merge the old incremental event journal.

The `adopt` command is destructive to the live local shared data, but it creates
a verified local recovery copy before accepting the cloud snapshot. Use it only
after confirming that the cloud history is authoritative.

No automatic compaction or deletion of historical snapshots is performed.
History cleanup requires a separate protocol that can prove every active device
has safely accepted the retained checkpoint.
