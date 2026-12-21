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
