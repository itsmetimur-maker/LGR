# LifeGraph incremental sync v2 — development protocol

This implementation is developed separately from the local-only workbench.
Do not point it at the production Dropbox folder until isolated two-device
tests and a real-data copy rehearsal have been completed.

## Data boundary

Only the explicitly classified shared tables in
`lifegraph/incremental_schema.py` are represented in the encrypted cloud log.
The following remain local to each computer: AI conversations, summaries,
embeddings, suggestions, queued prompts, books, source metadata, extracted
chunks, and the local sync journal/receipts.

Unknown tables, unkeyed shared tables, BLOB columns in shared tables, and
foreign keys crossing the shared/local boundary stop synchronization.

## File format

The cloud folder contains one fixed file, `lifegraph.lgrsync`. It starts with
an encrypted SQLite shared checkpoint and then stores authenticated append-only
frames. Frames are compressed and encrypted with AES-256-GCM; the key is derived
from the shared password using scrypt. Every frame is chained to the preceding
frame and verified before it is accepted.

The protocol does not assume Dropbox provides compare-and-swap or a distributed
lock. Devices must exchange sequentially: one device completes its upload and
Dropbox finishes delivering the file before another device exchanges. Any
conflicting Dropbox copy causes the CLI to stop.

## Current CLI

From the repository root, using the project's Python environment:

```powershell
$env:PYTHONPATH = Join-Path (Get-Location) 'backend'
.\.venv\Scripts\python.exe backend\sync_v2.py init --folder 'D:\Dropbox\LifeGraph-Sync'
.\.venv\Scripts\python.exe backend\sync_v2.py exchange --folder 'D:\Dropbox\LifeGraph-Sync'
.\.venv\Scripts\python.exe backend\sync_v2.py status --folder 'D:\Dropbox\LifeGraph-Sync'
```

The first command is run only once, on the primary computer, against a new
empty test folder. The same password is entered on each computer. The second
computer must have the same shared application state as the initial checkpoint
for first registration. Its personal AI library is not compared or transferred.

Run `exchange` on one computer at a time. Do not start the second computer's
exchange until Dropbox has fully uploaded and downloaded the fixed file.

After all registered devices have acknowledged the current vector, `compact`
may create a new checkpoint. The other computer then runs `adopt` to accept
that checkpoint only if its local acknowledgement and shared fingerprint prove
it had already received the exact state.

## Safety behavior

- Existing cloud files are never overwritten by `init`.
- Incoming events are applied to a disposable SQLite copy first.
- The live database is changed only after the staging database, event receipts,
  foreign keys, integrity, and cloud-file hash have been checked.
- The local AI library and local protocol tables are retained during receive.
- A row conflict blocks the entire receive and is recorded locally for review.
- ACK is refused while the local database contains unpublished shared changes.
- Compaction is blocked until every active device has acknowledged the complete
  event vector.
- Device retirement requires explicit confirmation and a complete ACK.
- A database copied without its per-installation identity file receives a new
  identity only when it has no published/applied sync history. Existing history
  is never silently reassigned.

## Not yet ready for production

The current branch is a development implementation. It still requires
Windows/Linux execution of the complete test suite, failure-injection tests,
a migration/recovery rehearsal on copies of both computers' real data, and
verification of the actual Dropbox client behavior. Do not migrate or clean up
any existing Dropbox snapshots yet.
