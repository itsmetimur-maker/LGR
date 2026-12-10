"""Local personal ledger. Amounts in integer kopecks. No AI or network integrations."""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
import sqlite3
import uuid

from ..repo import ValidationError

ID = "finance"
MANIFEST = {"id": ID, "title": "Учёт финансов", "version": 2, "currency": "RUB"}
TABLES = ("finance_accounts", "finance_categories", "finance_operations", "finance_import_rows", "finance_reconciliations", "finance_budgets")
KINDS = {"accounts": TABLES[0], "categories": TABLES[1], "operations": TABLES[2], "budgets": TABLES[5]}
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
        error("Некорректный логический признак")
    return int(value)

def row(conn, table, key):
    r = conn.execute("SELECT * FROM "+table+" WHERE id=?", (key,)).fetchone()
    return dict(r) if r else None

def operation_delta(operation, account_id):
    """Signed cash movement for one account; transfers affect both accounts."""
    value = int(operation["amount"])
    if operation["account_id"] == account_id:
        return value if operation["kind"] == "income" else -value
    if operation["kind"] == "transfer" and operation["target_id"] == account_id:
        return value
    return 0


def operation_order(operation):
    return (operation["date"], int(operation.get("sequence", 0)), operation["id"])


def ledger_calculations(accounts, operations, reconciliations, today=None):
    """Single source of truth for current and transaction-level account balances.

    Reconciliations anchor balances on their date. Operations included in that
    reconciliation are reverse-calculated for their own historical balance;
    later operations on the same day continue forward from the checkpoint.
    Prefix sums keep the calculation linear in the number of operations per
    account, including when a ledger contains a long imported history.
    """
    today = today or dt.date.today().isoformat()
    ordered = sorted(operations, key=operation_order)
    checkpoints = {item["id"]: item for item in reconciliations}
    account_balances = {}
    operation_balances = {}

    for account in accounts:
        account_id = account["id"]
        checkpoint = checkpoints.get(account_id)
        included = set(checkpoint["included_ids"]) if checkpoint else set()
        opening = int(account["opening"])
        verified = bool(account.get("opening_verified", 1))
        deltas = [operation_delta(item, account_id) for item in ordered]

        prefix = [0]
        after_checkpoint = [0]
        included_suffix = [0] * (len(ordered) + 1)
        for index, operation in enumerate(ordered):
            delta = deltas[index]
            prefix.append(prefix[-1] + delta)
            is_after_checkpoint = bool(checkpoint) and (
                operation["date"] > checkpoint["date"]
                or (operation["date"] == checkpoint["date"] and operation["id"] not in included)
            )
            after_checkpoint.append(after_checkpoint[-1] + (delta if is_after_checkpoint else 0))
        for index in range(len(ordered) - 1, -1, -1):
            operation = ordered[index]
            is_included_checkpoint_operation = bool(checkpoint) and (
                operation["date"] == checkpoint["date"] and operation["id"] in included
            )
            included_suffix[index] = included_suffix[index + 1] + (
                deltas[index] if is_included_checkpoint_operation else 0
            )

        current = int(checkpoint["amount"]) if checkpoint else opening
        for index, operation in enumerate(ordered):
            if operation["date"] > today:
                continue
            if checkpoint and (
                operation["date"] < checkpoint["date"]
                or (operation["date"] == checkpoint["date"] and operation["id"] in included)
            ):
                continue
            current += deltas[index]
        account_balances[account_id] = current if checkpoint or verified else None

        for index, operation in enumerate(ordered):
            if not deltas[index]:
                continue
            if checkpoint and operation["date"] < checkpoint["date"]:
                value = opening + prefix[index + 1] if verified else None
            elif checkpoint and operation["date"] == checkpoint["date"]:
                if operation["id"] in included:
                    # The checkpoint includes this transaction and all later
                    # transactions on that date that were present at reconcile.
                    value = int(checkpoint["amount"]) - included_suffix[index + 1]
                else:
                    # This transaction was recorded after the checkpoint.
                    value = int(checkpoint["amount"]) + after_checkpoint[index + 1]
            elif checkpoint:
                value = int(checkpoint["amount"]) + after_checkpoint[index + 1]
            else:
                value = opening + prefix[index + 1] if verified else None
            operation_balances.setdefault(operation["id"], {})[account_id] = value

    return account_balances, operation_balances, ordered


def state(conn):
    accounts = [dict(r) for r in conn.execute("SELECT * FROM finance_accounts ORDER BY id")]
    categories = [dict(r) for r in conn.execute("SELECT * FROM finance_categories ORDER BY name COLLATE NOCASE,id")]
    for category in categories:
        category["usage_count"] = conn.execute(
            "SELECT COUNT(*) FROM finance_operations WHERE category_id=? AND kind=?",
            (category["id"], category["kind"]),
        ).fetchone()[0]
        category["budget_count"] = (
            conn.execute(
                "SELECT COUNT(*) FROM finance_budgets WHERE category_id=?", (category["id"],)
            ).fetchone()[0]
            if category["kind"] == "expense" else 0
        )
    operations = [dict(r) for r in conn.execute("SELECT * FROM finance_operations")]
    imports = [{**dict(r), "raw":json.loads(r["raw"])}
               for r in conn.execute("SELECT * FROM finance_import_rows ORDER BY source,row_number")]
    reconciliations = [{**dict(r),"included_ids":json.loads(r["included_ids"])}
                       for r in conn.execute("SELECT * FROM finance_reconciliations ORDER BY id")]
    balances, after, ordered = ledger_calculations(accounts, operations, reconciliations)
    for account in accounts:
        account["current_balance"] = balances[account["id"]]
    for operation in ordered:
        values = after.get(operation["id"], {})
        operation["balance_after"] = values.get(operation["account_id"])
        operation["target_balance_after"] = (
            values.get(operation["target_id"]) if operation["kind"] == "transfer" else None
        )
    budgets = [dict(r) for r in conn.execute("SELECT * FROM finance_budgets ORDER BY period,category_id")]
    return {"accounts":accounts,"categories":categories,"category_catalog":categories,
            "operations":ordered,"imports":imports,"reconciliations":reconciliations,"budgets":budgets}

def ai_context(conn, period=None):
    """Build a compact, read-only financial summary for an explicitly requested AI analysis.

    Amounts are returned as integer kopecks. Raw operation notes and import payloads
    are deliberately excluded; all account balances use ledger_calculations via state().
    """
    today = dt.date.today()
    period = period or today.strftime("%Y-%m")
    if not isinstance(period, str) or not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", period):
        raise ValueError("Период должен иметь формат ГГГГ-ММ")
    year, month = (int(part) for part in period.split("-"))
    start = dt.date(year, month, 1)
    next_month = dt.date(year + (month == 12), 1 if month == 12 else month + 1, 1)
    end = next_month - dt.timedelta(days=1)

    snapshot = state(conn)
    active_accounts = [item for item in snapshot["accounts"] if not item["archived"]]
    operations = [
        item for item in snapshot["operations"]
        if start.isoformat() <= item["date"] <= end.isoformat()
    ]
    income = sum(int(item["amount"]) for item in operations if item["kind"] == "income")
    expenses = sum(int(item["amount"]) for item in operations if item["kind"] == "expense")
    categories = {item["id"]: item["name"] for item in snapshot["categories"]}

    expense_totals = {}
    for item in operations:
        if item["kind"] != "expense":
            continue
        category_id = item.get("category_id")
        key = category_id or ""
        expense_totals[key] = expense_totals.get(key, 0) + int(item["amount"])
    expenses_by_category = [
        {"category": categories.get(key, "Без категории"), "amount_minor": value}
        for key, value in sorted(expense_totals.items(), key=lambda pair: (-pair[1], pair[0]))
    ]

    account_rows = [
        {
            "name": item["name"],
            "account_type": item["account_type"],
            "balance_minor": item["current_balance"],
            "balance_confirmed": item["current_balance"] is not None,
        }
        for item in active_accounts
    ]
    cash_accounts = [item for item in account_rows if item["account_type"] in ("cash", "bank")]
    confirmed_cash = sum(
        int(item["balance_minor"]) for item in cash_accounts if item["balance_minor"] is not None
    )
    budgets = []
    for item in snapshot["budgets"]:
        if item["period"] != period:
            continue
        actual = sum(
            int(operation["amount"])
            for operation in operations
            if operation["kind"] == "expense" and operation.get("category_id") == item["category_id"]
        )
        planned = int(item["amount"])
        budgets.append({
            "category": categories.get(item["category_id"], "Неизвестная категория"),
            "planned_minor": planned,
            "actual_minor": actual,
            "remaining_minor": planned - actual,
        })

    pending_imports = sum(
        1 for item in snapshot["imports"]
        if item["operation_id"] is None
        and item["reason"]
        and not item["reason"].startswith("Исключено: ")
    )
    return {
        "source": "finance_module",
        "module_version": MANIFEST["version"],
        "as_of": today.isoformat(),
        "period": {"month": period, "from": start.isoformat(), "to": end.isoformat()},
        "currency": "RUB",
        "amount_unit": "kopecks; 100 kopecks = 1 RUB",
        "cash_and_bank": {
            "confirmed_amount_minor": confirmed_cash,
            "account_count": len(cash_accounts),
            "complete": all(item["balance_confirmed"] for item in cash_accounts),
        },
        "accounts": account_rows,
        "period_flow": {
            "income_minor": income,
            "expenses_minor": expenses,
            "net_flow_minor": income - expenses,
            "transfers_excluded": True,
        },
        "expenses_by_category": expenses_by_category,
        "budgets": budgets,
        "data_quality": {
            "unconfirmed_active_accounts": sum(
                1 for item in account_rows if not item["balance_confirmed"]
            ),
            "pending_imports": pending_imports,
        },
        "limitations": [
            "Долговые обязательства в текущем финансовом модуле не учитываются.",
            "Рыночная стоимость имущества и инвестиций не оценивается.",
            "Эти данные не являются расчётом чистого капитала или полной платёжеспособности.",
        ],
    }


def reference(conn, table, value, old=None):
    item = row(conn, table, ident(value))
    if item is None or (item["archived"] and old != value):
        error("Выберите существующий активный счёт или категорию")
    return item

def validate(conn):
    # Categories are independent of operation type and can be used by both
    # income and expense entries. Foreign keys protect all remaining links.
    return None

def mutate(conn, kind, payload):
    if kind == "reconcile":
        return reconcile(conn,payload)
    if kind == "import":
        return import_batch(conn, payload)
    if kind == "resolve":
        return resolve_import(conn, payload)
    if kind == "resolve_income":
        return resolve_income_batch(conn, payload)
    if kind not in KINDS or not isinstance(payload, dict):
        error("Неизвестный тип финансовой записи")
    table = KINDS[kind]
    key = ident(payload.get("id"))
    old = row(conn, table, key)
    expected = payload.get("revision")
    if payload.get("delete") is True:
        if kind not in ("operations", "accounts", "budgets", "categories"):
            error("Нельзя удалить этот тип финансовой записи")
        if not old:
            return {"deleted": key}
        if expected != old["revision"]:
            error("Запись изменилась. Обновите список перед удалением.")
        if kind == "categories":
            operation_count = conn.execute(
                "SELECT COUNT(*) FROM finance_operations WHERE category_id=?", (key,)
            ).fetchone()[0]
            budget_count = conn.execute(
                "SELECT COUNT(*) FROM finance_budgets WHERE category_id=?", (key,)
            ).fetchone()[0]
            if operation_count or budget_count:
                reasons=[]
                if operation_count: reasons.append("операций: "+str(operation_count))
                if budget_count: reasons.append("бюджетов: "+str(budget_count))
                error("Нельзя удалить используемую категорию ("+", ".join(reasons)+"). Переведите её в архив.")
        if kind == "accounts":
            operation_count = conn.execute(
                "SELECT COUNT(*) FROM finance_operations WHERE account_id=? OR target_id=?",
                (key, key),
            ).fetchone()[0]
            has_reconciliation = conn.execute(
                "SELECT 1 FROM finance_reconciliations WHERE id=?", (key,)
            ).fetchone() is not None
            if operation_count or has_reconciliation:
                reasons = []
                if operation_count:
                    reasons.append("операций: "+str(operation_count))
                if has_reconciliation:
                    reasons.append("сверка фактического остатка")
                error("Нельзя удалить счёт: он связан с "+", ".join(reasons)+
                      ". Переведите его в архив, чтобы скрыть из списка.")
        conn.execute("DELETE FROM "+table+" WHERE id=?", (key,))
        return {"deleted": key}
    if kind == "accounts":
        account_type = payload.get("account_type", old.get("account_type", "bank") if old else "bank")
        if account_type not in ("cash","bank","deposit","investment","property","other"):
            error("Неизвестное назначение счёта")
        fields = {"name":text(payload.get("name"),120,True), "opening":amount(payload.get("opening"),True),
                  "account_type":account_type, "archived":flag(payload.get("archived",0)),
                  "hidden":flag(payload.get("hidden", old.get("hidden",0) if old else 0)),
                  "opening_verified":flag(payload.get("opening_verified", old["opening_verified"] if old else 1))}
    elif kind == "categories":
        name = text(payload.get("name"),120,True)
        category_kind = payload.get("kind", old["kind"] if old else "expense")
        if category_kind not in ("income", "expense"):
            error("Укажите тип категории: доход или расход")
        if old and category_kind != old["kind"]:
            error("Тип существующей категории нельзя изменить. Создайте категорию нужного типа.")
        duplicate = any(
            item["id"] != key
            and item["kind"] == category_kind
            and item["name"].strip().casefold() == name.casefold()
            for item in conn.execute("SELECT id,name,kind FROM finance_categories")
        )
        if duplicate:
            error("Категория с таким названием уже существует в этом списке")
        fields = {"name":name, "kind":category_kind,"archived":flag(payload.get("archived",0))}
    elif kind == "budgets":
        period = payload.get("period")
        try:
            if not isinstance(period,str) or not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])",period):
                raise ValueError()
            dt.date.fromisoformat(period+"-01")
        except ValueError:
            error("Укажите корректный месяц бюджета")
        category = reference(conn, TABLES[1], payload.get("category_id"), old.get("category_id") if old else None)
        if category["kind"] != "expense":
            error("Бюджет можно назначить только категории расходов")
        planned = payload.get("amount")
        if type(planned) is not int or not 1 <= planned <= LIMIT:
            error("Сумма бюджета должна быть положительной")
        fields = {"period":period,"category_id":category["id"],"amount":planned}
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
        elif k == "expense":
            if not payload.get("category_id"):
                error("Для расхода выберите категорию")
            c=reference(conn,TABLES[1],payload.get("category_id"),previous.get("category_id"))
            if c["kind"] != "expense":
                error("Для расхода выберите категорию расходов")
            category=c["id"]
        else:
            # Income does not require a category. If selected, it must belong
            # to the independent income catalog.
            category_id=payload.get("category_id")
            if category_id:
                c=reference(conn,TABLES[1],category_id,previous.get("category_id"))
                if c["kind"] != "income":
                    error("Для дохода выберите категорию доходов")
                category=c["id"]
        node=payload.get("node_id") or None
        if node is not None and not conn.execute("SELECT 1 FROM nodes WHERE id=?", (ident(node),)).fetchone():
            error("Связанный элемент графа не найден")
        sequence = (
            int(previous["sequence"])
            if old and previous["date"] == date
            else conn.execute(
                "SELECT COALESCE(MAX(sequence),0)+1 FROM finance_operations WHERE date=?",
                (date,),
            ).fetchone()[0]
        )
        fields={"date":date,"sequence":sequence,"kind":k,"amount":amount(payload.get("amount")),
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


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)

def stable(prefix, value):
    return prefix + hashlib.sha256(value.encode("utf-8")).hexdigest()[:40]

def import_row(conn, kind, value):
    """Stable imported revision: independent imports of identical data can merge."""
    item = mutate(conn, kind, value)
    revision = stable("imp_", canonical({k:v for k,v in item.items() if k!="revision"}))
    conn.execute("UPDATE "+KINDS[kind]+" SET revision=? WHERE id=?", (revision, item["id"]))
    return item["id"]

def import_batch(conn, payload):
    if not isinstance(payload, dict) or payload.get("format") != "lifegraph-finance-import" or payload.get("version") != 1 or payload.get("currency") != "RUB":
        error("Неизвестный формат финансового импорта")
    source = ident(payload.get("source"))
    rows = payload.get("rows")
    accounts = payload.get("accounts")
    categories = payload.get("categories")
    if not isinstance(rows,list) or not 1<=len(rows)<=20000 or not isinstance(accounts,list) or not isinstance(categories,list) or len(accounts)>200 or len(categories)>500:
        error("Некорректный объём импортируемых данных")
    # Validate raw identifiers and preserve exact source row semantics before writing.
    checked=[]
    seen=set()
    for entry in rows:
        if not isinstance(entry,dict) or not isinstance(entry.get("raw"),dict):
            error("Некорректная исходная строка")
        raw=entry["raw"]
        number=raw.get("row")
        if type(number) is not int or not 1<=number<=1000000 or number in seen:
            error("Повторный или некорректный номер исходной строки")
        seen.add(number)
        if set(raw)!={"row","date","category","note","amount","type","account"}:
            error("Некорректные поля исходной строки")
        for key in ("category","note","type","account"):
            text(raw[key],2000)
        if raw["date"] is not None:
            try:
                if not isinstance(raw["date"],str) or dt.date.fromisoformat(raw["date"]).isoformat()!=raw["date"]:
                    raise ValueError()
            except ValueError:
                error("Некорректная дата исходной строки")
        if raw["amount"] is not None:
            amount(raw["amount"],True)
        op=entry.get("operation")
        reason=text(entry.get("reason",""),500)
        if op is not None:
            if not isinstance(op,dict) or op.get("date")!=raw["date"] or op.get("amount")!=raw["amount"]:
                error("Сумма или дата операции не совпадает с исходной строкой")
            if reason:
                error("Строка не может одновременно быть проведена и требовать сверки")
        elif not reason:
            error("Укажите причину отложенной строки")
        raw_json=canonical(raw)
        key=stable("raw_",source+":"+str(number))
        existing=conn.execute("SELECT raw FROM finance_import_rows WHERE id=?", (key,)).fetchone()
        if existing and existing[0]!=raw_json:
            error(f"Исходная строка {number} изменилась. Импорт остановлен без перезаписи.")
        checked.append((key,number,raw_json,op,reason,bool(existing)))
    # An exact repeat is a no-op, even if the user later edited/deleted operations.
    if all(x[-1] for x in checked):
        return {"added":0,"pending":0,"skipped":len(checked)}
    amap,cmap={},{}
    for kind,items,mapping in (("accounts",accounts,amap),("categories",categories,cmap)):
        table=KINDS[kind]
        for item in items:
            if not isinstance(item,dict):
                error("Некорректный справочник")
            key=ident(item.get("id"))
            if key in mapping:
                error("Повторный идентификатор справочника")
            name=text(item.get("name"),120,True)
            category_kind = item.get("kind", "expense") if kind == "categories" else None
            if kind == "categories" and category_kind not in ("income", "expense"):
                error("В импорте указан неизвестный тип категории: " + name)
            old=row(conn,table,key)
            if old:
                if old["archived"]:
                    error("Импортируемый счёт или категория в архиве")
                if kind == "categories" and old["kind"] != category_kind:
                    error("Тип импортируемой категории не совпадает с существующей: " + name)
                mapping[key]=key
                continue
            candidates=[dict(r) for r in conn.execute("SELECT * FROM "+table)
                        if r["name"].strip().casefold()==name.casefold()
                        and (kind != "categories" or r["kind"] == category_kind)]
            if candidates:
                if kind=="accounts" or len(candidates)!=1 or candidates[0]["archived"]:
                    error("Совпадение имени счёта или неоднозначная категория: "+name)
                mapping[key]=candidates[0]["id"]
                continue
            if kind=="accounts":
                item={**item,"opening":0,"opening_verified":False,"archived":False}
            else:
                item={**item,"kind":category_kind,"archived":False}
            mapping[key]=import_row(conn,kind,item)
    if payload.get("archive_unused_defaults") is True:
        defaults=("default_salary","default_other_income","default_food","default_home","default_transport","default_health","default_other_expense")
        for key in defaults:
            old=row(conn,KINDS["categories"],key)
            if old and key not in cmap.values() and old["revision"]=="initial" and not conn.execute("SELECT 1 FROM finance_operations WHERE category_id=?", (key,)).fetchone():
                import_row(conn,"categories",{**old,"archived":True})
    added=pending=skipped=0
    for key,number,raw_json,op,reason,exists in checked:
        if exists:
            skipped+=1
            continue
        op_id=None
        if op is not None:
            # Whitelist properties, resolve foreign IDs from the validated dictionaries.
            operation_kind = op.get("kind")
            missing_account = op.get("account_id") not in amap
            missing_expense_category = operation_kind == "expense" and op.get("category_id") not in cmap
            invalid_income_category = operation_kind == "income" and op.get("category_id") is not None and op.get("category_id") not in cmap
            missing_transfer_target = operation_kind == "transfer" and op.get("target_id") not in amap
            if missing_account or missing_expense_category or invalid_income_category or missing_transfer_target:
                error(f"Исходная строка {number}: нет счёта, категории расхода или счёта перевода")
            op_id=stable("fop_",key)
            if row(conn,KINDS["operations"],op_id):
                error("Идентификатор импортируемой операции уже занят")
            import_row(conn,"operations",{"id":op_id,"kind":op.get("kind"),"date":op.get("date"),"amount":op.get("amount"),"account_id":amap[op["account_id"]],"target_id":amap.get(op.get("target_id")),"category_id":cmap.get(op.get("category_id")),"note":op.get("note","")})
            added+=1
        else:
            pending+=1
        conn.execute("INSERT INTO finance_import_rows(id,source,row_number,raw,operation_id,reason) VALUES (?,?,?,?,?,?)",(key,source,number,raw_json,op_id,reason))
    return {"added":added,"pending":pending,"skipped":skipped}

def resolve_import(conn, payload):
    if not isinstance(payload,dict):
        error("Некорректное уточнение")
    key=ident(payload.get("id"))
    raw=row(conn,TABLES[3],key)
    if not raw or raw["operation_id"] or not raw["reason"] or raw["reason"].startswith("Исключено: "):
        error("Строка уже разобрана или не найдена")
    if "exclude" in payload:
        reason=text(payload["exclude"],400,True)
        conn.execute("UPDATE finance_import_rows SET reason=? WHERE id=?", ("Исключено: "+reason,key))
        return {"excluded":key}
    if not isinstance(payload.get("operation"),dict):
        error("Некорректное уточнение")
    original=json.loads(raw["raw"])
    op=payload["operation"]
    if original["amount"] is not None and op.get("amount")!=original["amount"]:
        error("Сумма не совпадает с исходной записью")
    if original["date"] is not None and op.get("date")!=original["date"]:
        error("Дата не совпадает с исходной записью")
    op_id=stable("fop_",key)
    if row(conn,KINDS["operations"],op_id):
        error("Операция уже существует")
    result=mutate(conn,"operations",{**op,"id":op_id})
    conn.execute("UPDATE finance_import_rows SET operation_id=?,reason='' WHERE id=?", (op_id,key))
    return result


def resolve_income_batch(conn, payload):
    """Post pending source rows explicitly marked as income.

    Source-account labels are not assumed to be LifeGraph account names.
    The caller can explicitly map each source label to an existing account;
    previously linked rows are used only as a suggestion/fallback.
    """
    if not isinstance(payload, dict):
        error("Некорректное сопоставление доходов")
    supplied = payload.get("account_map", {})
    if not isinstance(supplied, dict):
        error("Сопоставление счетов должно быть объектом")
    account_map = {}
    for label, account_id in supplied.items():
        if not isinstance(label, str) or not label.strip():
            error("Некорректное название исходного счёта")
        account = row(conn, TABLES[0], ident(account_id))
        if not account or account["archived"]:
            error("Для доходов выберите существующий активный счёт")
        account_map[label.strip().casefold()] = account["id"]

    pending = conn.execute(
        "SELECT * FROM finance_import_rows WHERE operation_id IS NULL "
        "AND reason<>'' AND reason NOT LIKE 'Исключено: %' ORDER BY source,row_number"
    ).fetchall()
    processed = skipped = 0
    skipped_by_account = {}
    skipped_by_category = {}
    for item in pending:
        raw = json.loads(item["raw"])
        if str(raw.get("type", "")).strip().casefold() != "доход":
            continue
        account_name = str(raw.get("account", "")).strip()
        account_id = account_map.get(account_name.casefold())

        # Backward-compatible fallback: infer only when all already posted
        # rows with this source label point to exactly one active account.
        if not account_id:
            mapped_ids = set()
            linked = conn.execute(
                "SELECT raw,operation_id FROM finance_import_rows "
                "WHERE source=? AND operation_id IS NOT NULL",
                (item["source"],),
            ).fetchall()
            for linked_row in linked:
                linked_raw = json.loads(linked_row["raw"])
                if str(linked_raw.get("account", "")).strip().casefold() != account_name.casefold():
                    continue
                linked_operation = row(conn, TABLES[2], linked_row["operation_id"])
                if linked_operation:
                    mapped_ids.add(linked_operation["account_id"])
            if len(mapped_ids) == 1:
                candidate = row(conn, TABLES[0], next(iter(mapped_ids)))
                if candidate and not candidate["archived"]:
                    account_id = candidate["id"]
            elif len(mapped_ids) == 0:
                matches = [dict(r) for r in conn.execute(
                    "SELECT * FROM finance_accounts WHERE archived=0"
                ) if r["name"].strip().casefold() == account_name.casefold()]
                if len(matches) == 1:
                    account_id = matches[0]["id"]

        if not account_id:
            skipped += 1
            skipped_by_account[account_name or "(счёт не указан)"] = (
                skipped_by_account.get(account_name or "(счёт не указан)", 0) + 1
            )
            continue
        if not raw.get("date") or type(raw.get("amount")) is not int or raw["amount"] <= 0:
            skipped += 1
            skipped_by_account[account_name or "(счёт не указан)"] = (
                skipped_by_account.get(account_name or "(счёт не указан)", 0) + 1
            )
            continue

        # Income is tracked by amount, date and account. A source category
        # such as "Корректировка" is not meaningful for the income ledger.
        operation_id = stable("fop_", item["id"])
        if row(conn, TABLES[2], operation_id):
            skipped += 1
            continue
        mutate(conn, "operations", {
            "id": operation_id, "date": raw["date"], "kind": "income",
            "amount": raw["amount"], "account_id": account_id,
            "category_id": None, "note": raw.get("note", ""),
        })
        conn.execute(
            "UPDATE finance_import_rows SET operation_id=?,reason='' WHERE id=?",
            (operation_id, item["id"]),
        )
        processed += 1
    return {"processed": processed, "skipped": skipped,
            "skipped_by_account": skipped_by_account,
            "skipped_by_category": skipped_by_category}


def reconcile(conn, payload):
    """Record the actual balance now, not a financial operation.
    Existing same-day entries are already reflected in that balance.
    Earlier dated entries and historical import resolutions never change it.
    """
    if not isinstance(payload,dict):
        error("Некорректная сверка")
    key=ident(payload.get("id"))
    reference(conn,TABLES[0],key)
    date=payload.get("date")
    try:
        if not isinstance(date,str) or dt.date.fromisoformat(date).isoformat()!=date:
            raise ValueError()
    except ValueError:
        error("Некорректная дата сверки")
    value=amount(payload.get("amount"),True)
    old=row(conn,TABLES[4],key)
    if old and payload.get("revision")!=old["revision"] or not old and payload.get("revision"):
        error("Остаток уже сверялся. Обновите список и повторите.")
    # All already-recorded operations on this date are excluded from the new
    # balance, even if they are subsequently reclassified to another account.
    included=[r[0] for r in conn.execute("SELECT id FROM finance_operations WHERE date=? ORDER BY id",(date,))]
    item={"id":key,"date":date,"amount":value,"included_ids":canonical(included),"revision":uuid.uuid4().hex}
    conn.execute("""INSERT INTO finance_reconciliations(id,date,amount,included_ids,revision)
        VALUES (:id,:date,:amount,:included_ids,:revision)
        ON CONFLICT(id) DO UPDATE SET date=excluded.date,amount=excluded.amount,
        included_ids=excluded.included_ids,revision=excluded.revision""",item)
    return {**item,"included_ids":included}

# ---------------------------------------------------------------- JSON backup / restore
EXPORT_FORMAT = "lifegraph-finance"
EXPORT_VERSION = 1


def export_data(conn):
    """Return the complete persisted finance ledger for a full LifeGraph JSON backup.

    Export raw table rows rather than calculated UI state so IDs, revisions,
    import source rows, reconciliation checkpoints and all account/category
    attributes survive a restore without lossy reconstruction.
    """
    tables = {}
    for table in TABLES:
        tables[table] = [
            dict(item) for item in conn.execute(
                "SELECT * FROM " + table + " ORDER BY id"
            )
        ]
    return {"format": EXPORT_FORMAT, "version": EXPORT_VERSION, "tables": tables}


def replace_export_data(conn, payload):
    """Replace finance data from a validated full-backup section.

    The caller owns the surrounding SQLite transaction. Missing finance
    sections are handled by the caller as legacy graph-only imports and do
    not call this function.
    """
    if not isinstance(payload, dict) or payload.get("format") != EXPORT_FORMAT or payload.get("version") != EXPORT_VERSION:
        error("Неизвестный формат финансового раздела JSON")
    tables = payload.get("tables")
    if not isinstance(tables, dict) or set(tables) != set(TABLES):
        error("В JSON отсутствуют обязательные таблицы финансового раздела")

    prepared = {}
    for table in TABLES:
        rows = tables.get(table)
        if not isinstance(rows, list):
            error("Некорректный список финансовых записей: " + table)
        columns = [item[1] for item in conn.execute("PRAGMA table_info(" + table + ")")]
        checked = []
        seen_ids = set()
        for source_item in rows:
            if not isinstance(source_item, dict):
                error("Структура финансовой записи не соответствует таблице " + table)
            item = dict(source_item)
            # Backward compatibility: schema-18 JSON exports predate the
            # account visibility flag. Imported accounts remain visible by default.
            if table == "finance_accounts" and "hidden" in columns and "hidden" not in item:
                legacy_columns = set(columns) - {"hidden"}
                if set(item) == legacy_columns:
                    item["hidden"] = 0
            if set(item) != set(columns):
                error("Структура финансовой записи не соответствует таблице " + table)
            if any(isinstance(value, (dict, list)) for value in item.values()):
                error("Финансовые поля должны содержать только скалярные значения: " + table)
            ident_value = item.get("id")
            if not isinstance(ident_value, str) or not ident_value or ident_value in seen_ids:
                error("Пустой или повторяющийся ID в таблице " + table)
            seen_ids.add(ident_value)
            checked.append(tuple(item[column] for column in columns))
        prepared[table] = (columns, checked)

    # Delete children before parents; all inserts occur after the graph has
    # already been restored, so finance_operations.node_id can be validated.
    for table in (
        "finance_operations",
        "finance_import_rows",
        "finance_reconciliations",
        "finance_budgets",
        "finance_categories",
        "finance_accounts",
    ):
        conn.execute("DELETE FROM " + table)

    for table in TABLES:
        columns, rows = prepared[table]
        if not rows:
            continue
        names = ",".join('"' + column.replace('"', '""') + '"' for column in columns)
        placeholders = ",".join("?" for _ in columns)
        try:
            conn.executemany(
                "INSERT INTO " + table + " (" + names + ") VALUES (" + placeholders + ")",
                rows,
            )
        except sqlite3.IntegrityError as exc:
            error("Нарушена целостность финансовых данных в " + table + ": " + str(exc))

    return {table: len(prepared[table][1]) for table in TABLES}
