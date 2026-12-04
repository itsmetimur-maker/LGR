"""Read-only row-level comparison of the main and Dropbox-conflict LifeGraph snapshots.

The script never writes to either .lgrsync file or to the live LifeGraph database.
It decrypts both snapshots into a temporary directory and writes a metadata-only
report (record keys and changed column names; no cell values).
"""
from __future__ import annotations

import argparse
import base64
import contextlib
import getpass
import json
import sqlite3
import sys
import tempfile
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from lifegraph import cloud_sync as sync  # noqa: E402


def sql_name(value: str) -> str:
    return '"' + value.replace('"', '""') + '"'


def json_value(value):
    if isinstance(value, bytes):
        return {"bytes_base64": base64.b64encode(value).decode("ascii")}
    return value


def row_key(values):
    return json.dumps([json_value(v) for v in values], ensure_ascii=False, sort_keys=True)


def inspect_tables(conn):
    names = [r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
    )]
    result = {}
    for table in names:
        info = list(conn.execute("PRAGMA table_info(" + sql_name(table) + ")"))
        columns = [r[1] for r in info]
        pk = [r[1] for r in sorted((r for r in info if r[5]), key=lambda r: r[5])]
        result[table] = (columns, pk)
    return result


def compare_databases(main_path: Path, conflict_path: Path):
    report = {"main": main_path.name, "conflict": conflict_path.name, "tables": []}
    with contextlib.closing(sqlite3.connect(main_path)) as main, contextlib.closing(sqlite3.connect(conflict_path)) as conflict:
        main_schema, conflict_schema = inspect_tables(main), inspect_tables(conflict)
        for table in sorted(set(main_schema) | set(conflict_schema)):
            item = {"table": table, "only_main": [], "only_conflict": [], "changed": []}
            if table not in main_schema or table not in conflict_schema:
                item["schema_status"] = "only_main" if table in main_schema else "only_conflict"
                report["tables"].append(item)
                continue
            main_cols, main_pk = main_schema[table]
            conflict_cols, conflict_pk = conflict_schema[table]
            if main_cols != conflict_cols or main_pk != conflict_pk:
                item["schema_status"] = "different"
                item["main_columns"] = main_cols
                item["conflict_columns"] = conflict_cols
                item["main_primary_key"] = main_pk
                item["conflict_primary_key"] = conflict_pk
                report["tables"].append(item)
                continue
            item["primary_key"] = main_pk
            cols = ", ".join(sql_name(c) for c in main_cols)
            if main_pk:
                def load(conn):
                    out = {}
                    for values in conn.execute("SELECT " + cols + " FROM " + sql_name(table)):
                        record = dict(zip(main_cols, values))
                        key = tuple(record[c] for c in main_pk)
                        out[key] = record
                    return out
                a, b = load(main), load(conflict)
                for key in sorted(set(a) - set(b), key=repr):
                    item["only_main"].append([json_value(v) for v in key])
                for key in sorted(set(b) - set(a), key=repr):
                    item["only_conflict"].append([json_value(v) for v in key])
                for key in sorted(set(a) & set(b), key=repr):
                    changed_cols = [c for c in main_cols if a[key][c] != b[key][c]]
                    if changed_cols:
                        item["changed"].append({"key": [json_value(v) for v in key],
                                                 "columns": changed_cols})
            else:
                def counts(conn):
                    return Counter(row_key(row) for row in conn.execute(
                        "SELECT " + cols + " FROM " + sql_name(table)
                    ))
                ca, cb = counts(main), counts(conflict)
                item["unkeyed_rows_only_main"] = sum((ca - cb).values())
                item["unkeyed_rows_only_conflict"] = sum((cb - ca).values())
            if (item.get("only_main") or item.get("only_conflict") or item.get("changed")
                    or item.get("unkeyed_rows_only_main") or item.get("unkeyed_rows_only_conflict")
                    or item.get("schema_status")):
                report["tables"].append(item)
    return report


def decrypt_snapshot(path: Path, cipher, salt: bytes, dest: Path):
    file_salt, token, offset = sync._header(path)
    if file_salt != salt:
        raise sync.SyncError(f"Файл «{path.name}» использует другую соль шифрования.")
    try:
        meta = json.loads(cipher.decrypt(token))
    except Exception as exc:
        raise sync.SyncError(f"Не удалось проверить пароль или заголовок «{path.name}».") from exc
    if not isinstance(meta, dict):
        raise sync.SyncError(f"Некорректные метаданные «{path.name}».")
    version = {"meta": meta, "path": path, "offset": offset}
    sync.load_payload(version, cipher, dest)


def main():
    parser = argparse.ArgumentParser(description="Read-only comparison of LifeGraph encrypted sync snapshots")
    parser.add_argument("--folder", required=True, help="Dropbox sync folder containing .lgrsync files")
    parser.add_argument("--main", default="lifegraph.lgrsync", help="main snapshot filename")
    parser.add_argument("--conflict", required=True, help="exact Dropbox conflict-copy filename")
    parser.add_argument("--output", default="lifegraph-conflict-diff.json", help="local report path")
    args = parser.parse_args()

    folder = Path(args.folder).expanduser().resolve()
    main_file, conflict_file = folder / args.main, folder / args.conflict
    if not main_file.is_file() or not conflict_file.is_file():
        parser.error("Не найден основной файл или конфликтующая копия. Проверьте имена и путь.")
    password = getpass.getpass("Пароль синхронизации LifeGraph: ")
    salt, _, _ = sync._header(main_file)
    cipher = sync._key(password, salt)

    with tempfile.TemporaryDirectory(prefix="lifegraph-diff-") as tmp:
        main_db, conflict_db = Path(tmp) / "main.db", Path(tmp) / "conflict.db"
        decrypt_snapshot(main_file, cipher, salt, main_db)
        decrypt_snapshot(conflict_file, cipher, salt, conflict_db)
        report = compare_databases(main_db, conflict_db)

    output = Path(args.output).expanduser().resolve()
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Отчёт сохранён: {output}")
    print(f"Таблиц с различиями: {len(report['tables'])}")
    for item in report["tables"]:
        print(f"- {item['table']}: только в основном={len(item.get('only_main', []))}, "
              f"только в копии={len(item.get('only_conflict', []))}, "
              f"изменённых записей={len(item.get('changed', []))}, "
              f"строк без ключа: основная={item.get('unkeyed_rows_only_main', 0)}, "
              f"копия={item.get('unkeyed_rows_only_conflict', 0)}")


if __name__ == "__main__":
    main()
