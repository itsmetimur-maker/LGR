# LifeGraph JSON data-exchange format

## Purpose

The JSON exchange file is a portable application-data contract. It is not a
SQLite database dump and its version is not the SQLite `PRAGMA user_version`.
Database migrations may change tables and columns without changing the exchange
format, provided the application-level data contract remains compatible.

## Version 1 envelope

```json
{
  "format": "lifegraph",
  "formatVersion": 1,
  "exportedAt": "2026-12-21T12:00:00Z",
  "producer": {
    "application": "LifeGraph",
    "version": "..."
  },
  "manifest": {
    "coreFormatVersion": 1,
    "modules": ["finance"]
  },
  "data": {
    "core": {},
    "modules": {
      "finance": {
        "format": "lifegraph-finance",
        "version": 1,
        "tables": {}
      }
    }
  }
}
```

- `formatVersion` versions the outer exchange envelope.
- `coreFormatVersion` versions the core logical-data contract.
- Each module owns its own format identifier and version.
- `manifest.modules` lists the module sections actually included in the file.
  A declared section must exist; duplicate or unknown module identifiers are
  rejected before a restore point is created.
- Modules omitted from an older file are left untouched during import. This
  allows a newer LifeGraph build to add modules without deleting their local
  data when importing an earlier export.

## Import safety

The importer validates the envelope, core structure and module manifest before
creating a restore point. It then replaces core data and restores included
modules inside one SQLite transaction. If validation or insertion fails, the
transaction is rolled back. A SQLite Online Backup restore point is kept before
any replacement is attempted.

## Backward compatibility

The importer continues to accept the previous flat export shape:
`format: "lifegraph"`, `schemaVersion: 1|2`, core fields at the root and an
optional top-level `finance` section. A legacy graph-only file without
`finance` leaves the local finance module intact.

## Adding a module

A trusted bundled module registers itself in `lifegraph.modules.MODULES` and
implements:
- `export_data(conn)` — returns its versioned JSON section;
- `replace_export_data(conn, payload)` — validates and restores that section
  inside the caller's transaction.

The HTTP export/import endpoints do not need to know the module's SQL tables.


## Manual two-computer workflow

This format supports sequential hand-off of one working dataset. It is not a
concurrent multi-master merge protocol.

1. Start LifeGraph in local-only mode, without `--provider-sync` or
   `--cloud-sync`. Do not keep the automatic provider exchange active during
   a manual JSON hand-off.
2. Finish work on the current computer and export one JSON file from the
   Settings / Backup section.
3. Transfer that file to the other computer.
4. Start LifeGraph there in the same local-only mode and import the file from
   Settings / Backup. The application creates a SQLite restore point before
   replacing data and applies the import in one transaction.
5. Continue work only on the receiving computer. The next hand-off starts by
   exporting from that computer.

Do not edit both computers independently and then import one full snapshot
over the other. The later import replaces the portable core dataset and every
module explicitly included in that file; it does not merge divergent edits.
Always transfer the newest export and keep the restore point until the imported
data has been checked.

Device-local AI libraries, source documents, embeddings and other local-only
runtime data are outside this portable application-data contract unless a
future module explicitly adds them.


## Evolving the core contract safely

The core JSON contract is deliberately independent of SQLite table names and
columns. An internal SQL migration that leaves the logical exported data
unchanged does not require an exchange-format change.

When a new core collection or persisted field is added, bump
`coreFormatVersion` and update the core importer/validator together. An older
LifeGraph build rejects a newer core contract before creating a restore point;
it must not silently discard unknown fields. Compatible older core versions
can be accepted later through explicit normalization/adapters.

A new functional module should normally use its own module identifier and
versioned payload instead. This keeps its storage schema and JSON contract
behind the module adapter.


## Thought Fields (Поля мыслей)

Core format version 2 adds the `thoughtFields` collection. Each field is a
separate named workspace with a stable ID, title and timestamps. A thought
record in `inbox` may reference one field through `thoughtFieldId`; a missing
reference means the thought is in the general pool.

Membership changes do not delete the underlying thought, its development
history, or semantic links. Deleting a field clears membership and leaves the
thought records intact. Core format v2 exporters include both the field
collection and membership references. Importers continue to accept core v1
documents, which contain no field collection.
