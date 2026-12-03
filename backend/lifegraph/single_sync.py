"""One mutable encrypted cloud snapshot, with a verified local three-way merge base.

The cloud client is transport, not a distributed lock. Never overwrite an unknown
branch, or replace a running database. Legacy snapshots are retained unchanged.
"""
from __future__ import annotations

import contextlib
import datetime as dt
import hashlib
import json
import os
import re
import sqlite3
import tempfile
import uuid
from pathlib import Path

from . import cloud_sync as s, db, repo

NAME = "lifegraph.lgrsync"
MAX_ANCESTORS = 256
RECORDS = {"inbox": ("id", "inbox_nodes", "inbox_id"),
           "discoveries": ("id", "discovery_nodes", "discovery_id"),
           "journal": ("date", "journal_nodes", "date")}
SPECIAL = set(RECORDS) | {v[1] for v in RECORDS.values()} | {"change_log", "sqlite_sequence"}
MISSING = object()


def digest(path):
    if not path.exists():
        return None
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def base_file(cfg, ident):
    if not isinstance(ident, str) or not re.fullmatch(r"[a-f0-9]{32}", ident):
        raise s.SyncError("Некорректная исходная версия синхронизации.")
    return cfg.data_dir / "sync-base" / (ident + ".db")


def remember(cfg, meta, source):
    dest = base_file(cfg, meta["id"])
    dest.parent.mkdir(parents=True, exist_ok=True)
    if not dest.exists() or s.fingerprint(dest)[0] != meta["hash"]:
        with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
            p = Path(tmp) / "base.db"
            s.snapshot(source, p)
            if s.fingerprint(p)[0] != meta["hash"]:
                raise s.SyncError("Не удалось проверить исходную версию.")
            os.replace(p, dest)
    s.mark(cfg, meta)
    # Keep one verified baseline; prior recovery copies are independent.
    for p in dest.parent.glob("*.db"):
        if p != dest:
            try:
                p.unlink()
            except OSError:
                pass


def read_current(path, password):
    stamp = digest(path)
    salt, token, offset = s._header(path)
    cipher = s._key(password, salt)
    try:
        meta = json.loads(cipher.decrypt(token))
    except Exception as e:
        raise s.SyncError("Неверный пароль или повреждённый заголовок снимка.") from e
    if not isinstance(meta, dict) or meta.get("single") != 1 or meta.get("parent") is not None:
        raise s.SyncError("Неизвестный формат актуального снимка.")
    if not all(isinstance(meta.get(k), str) for k in ("id","hash","payload","created","device")) or type(meta.get("schema")) is not int:
        raise s.SyncError("Некорректная метаинформация снимка.")
    lineage = meta.get("ancestors")
    if not isinstance(lineage, list) or len(lineage) > MAX_ANCESTORS or any(
        not isinstance(x,list) or len(x)!=2 or not isinstance(x[0],str) or not isinstance(x[1],str)
        for x in lineage):
        raise s.SyncError("Некорректная цепочка актуального снимка.")
    if digest(path) != stamp:
        raise s.SyncError("Облачный файл изменился во время чтения. Повторите обмен.")
    return {"meta":meta,"path":path,"offset":offset},salt,cipher,stamp


def publish(folder, source, logical, schema, prior, salt, cipher, device, expected, legacy_head):
    path = folder / NAME
    ancestors = ([*prior.get("ancestors", []), [prior["id"],prior["hash"]]]
                 if prior else [])[-MAX_ANCESTORS:]
    payload = source.read_bytes()
    meta = {"id":uuid.uuid4().hex,"parent":None,"single":1,"hash":logical,"schema":schema,
            "payload":hashlib.sha256(payload).hexdigest(),
            "created":dt.datetime.now(dt.timezone.utc).isoformat(),"device":device,
            "ancestors":ancestors,"legacyHead":legacy_head}
    encoded = s._encode(cipher,salt,meta,payload)
    if digest(path) != expected:
        raise s.SyncError("Облачный файл изменился во время обмена. Повторите синхронизацию.")
    s.atomic_bytes(path,encoded)
    return meta


def tables(conn):
    return {name: sql for name,sql in conn.execute(
        "SELECT name,sql FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}


def quote(name):
    return '"' + name.replace('"','""') + '"'


def other_data(conn):
    return {name: (sql, frozenset(conn.execute("SELECT * FROM "+quote(name))))
            for name,sql in tables(conn).items() if name not in SPECIAL}


def record_map(conn, table, spec):
    key, links, foreign = spec
    idx = next(i for i,row in enumerate(conn.execute("PRAGMA table_info("+quote(table)+")")) if row[1]==key)
    refs = {}
    for ident,nid in conn.execute("SELECT "+quote(foreign)+",node_id FROM "+quote(links)):
        refs.setdefault(ident,set()).add(nid)
    return {row[idx]:(row,frozenset(refs.get(row[idx],()))) for row in conn.execute("SELECT * FROM "+quote(table))}


def merged_records(base, local, remote, label):
    result = {}
    for ident in set(base)|set(local)|set(remote):
        a,b,c = (x.get(ident,MISSING) for x in (base,local,remote))
        if b == c:
            value = b
        elif b == a:
            value = c
        elif c == a:
            value = b
        else:
            raise s.SyncError(f"Конфликт одной записи ({label}). Обе базы сохранены; автоматической перезаписи нет.")
        if value is not MISSING:
            result[ident] = value
    return result


def merge(base, local, incoming, output):
    # Records and their links merge as a unit. Other changes can be carried from
    # either computer if only one changed them (or both have identical changes).
    with contextlib.ExitStack() as stack:
        conns = [stack.enter_context(contextlib.closing(sqlite3.connect(p))) for p in (base,local,incoming)]
        a,b,c = conns
        if len({s.fingerprint(p)[1] for p in (base,local,incoming)}) != 1:
            raise s.SyncError("Разные версии схемы при параллельных изменениях. Обновите оба компьютера; базы сохранены.")
        schemas = [tables(x) for x in conns]
        if any(not SPECIAL-{ "sqlite_sequence" } <= set(t) for t in schemas):
            raise s.SyncError("Для слияния записей необходима актуальная схема БД.")
        oa,ob,oc = (other_data(x) for x in conns)
        if ob == oc or oc == oa:
            source = local
        elif ob == oa:
            source = incoming
        else:
            raise s.SyncError("Оба компьютера изменили данные вне записей. Обе базы сохранены; требуется согласование.")
        records = {t:merged_records(*(record_map(x,t,spec) for x in conns),t)
                   for t,spec in RECORDS.items()}
        logs = set()
        for conn in conns:
            logs.update(conn.execute("SELECT t,label,ids,origin FROM change_log"))
        s.snapshot(source,output)
        with contextlib.closing(sqlite3.connect(output)) as out:
            out.row_factory = sqlite3.Row
            out.execute("PRAGMA foreign_keys=ON")
            try:
                with out:
                    for table,(_,links,_) in RECORDS.items():
                        out.execute("DELETE FROM "+quote(links))
                        out.execute("DELETE FROM "+quote(table))
                    for table,(_,links,_) in RECORDS.items():
                        for ident,(row,ids) in sorted(records[table].items()):
                            out.execute("INSERT INTO "+quote(table)+" VALUES ("+",".join("?" for _ in row)+")",row)
                            out.executemany("INSERT INTO "+quote(links)+" VALUES (?,?)",[(ident,nid) for nid in sorted(ids)])
                    out.execute("DELETE FROM change_log")
                    out.executemany("INSERT INTO change_log(t,label,ids,origin) VALUES (?,?,?,?)",sorted(logs))
                    if out.execute("PRAGMA foreign_key_check").fetchone():
                        raise s.SyncError("При объединении обнаружены отсутствующие связанные элементы.")
                    repo.validate_graph(out)
            except (sqlite3.IntegrityError, repo.ValidationError) as e:
                raise s.SyncError("Слияние записей нарушает связи графа. Обе базы сохранены.") from e
    return s.fingerprint(output)


def receive(cfg, incoming, expected_hash, local, logical):
    backup = s.recover(cfg,local) if logical is not None else None
    try:
        s.snapshot(incoming,cfg.db_path)
        if s.fingerprint(cfg.db_path)[0] != expected_hash:
            raise s.SyncError("Проверка восстановленной базы не пройдена.")
    except (s.SyncError,OSError,sqlite3.Error) as exc:
        if backup is not None:
            try:
                s.snapshot(backup,cfg.db_path)
                if s.fingerprint(cfg.db_path)[0] != logical:
                    raise s.SyncError("Проверка возврата прежней базы не пройдена.")
            except (s.SyncError,OSError,sqlite3.Error) as rollback:
                raise s.SyncError(f"Ошибка восстановления. Прежняя база сохранена: {backup}") from rollback
            raise s.SyncError(f"Обмен отменён, прежняя база восстановлена. Копия: {backup}") from exc
        raise s.SyncError("Не удалось принять снимок. Облачная версия сохранена.") from exc


def exchange(cfg,folder,password,device,*,initialize=False,adopt=False,publish_only=False):
    if len(password)<12:
        raise s.SyncError("Пароль должен содержать не менее 12 символов.")
    if not folder.is_dir():
        raise s.SyncError("Облачная папка недоступна.")
    baseline=s.read_json(s.baseline_path(cfg))
    path=folder/NAME
    legacy,heads={},[]
    current=path.exists()
    if current:
        version,salt,cipher,stamp=read_current(path,password)
        m=version["meta"]
        # Old files are untouched; validate their head when present. New files
        # from a legacy client or provider conflict copies must not be ignored.
        if any(p!=path for p in folder.glob("*"+s.EXT)):
            legacy,heads,old_salt,_=s.scan(folder,password,legacy_only=True)
            if heads != [m.get("legacyHead")] or salt!=old_salt:
                raise s.SyncError("Обнаружена дополнительная облачная ветвь. Обе версии сохранены.")
        legacy_head=m.get("legacyHead")
    else:
        legacy,heads,salt,cipher=s.scan(folder,password,legacy_only=True)
        if len(heads)>1:
            raise s.SyncError("Конфликт: несколько ветвей прежней облачной истории. Все снимки сохранены.")
        if baseline and baseline.get("single") and not current:
            raise s.SyncError("Актуальный файл отсутствует. Дождитесь загрузки облака.")
        version=legacy[heads[0]] if heads else None
        m=version["meta"] if version else None
        legacy_head=m["id"] if m else None
        stamp=None
    if publish_only and (initialize or adopt or not baseline or not cfg.db_path.is_file()):
        raise s.SyncError("Отправка доступна только для подключённой локальной базы.")
    if initialize and (m or baseline):
        raise s.SyncError("Общая история уже существует. Используйте обычную синхронизацию.")
    if adopt and baseline:
        raise s.SyncError("Этот компьютер уже связан с общей историей. Принудительная замена запрещена.")
    if adopt and not m:
        raise s.SyncError("Нет облачной базы, которую можно принять.")
    with tempfile.TemporaryDirectory(prefix="lgr-sync-",dir=cfg.data_dir) as work:
        local,incoming,base,output=(Path(work)/name for name in ("local.db","incoming.db","base.db","merged.db"))
        logical,schema=None,None
        if cfg.db_path.is_file():
            s.snapshot(cfg.db_path,local)
            logical,schema=s.fingerprint(local)
            if not 1<=schema<=max(n for n,_ in db.available_migrations()):
                raise s.SyncError("Несовместимая локальная база. Сначала обновите LGR.")
        elif baseline:
            raise s.SyncError("Локальная база исчезла. Проверьте папку данных.")
        if not m:
            if baseline or not initialize or logical is None:
                raise s.SyncError("Нет общей истории. Проверьте папку или создайте её на основном ПК.")
            new=publish(folder,local,logical,schema,None,salt,cipher,device,stamp,None)
            remember(cfg,new,local)
            return "Создан актуальный файл lifegraph.lgrsync."
        s.load_payload(version,cipher,incoming)
        if current and digest(path)!=stamp:
            raise s.SyncError("Облачный файл изменился во время чтения. Повторите обмен.")
        if logical is not None and schema>m["schema"] and logical!=m["hash"]:
            # Allow schema upgrade when the local base has exclusive changes.
            if not baseline or baseline.get("id")!=m["id"]:
                raise s.SyncError("Облачная база старее по схеме. Автоматическое понижение запрещено.")
        ancestor = False
        if baseline:
            bid,bhash=baseline.get("id"),baseline.get("hash")
            ancestor = (bid==m["id"] and bhash==m["hash"]) or [bid,bhash] in m.get("ancestors",[])
            if bid in legacy and legacy[bid]["meta"]["hash"]==bhash:
                ancestor=True
            if not ancestor and logical!=m["hash"]:
                raise s.SyncError("Облачная версия не продолжает локальную исходную версию. Проверьте завершение доставки; базы не изменены.")
        if logical==m["hash"]:
            new=m if current else publish(folder,incoming,m["hash"],m["schema"],m,salt,cipher,device,stamp,legacy_head)
            remember(cfg,new,incoming)
            return "Данные совпадают. Актуальный файл проверен."
        if baseline and baseline.get("id")==m["id"]:
            new=publish(folder,local,logical,schema,m,salt,cipher,device,stamp,legacy_head)
            remember(cfg,new,local)
            return "Актуальный файл lifegraph.lgrsync обновлён."
        clean=baseline and logical==baseline.get("hash")
        if logical is None or clean or (adopt and not baseline):
            if publish_only:
                raise s.SyncError("В облаке более новая версия. Завершите работу и запустите LGR с синхронизацией. Локальная база не заменена.")
            receive(cfg,incoming,m["hash"],local,logical)
            new=m if current else publish(folder,incoming,m["hash"],m["schema"],m,salt,cipher,device,stamp,legacy_head)
            remember(cfg,new,incoming)
            return "Облачная версия получена."
        if not baseline:
            raise s.SyncError("На этом ПК уже есть самостоятельная база. Сначала сравните данные; используйте осознанное подключение.")
        if publish_only:
            raise s.SyncError("Оба компьютера изменили данные. Завершите работу и запустите LGR с синхронизацией для объединения. Локальная база не заменена.")
        bp=base_file(cfg,baseline["id"])
        if bp.exists() and s.fingerprint(bp)[0]==baseline["hash"]:
            s.snapshot(bp,base)
        elif baseline["id"] in legacy:
            s.load_payload(legacy[baseline["id"]],cipher,base)
        else:
            raise s.SyncError("Не найдена проверенная исходная база для слияния. Обе версии сохранены.")
        merged_hash,merged_schema=merge(base,local,incoming,output)
        # Keep both pre-merge inputs locally before replacing the shared file.
        s.recover(cfg,incoming)
        if s.fingerprint(cfg.db_path)[0]!=logical:
            raise s.SyncError("Локальная база изменилась во время обмена. Повторите синхронизацию.")
        # Publish first. If reception fails, previous local baseline and both
        # recovery inputs survive; the next exchange can repeat the merge.
        new=publish(folder,output,merged_hash,merged_schema,m,salt,cipher,device,stamp,legacy_head)
        receive(cfg,output,merged_hash,local,logical)
        remember(cfg,new,output)
        return "Записи с обоих компьютеров объединены. Актуальный файл lifegraph.lgrsync обновлён."
