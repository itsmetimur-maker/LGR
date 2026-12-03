"""Local personal ledger. Amounts in integer kopecks. No AI or network integrations."""
from __future__ import annotations

import datetime as dt
import re
import sqlite3
import uuid

from ..repo import ValidationError

ID = "finance"
MANIFEST = {"id": ID, "title": "Учёт финансов", "version": 1, "currency": "RUB"}
TABLES = ("finance_accounts", "finance_categories", "finance_operations")
KINDS = {"accounts": TABLES[0], "categories": TABLES[1], "operations": TABLES[2]}
LIMIT = 10**12

def error(message):
    raise ValidationError(message)

def ident(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", value):
        error("Некорректный идентификатор финансовой записи")
    return value

def text(value, limit, required=False):
    if not isinstance(value, str) or len(value) > limit or (required and not value.strip()):
        error("Заполните текстовое поле; допустимая длина: "+str(limit))
    return value.strip()

def amount(value, opening=False):
    if type(value) is not int or not (-LIMIT if opening else 1) <= value <= LIMIT:
        error("Некорректная сумма в копейках")
    return value

def flag(value):
    if type(value) is not bool and (type(value) is not int or value not in (0,1)):
        error("Некорректный статус архива")
    return int(value)

def row(conn, table, key):
    r = conn.execute("SELECT * FROM "+table+" WHERE id=?", (key,)).fetchone()
    return dict(r) if r else None

def state(conn):
    return {kind: [dict(r) for r in conn.execute("SELECT * FROM "+table+" ORDER BY id")]
            for kind,table in KINDS.items()}

def reference(conn, table, value, old=None):
    item = row(conn, table, ident(value))
    if item is None or (item["archived"] and old != value):
        error("Выберите существующий активный счёт или категорию")
    return item

def validate(conn):
    if conn.execute("""SELECT 1 FROM finance_operations o JOIN finance_categories c
      ON c.id=o.category_id WHERE c.kind<>o.kind LIMIT 1""").fetchone():
        error("Категория не соответствует виду финансовой операции")

def mutate(conn, kind, payload):
    if kind not in KINDS or not isinstance(payload, dict):
        error("Неизвестный тип финансовой записи")
    table = KINDS[kind]
    key = ident(payload.get("id"))
    old = row(conn, table, key)
    expected = payload.get("revision")
    if payload.get("delete") is True:
        if kind != "operations":
            error("Счета и категории можно архивировать, но не удалять из истории")
        if not old:
            return {"deleted": key}
        if expected != old["revision"]:
            error("Запись изменилась. Обновите список перед удалением.")
        conn.execute("DELETE FROM "+table+" WHERE id=?", (key,))
        return {"deleted": key}
    if kind == "accounts":
        fields = {"name":text(payload.get("name"),120,True), "opening":amount(payload.get("opening"),True),
                  "archived":flag(payload.get("archived",0))}
    elif kind == "categories":
        k = payload.get("kind")
        if k not in ("income","expense") or (old and old["kind"] != k):
            error("Нельзя менять вид существующей категории")
        fields = {"name":text(payload.get("name"),120,True), "kind":k,"archived":flag(payload.get("archived",0))}
    else:
        k = payload.get("kind")
        if k not in ("income","expense","transfer"):
            error("Неизвестный вид операции")
        date = payload.get("date")
        try:
            if not isinstance(date,str) or dt.date.fromisoformat(date).isoformat()!=date:
                raise ValueError()
        except ValueError:
            error("Укажите корректную дату")
        previous=old or {}
        account=reference(conn,TABLES[0],payload.get("account_id"),previous.get("account_id"))
        target=category=None
        if k == "transfer":
            target=reference(conn,TABLES[0],payload.get("target_id"),previous.get("target_id"))["id"]
            if target == account["id"]:
                error("Для перевода нужны два разных счёта")
        else:
            c=reference(conn,TABLES[1],payload.get("category_id"),previous.get("category_id"))
            if c["kind"]!=k:
                error("Категория не соответствует виду операции")
            category=c["id"]
        node=payload.get("node_id") or None
        if node is not None and not conn.execute("SELECT 1 FROM nodes WHERE id=?", (ident(node),)).fetchone():
            error("Связанный элемент графа не найден")
        fields={"date":date,"kind":k,"amount":amount(payload.get("amount")),
                "account_id":account["id"],"target_id":target,"category_id":category,
                "note":text(payload.get("note",""),2000),"node_id":node}
    # Repeating the same save after a lost response must not duplicate an operation.
    if old and all(old[k]==v for k,v in fields.items()):
        return old
    if (old and expected!=old["revision"]) or (not old and expected):
        error("Запись изменилась или удалена. Обновите список.")
    item={"id":key,**fields,"revision":uuid.uuid4().hex}
    cols=list(item)
    try:
        conn.execute("INSERT INTO "+table+" ("+",".join(cols)+") VALUES ("+
                     ",".join("?" for _ in cols)+") ON CONFLICT(id) DO UPDATE SET "+
                     ",".join(k+"=excluded."+k for k in cols if k!="id"), tuple(item.values()))
    except sqlite3.IntegrityError as e:
        raise ValidationError("Нарушена целостность финансовой записи") from e
    validate(conn)
    return item
