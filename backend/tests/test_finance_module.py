from __future__ import annotations
import sys
import sqlite3
from pathlib import Path
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from starlette.testclient import TestClient
from lifegraph.app import create_app
from lifegraph.config import Config
from lifegraph.modules import finance
from lifegraph import db

def account(key,name,opening=0):
    return {"id":key,"name":name,"opening":opening,"archived":False}

def expense(key, cents=150):
    return {"id":key,"date":"2026-12-03","kind":"expense","amount":cents,"account_id":"a","category_id":"rule_exp_pitanie","note":"Хлеб"}

def test_income_operations_do_not_require_a_category(tmp_path):
    cfg=Config(tmp_path/"data")
    with TestClient(create_app(cfg,static_dir=tmp_path/"none")) as client:
        url="/api/modules/finance"
        assert client.post(url+"/accounts",json=account("income_account","Основной счёт")).status_code==200
        income={
            "id":"uncategorized_income","date":"2026-12-08","kind":"income",
            "amount":125000,"account_id":"income_account","note":"Заработная плата",
        }
        saved=client.post(url+"/operations",json=income)
        assert saved.status_code==200,saved.text
        assert saved.json()["category_id"] is None

        expense_without_category={
            "id":"expense_without_category","date":"2026-12-08","kind":"expense",
            "amount":2500,"account_id":"income_account","note":"Покупка",
        }
        rejected=client.post(url+"/operations",json=expense_without_category)
        assert rejected.status_code==400
        assert "категори" in rejected.json()["error"].lower()

        expense_with_category={
            **expense_without_category,"id":"expense_with_category",
            "category_id":"rule_exp_pitanie",
        }
        accepted=client.post(url+"/operations",json=expense_with_category)
        assert accepted.status_code==200,accepted.text
        state=client.get(url).json()
        operations={item["id"]:item for item in state["operations"]}
        assert operations["uncategorized_income"]["category_id"] is None
        assert operations["expense_with_category"]["category_id"]=="rule_exp_pitanie"


def test_category_catalog_migration_merges_duplicates_and_preserves_links(tmp_path):
    database=tmp_path/"category-migration.db"
    conn=sqlite3.connect(database)
    try:
        conn.execute("PRAGMA foreign_keys=ON")
        conn.executescript("""
            CREATE TABLE finance_categories(
                id TEXT PRIMARY KEY, name TEXT NOT NULL, kind TEXT NOT NULL,
                archived INTEGER NOT NULL, revision TEXT NOT NULL
            );
            CREATE TABLE finance_operations(
                id TEXT PRIMARY KEY, category_id TEXT REFERENCES finance_categories(id)
            );
            CREATE TABLE finance_budgets(
                id TEXT PRIMARY KEY, category_id TEXT NOT NULL REFERENCES finance_categories(id)
            );
            INSERT INTO finance_categories VALUES
                ('finc_old','Питание','expense',0,'r0'),
                ('rule_exp_pitanie','Питание','expense',0,'r1'),
                ('rule_inc_pitanie','Питание','income',0,'r2');
            INSERT INTO finance_operations VALUES
                ('expense_op','finc_old'),('income_op','rule_inc_pitanie');
            INSERT INTO finance_budgets VALUES ('budget','rule_inc_pitanie');
        """)
        migration=Path(__file__).resolve().parents[1]/"lifegraph"/"migrations"/"015_finance_category_catalog.sql"
        conn.executescript("BEGIN;\n"+migration.read_text(encoding="utf-8")+"\nCOMMIT;")
        categories=conn.execute("SELECT id,name FROM finance_categories").fetchall()
        assert categories==[("rule_exp_pitanie","Питание")]
        assert {row[0] for row in conn.execute("SELECT category_id FROM finance_operations")}=={"rule_exp_pitanie"}
        assert conn.execute("SELECT category_id FROM finance_budgets WHERE id='budget'").fetchone()[0]=="rule_exp_pitanie"
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("INSERT INTO finance_categories VALUES ('duplicate','Питание','expense',0,'r3')")
    finally:
        conn.close()


def test_separate_category_migration_preserves_operation_and_account_balances(tmp_path):
    conn=sqlite3.connect(tmp_path/"separate-category-migration.db")
    conn.row_factory=sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    try:
        conn.executescript("""
            CREATE TABLE finance_categories(
                id TEXT PRIMARY KEY, name TEXT NOT NULL, kind TEXT NOT NULL,
                archived INTEGER NOT NULL, revision TEXT NOT NULL
            );
            CREATE UNIQUE INDEX finance_categories_name_unique
                ON finance_categories(trim(name) COLLATE NOCASE);
            CREATE TABLE finance_operations(
                id TEXT PRIMARY KEY, date TEXT NOT NULL, kind TEXT NOT NULL,
                amount INTEGER NOT NULL, account_id TEXT NOT NULL, target_id TEXT,
                category_id TEXT REFERENCES finance_categories(id), note TEXT NOT NULL,
                node_id TEXT, revision TEXT NOT NULL, sequence INTEGER NOT NULL
            );
            CREATE TABLE finance_budgets(
                id TEXT PRIMARY KEY, category_id TEXT NOT NULL REFERENCES finance_categories(id)
            );
            INSERT INTO finance_categories VALUES
                ('rule_exp_korrektirovka','Корректировка','expense',0,'expense-revision'),
                ('default_salary','Заработная плата','income',1,'salary-revision'),
                ('rule_exp_pitanie','Питание','expense',0,'food-revision');
        """)
        operations=[]
        for i in range(38):
            operations.append((f"income_adjust_{i}","2026-01-01","income",1000,"a",None,
                               "rule_exp_korrektirovka",f"Доход {i}",None,f"rev-{i}",i+1))
        for i in range(7):
            operations.append((f"income_salary_{i}","2026-01-02","income",5000,"a",None,
                               "default_salary",f"Зарплата {i}",None,f"salary-{i}",i+1))
        for i in range(3):
            operations.append((f"expense_food_{i}","2026-01-03","expense",200,"a",None,
                               "rule_exp_pitanie",f"Продукты {i}",None,f"food-{i}",i+1))
        operations.append(("expense_adjustment","2026-01-04","expense",100,"a",None,
                           "rule_exp_korrektirovka","Расходная корректировка",None,"expense-correction",1))
        conn.executemany(
            "INSERT INTO finance_operations VALUES (?,?,?,?,?,?,?,?,?,?,?)", operations
        )
        before_rows=[dict(row) for row in conn.execute("SELECT * FROM finance_operations ORDER BY id")]
        accounts=[{"id":"a","opening":100000,"opening_verified":1}]
        before_balances=finance.ledger_calculations(accounts,before_rows,[],today="2026-12-09")

        migration=Path(__file__).resolve().parents[1]/"lifegraph"/"migrations"/"018_finance_separate_category_kinds.sql"
        conn.executescript("BEGIN;\n"+migration.read_text(encoding="utf-8")+"\nCOMMIT;")

        after_rows=[dict(row) for row in conn.execute("SELECT * FROM finance_operations ORDER BY id")]
        after_balances=finance.ledger_calculations(accounts,after_rows,[],today="2026-12-09")
        assert before_balances[0]==after_balances[0]
        assert before_balances[1]==after_balances[1]

        before_by_id={row["id"]:row for row in before_rows}
        after_by_id={row["id"]:row for row in after_rows}
        assert set(before_by_id)==set(after_by_id)
        for operation_id,before in before_by_id.items():
            after=after_by_id[operation_id]
            assert {k:v for k,v in before.items() if k!="category_id"} == {
                k:v for k,v in after.items() if k!="category_id"
            }
        assert conn.execute(
            "SELECT COUNT(*) FROM finance_operations WHERE kind='income' AND category_id='rule_inc_korrektirovka'"
        ).fetchone()[0]==38
        assert conn.execute(
            "SELECT COUNT(*) FROM finance_operations WHERE kind='expense' AND category_id='rule_exp_korrektirovka'"
        ).fetchone()[0]==1
        assert conn.execute(
            "SELECT archived FROM finance_categories WHERE id='default_salary'"
        ).fetchone()[0]==0
        # The composite unique index allows identical labels across the two catalogs.
        conn.execute(
            "INSERT INTO finance_categories VALUES ('income_food','Питание','income',0,'new-income-food')"
        )
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO finance_categories VALUES ('duplicate_income_food','Питание','income',0,'duplicate')"
            )
    finally:
        conn.close()


def test_categories_are_separate_by_kind_and_user_managed(tmp_path):
    cfg=Config(tmp_path/"data")
    expected_expenses={
        "Питание","Дети","Родители","Бензин","Бытовые расходы","Строительство",
        "Коммунальные расходы","Одежда","Красота и Здоровье","Дом. Животные",
        "Ремонт и обслуживание машин","OZON","Развлечения и праздники, подарки",
        "Самообразование","Связь и интернет","Услуги","Вывод в наличные",
        "Наличные","Корректировка",
    }
    with TestClient(create_app(cfg,static_dir=tmp_path/"none")) as client:
        url="/api/modules/finance"
        state=client.get(url).json()
        categories=state["categories"]
        active_expenses=[x for x in categories if x["kind"]=="expense" and not x["archived"]]
        active_income=[x for x in categories if x["kind"]=="income" and not x["archived"]]
        assert {x["name"] for x in active_expenses}==expected_expenses
        assert "Заработная плата" in {x["name"] for x in active_income}
        created=client.post(url+"/categories",json={
            "id":"category_gifts","name":"Подарки","kind":"expense","archived":False,
        })
        assert created.status_code==200,created.text
        category=created.json()
        assert category["kind"]=="expense"
        wrong_kind_update=client.post(url+"/categories",json={
            "id":"category_gifts","revision":category["revision"],
            "name":"Подарки","kind":"income","archived":False,
        })
        assert wrong_kind_update.status_code==400

        # The same visible name is valid in the independent income catalog.
        income_category=client.post(url+"/categories",json={
            "id":"category_income_gifts","name":"Подарки","kind":"income","archived":False,
        })
        assert income_category.status_code==200,income_category.text
        assert income_category.json()["kind"]=="income"

        duplicate=client.post(url+"/categories",json={
            "id":"category_gifts_duplicate","name":"подарки","kind":"expense","archived":False,
        })
        assert duplicate.status_code==400

        assert client.post(url+"/accounts",json=account("a","Карта",10000)).status_code==200
        expense_item={
            "id":"gift_expense","date":"2026-12-03","kind":"expense","amount":1500,
            "account_id":"a","category_id":"category_gifts","note":"Подарок",
        }
        income_item={
            "id":"gift_income","date":"2026-12-03","kind":"income","amount":2500,
            "account_id":"a","category_id":"category_income_gifts","note":"Возврат за подарок",
        }
        assert client.post(url+"/operations",json=expense_item).status_code==200
        assert client.post(url+"/operations",json=income_item).status_code==200
        assert client.post(url+"/operations",json={
            **income_item,"id":"wrong_income_category","category_id":"category_gifts",
        }).status_code==400
        assert client.post(url+"/operations",json={
            **expense_item,"id":"wrong_expense_category","category_id":"category_income_gifts",
        }).status_code==400

        renamed=client.post(url+"/categories",json={
            "id":"category_gifts","revision":category["revision"],
            "name":"Подарки и возвраты","kind":"expense","archived":False,
        })
        assert renamed.status_code==200,renamed.text
        assert renamed.json()["id"]=="category_gifts"
        state=client.get(url).json()
        names={(x["kind"],x["name"]) for x in state["categories"]}
        assert ("expense","Подарки и возвраты") in names
        assert ("income","Подарки") in names
        operations={x["id"]:x for x in state["operations"]}
        assert operations["gift_expense"]["category_id"]=="category_gifts"
        assert operations["gift_income"]["category_id"]=="category_income_gifts"
        counts={x["id"]:x["usage_count"] for x in state["categories"]}
        assert counts["category_gifts"]==1 and counts["category_income_gifts"]==1

        archived=client.post(url+"/categories",json={
            "id":"category_gifts","revision":renamed.json()["revision"],
            "name":"Подарки и возвраты","kind":"expense","archived":True,
        })
        assert archived.status_code==200
        assert client.post(url+"/operations",json={
            **expense_item,"id":"archived_category_operation","date":"2026-12-04",
        }).status_code==400
        assert client.post(url+"/categories",json={
            "id":"category_gifts","revision":archived.json()["revision"],"delete":True,
        }).status_code==400

        unused=client.post(url+"/categories",json={
            "id":"category_unused","name":"Временная категория","kind":"expense","archived":False,
        })
        assert unused.status_code==200
        deleted=client.post(url+"/categories",json={
            "id":"category_unused","revision":unused.json()["revision"],"delete":True,
        })
        assert deleted.status_code==200
        after=client.get(url).json()
        assert all(x["id"]!="category_unused" for x in after["categories"])
        assert any(x["id"]=="category_gifts" and x["archived"] for x in after["categories"])
        assert len(after["operations"])==2


def test_finance_api(tmp_path):
    cfg=Config(tmp_path/"data")
    with TestClient(create_app(cfg,static_dir=tmp_path/"none")) as c:
        url="/api/modules/finance"
        assert c.get("/api/modules").json()[0]["id"]=="finance"
        def save(kind,data): return c.post(url+"/"+kind,json=data)
        assert save("accounts",account("a","Карта",10000)).status_code==200
        assert save("accounts",account("b","Наличные")).status_code==200
        assert save("operations",expense("one",1234)).status_code==200
        assert save("operations",expense("one",1234)).status_code==200
        assert save("operations",expense("one",100)).status_code==400
        assert save("operations",expense("bad",1.01)).status_code==400
        assert save("operations",{**expense("same_category_income"),"kind":"income","category_id":None}).status_code==200
        assert save("operations",{**expense("bad3"),"kind":"transfer","target_id":"a"}).status_code==400
        assert save("operations",{**expense("transfer",500),"kind":"transfer","target_id":"b","category_id":None}).status_code==200
        st=c.get(url).json()
        assert len(st["operations"])==3 and st["operations"][0]["amount"]==1234
        assert "finance" not in c.get("/api/state").json()
        old=st["operations"][0]
        assert save("operations",{"id":"one","delete":True,"revision":old["revision"]}).status_code==200
        assert len(c.get(url).json()["operations"])==2

def test_account_delete_requires_no_operations_or_reconciliation(tmp_path):
    cfg=Config(tmp_path/"data")
    with TestClient(create_app(cfg,static_dir=tmp_path/"none")) as c:
        url="/api/modules/finance"
        def save(kind,data): return c.post(url+"/"+kind,json=data)

        unused=save("accounts",account("unused","Пустой счёт",2500)).json()
        deleted=save("accounts",{"id":"unused","revision":unused["revision"],"delete":True})
        assert deleted.status_code==200
        assert all(x["id"]!="unused" for x in c.get(url).json()["accounts"])

        assert save("accounts",account("a","Основной")).status_code==200
        assert save("accounts",account("b","Счёт-получатель")).status_code==200
        assert save("operations",expense("linked",100)).status_code==200
        assert save("operations",{
            "id":"transfer","date":"2026-12-03","kind":"transfer","amount":50,
            "account_id":"a","target_id":"b","category_id":None,"note":"Перевод",
        }).status_code==200
        state=c.get(url).json()
        revisions={x["id"]:x["revision"] for x in state["accounts"]}
        assert save("accounts",{"id":"a","revision":revisions["a"],"delete":True}).status_code==400
        assert save("accounts",{"id":"b","revision":revisions["b"],"delete":True}).status_code==400
        assert {x["id"] for x in c.get(url).json()["accounts"]}=={"a","b"}

        reconciled=save("accounts",account("checked","Сверенный счёт")).json()
        checkpoint=save("reconcile",{"id":"checked","date":"2026-12-04","amount":12345})
        assert checkpoint.status_code==200
        blocked=save("accounts",{"id":"checked","revision":reconciled["revision"],"delete":True})
        assert blocked.status_code==400
        assert any(x["id"]=="checked" for x in c.get(url).json()["accounts"])


def test_account_hidden_flag_is_independent_from_archive_and_preserves_operations(tmp_path):
    cfg=Config(tmp_path/"data")
    with TestClient(create_app(cfg,static_dir=tmp_path/"none")) as client:
        url="/api/modules/finance"
        def save(kind,data): return client.post(url+"/"+kind,json=data)

        created=save("accounts",account("hidden_account","Резервный счёт",25000)|{"hidden":True})
        assert created.status_code==200,created.text
        hidden=created.json()
        assert hidden["hidden"]==1
        assert hidden["archived"]==0

        operation={**expense("hidden_account_operation",1200),"account_id":"hidden_account"}
        assert save("operations",operation).status_code==200
        state=client.get(url).json()
        saved=next(item for item in state["accounts"] if item["id"]=="hidden_account")
        assert saved["hidden"]==1
        assert saved["current_balance"]==23800
        assert any(item["id"]=="hidden_account_operation" for item in state["operations"])

        visible=save("accounts",{
            "id":"hidden_account","revision":hidden["revision"],
            "name":"Резервный счёт","opening":25000,"opening_verified":True,
            "account_type":"bank","hidden":False,"archived":False,
        })
        assert visible.status_code==200,visible.text
        restored=next(item for item in client.get(url).json()["accounts"] if item["id"]=="hidden_account")
        assert restored["hidden"]==0
        assert restored["archived"]==0
        assert restored["current_balance"]==23800


def test_legacy_finance_json_without_hidden_restores_accounts_as_visible(tmp_path):
    cfg=Config(tmp_path/"data")
    with TestClient(create_app(cfg,static_dir=tmp_path/"none")) as client:
        url="/api/modules/finance"
        assert client.post(url+"/accounts",json=account("legacy_account","Старый счёт",5000)).status_code==200
        with db.session(cfg) as conn:
            payload=finance.export_data(conn)
        for item in payload["tables"]["finance_accounts"]:
            item.pop("hidden",None)
        with db.session(cfg) as conn:
            finance.replace_export_data(conn,payload)
        restored=next(item for item in client.get(url).json()["accounts"] if item["id"]=="legacy_account")
        assert restored["hidden"]==0


def test_finance_account_purpose_and_monthly_budget(tmp_path):
    cfg=Config(tmp_path/"data")
    with TestClient(create_app(cfg,static_dir=tmp_path/"none")) as client:
        url="/api/modules/finance"
        def save(kind,data): return client.post(url+"/"+kind,json=data)
        deposit=account("deposit","Вклад Т-Банк",55000000)|{"account_type":"deposit"}
        assert save("accounts",deposit).status_code==200
        assert save("accounts",account("cash","Наличные",500000)|{"account_type":"cash"}).status_code==200
        state=client.get(url).json()
        accounts={x["id"]:x for x in state["accounts"]}
        assert accounts["deposit"]["account_type"]=="deposit"
        assert accounts["cash"]["account_type"]=="cash"
        assert all("account_type" in x for x in state["accounts"])

        budget={"id":"food_2026_03","period":"2026-03","category_id":"rule_exp_pitanie","amount":3500000}
        created=save("budgets",budget)
        assert created.status_code==200,created.text
        item=created.json()
        assert item["period"]=="2026-03" and item["amount"]==3500000
        changed=save("budgets",budget|{"amount":4000000,"revision":item["revision"]})
        assert changed.status_code==200,changed.text
        state=client.get(url).json()
        assert len(state["budgets"])==1
        assert state["budgets"][0]["amount"]==4000000
        assert save("budgets",budget|{"id":"bad_period","period":"2026-13"}).status_code==400
        income_budget=save("budgets",budget|{"id":"income_budget","category_id":"rule_inc_korrektirovka"})
        assert income_budget.status_code==400
        assert len(client.get(url).json()["budgets"])==1
        assert save("budgets",{"id":item["id"],"revision":changed.json()["revision"],"delete":True}).status_code==200
        assert client.get(url).json()["budgets"]==[]


def test_finance_import_atomic_idempotent(tmp_path):
    cfg=Config(tmp_path/"data")
    with TestClient(create_app(cfg,static_dir=tmp_path/"none")) as c:
        url="/api/modules/finance"
        raw={"row":2,"date":"2026-01-03","category":"Питание","note":"Хлеб","amount":100,"type":"Расход","account":"Карта"}
        data={"format":"lifegraph-finance-import","version":1,"currency":"RUB","source":"test_import",
              "accounts":[account("a","Карта")],
              "categories":[{"id":"food","name":"Питание","kind":"expense"}],
              "rows":[{"raw":raw,"operation":expense("unused",100)|{"date":raw["date"],"category_id":"food"},"reason":""},
                      {"raw":raw|{"row":3,"type":"Перевод"},"operation":None,"reason":"Уточнить"}]}
        assert c.post(url+"/import",json=data).json()=={"added":1,"pending":1,"skipped":0}
        assert c.post(url+"/import",json=data).json()=={"added":0,"pending":0,"skipped":2}
        state=c.get(url).json()
        assert len(state["operations"])==1 and len(state["imports"])==2 and state["accounts"][0]["opening_verified"]==0
        assert state["operations"][0]["category_id"]=="rule_exp_pitanie"
        bad={**data,"rows":[{"raw":raw|{"amount":101},"operation":None,"reason":"Изменено"}]}
        assert c.post(url+"/import",json=bad).status_code==400
        assert c.get(url).json()==state
        pending=state["imports"][1]
        assert c.post(url+"/resolve",json={"id":pending["id"],"operation":expense("unused",100)|{"date":raw["date"]}}).status_code==200
        assert len(c.get(url).json()["operations"])==2
        assert c.post(url+"/resolve",json={"id":pending["id"],"operation":expense("unused",100)|{"date":raw["date"]}}).status_code==400



def test_imported_income_rows_are_posted_from_source_type(tmp_path):
    cfg=Config(tmp_path/"data")
    with TestClient(create_app(cfg,static_dir=tmp_path/"none")) as client:
        url="/api/modules/finance"
        assert client.post(url+"/accounts",json=account("alpha","Альфа")).status_code==200
        rows=[]
        for number,date,amount,note,category in (
            (1,"2026-03-01",125000,"Поступление",""),
            (2,"2026-03-02",75000,"Корректировка остатка","Корректировка"),
        ):
            rows.append({"raw":{
                "row":number,"date":date,"category":category,
                "note":note,"amount":amount,"type":"Доход","account":"Карта 3",
            },"operation":None,"reason":"Исходная строка помечена как доход"})
        rows.append({"raw":{
            "row":3,"date":"2026-03-03","category":"Продукты",
            "note":"Покупка","amount":5000,"type":"Расход","account":"Карта 3",
        },"operation":None,"reason":"Ожидает отдельного разбора"})
        rows.append({"raw":{
            "row":10,"date":"2026-01-15","category":"","note":"ЗП",
            "amount":100000,"type":"Доход","account":"Карта 3",
        },"operation":{
            "id":"salary","date":"2026-01-15","kind":"income","amount":100000,
            "account_id":"alpha","category_id":"rule_inc_korrektirovka","note":"ЗП",
        },"reason":""})
        payload={
            "format":"lifegraph-finance-import","version":1,"currency":"RUB",
            "source":"income-source-type-test",
            "accounts":[account("alpha","Альфа")],
            "categories":[{"id":"rule_inc_korrektirovka","name":"Корректировка","kind":"income"}],
            "rows":rows,
        }
        imported=client.post(url+"/import",json=payload)
        assert imported.status_code==200,imported.text
        assert imported.json()=={"added":1,"pending":3,"skipped":0}

        posted=client.post(url+"/resolve_income",json={"account_map":{"Карта 3":"alpha"}})
        assert posted.status_code==200,posted.text
        assert posted.json()=={"processed":2,"skipped":0,"skipped_by_account":{},"skipped_by_category":{}}

        state=client.get(url).json()
        assert len(state["operations"])==3
        assert sum(x["amount"] for x in state["operations"])==300000
        assert all(x["kind"]=="income" for x in state["operations"])
        assert {x["note"] for x in state["operations"]}=={"ЗП","Поступление","Корректировка остатка"}
        posted={x["note"]:x for x in state["operations"]}
        assert posted["Поступление"]["category_id"] is None
        assert posted["Корректировка остатка"]["category_id"] is None
        category=next(x for x in state["categories"] if x["name"]=="Корректировка")
        assert category["kind"] in ("income","expense")
        assert state["accounts"][0]["current_balance"]==300000
        pending=[x for x in state["imports"] if not x["operation_id"]]
        assert len(pending)==1 and pending[0]["raw"]["type"]=="Расход"
        assert client.post(url+"/resolve_income",json={"account_map":{"Карта 3":"alpha"}}).json()=={"processed":0,"skipped":0,"skipped_by_account":{},"skipped_by_category":{}}


def test_operation_balances_use_stable_day_order_and_transfers(tmp_path):
    cfg=Config(tmp_path/"data")
    with TestClient(create_app(cfg,static_dir=tmp_path/"none")) as c:
        url="/api/modules/finance"
        def save(kind,data): return c.post(url+"/"+kind,json=data)
        assert save("accounts",account("a","Основная карта",1_000_000)).status_code==200
        assert save("accounts",account("b","Накопления",200_000)).status_code==200
        date="2026-03-03"
        book={"id":"book","date":date,"kind":"expense","amount":120_000,
              "account_id":"a","category_id":"rule_exp_pitanie","note":"Книга"}
        salary={"id":"salary","date":date,"kind":"income","amount":500_000,
                "account_id":"a","category_id":"rule_inc_korrektirovka","note":"Доход"}
        transfer={"id":"move","date":date,"kind":"transfer","amount":100_000,
                  "account_id":"a","target_id":"b","category_id":None,"note":"Перевод"}
        assert save("operations",book).status_code==200
        assert save("operations",salary).status_code==200
        assert save("operations",transfer).status_code==200

        state=c.get(url).json()
        ops={x["id"]:x for x in state["operations"]}
        assert [ops[x]["sequence"] for x in ("book","salary","move")]==[1,2,3]
        assert ops["book"]["balance_after"]==880_000
        assert ops["salary"]["balance_after"]==1_380_000
        assert ops["move"]["balance_after"]==1_280_000
        assert ops["move"]["target_balance_after"]==300_000
        accounts={x["id"]:x for x in state["accounts"]}
        assert accounts["a"]["current_balance"]==1_280_000
        assert accounts["b"]["current_balance"]==300_000

        # A newly recorded transaction on the same date follows the existing order.
        later={"id":"later","date":date,"kind":"expense","amount":50_000,
               "account_id":"a","category_id":"rule_exp_pitanie","note":"Позже"}
        assert save("operations",later).status_code==200
        updated=c.get(url).json()
        rows={x["id"]:x for x in updated["operations"]}
        assert rows["later"]["sequence"]==4
        assert rows["later"]["balance_after"]==1_230_000


def test_balance_reconciliation_preserves_ledger(tmp_path):
    cfg=Config(tmp_path/"data")
    with TestClient(create_app(cfg,static_dir=tmp_path/"none")) as c:
        url="/api/modules/finance"
        assert c.post(url+"/accounts",json=account("a","Карта",0)|{"opening_verified":False}).status_code==200
        assert c.post(url+"/operations",json=expense("old",100)).status_code==200
        before=c.get(url).json()
        payload={"id":"a","date":"2026-12-03","amount":123456}
        response=c.post(url+"/reconcile",json=payload)
        assert response.status_code==200,response.text
        check=response.json()
        assert check["amount"]==123456 and check["included_ids"]==["old"]
        after=c.get(url).json()
        assert [
            {k:v for k,v in item.items() if k not in ("balance_after","target_balance_after")}
            for item in after["operations"]
        ] == [
            {k:v for k,v in item.items() if k not in ("balance_after","target_balance_after")}
            for item in before["operations"]
        ]
        # The checkpoint is the actual balance after the already-recorded transaction.
        assert after["operations"][0]["balance_after"]==123456
        assert after["accounts"][0]["current_balance"]==123456
        assert c.post(url+"/operations",json=expense("new",200)).status_code==200
        after_new=c.get(url).json()
        assert after_new["reconciliations"][0]==check
        balances={x["id"]:x["balance_after"] for x in after_new["operations"]}
        assert balances["old"]==123456
        assert balances["new"]==123256
        assert after_new["accounts"][0]["current_balance"]==123256
        assert c.post(url+"/reconcile",json=payload).status_code==400
        assert c.post(url+"/reconcile",json={**payload,"revision":check["revision"],"amount":123256}).status_code==200



def test_ai_context_is_read_only_and_contains_only_aggregated_finance_data(tmp_path):
    cfg=Config(tmp_path/"data")
    with TestClient(create_app(cfg,static_dir=tmp_path/"none")) as client:
        url="/api/modules/finance"
        assert client.post(url+"/accounts",json=account("ai_account","Основная карта",10000)).status_code==200
        assert client.post(url+"/operations",json={
            "id":"ai_expense","date":"2026-12-03","kind":"expense","amount":1500,
            "account_id":"ai_account","category_id":"rule_exp_pitanie","note":"Личная заметка не должна попасть в AI-контекст",
        }).status_code==200
        assert client.post(url+"/operations",json={
            "id":"ai_income","date":"2026-12-05","kind":"income","amount":5000,
            "account_id":"ai_account","note":"Заработная плата",
        }).status_code==200
        assert client.post(url+"/budgets",json={
            "id":"ai_food_budget","period":"2026-12","category_id":"rule_exp_pitanie","amount":2000,
        }).status_code==200

        with db.reader(cfg) as conn:
            before=conn.total_changes
            context=finance.ai_context(conn,"2026-12")
            after=conn.total_changes

    assert before==after
    assert context["source"]=="finance_module"
    assert context["currency"]=="RUB"
    assert context["period_flow"]=={
        "income_minor":5000,"expenses_minor":1500,"net_flow_minor":3500,"transfers_excluded":True,
    }
    assert context["cash_and_bank"]=={
        "confirmed_amount_minor":13500,"account_count":1,"complete":True,
    }
    assert context["expenses_by_category"]==[{"category":"Питание","amount_minor":1500}]
    assert context["budgets"]==[{
        "category":"Питание","planned_minor":2000,"actual_minor":1500,"remaining_minor":500,
    }]
    assert "Личная заметка" not in repr(context)
    assert "чистого капитала" in " ".join(context["limitations"])


def test_ai_context_rejects_invalid_period():
    with pytest.raises(ValueError,match="ГГГГ-ММ"):
        finance.ai_context(None,"2026-13")


def test_manual_deposit_interest_is_recorded_as_income_on_deposit_account(tmp_path):
    cfg=Config(tmp_path/"data")
    with TestClient(create_app(cfg,static_dir=tmp_path/"none")) as client:
        url="/api/modules/finance"
        deposit=account("interest_deposit","Накопительный вклад",1_000_000)|{"account_type":"deposit"}
        created=client.post(url+"/accounts",json=deposit)
        assert created.status_code==200,created.text

        state=client.get(url).json()
        category=next(
            (item for item in state["categories"] if item["id"]=="rule_inc_deposit_interest"),
            None,
        )
        assert category is not None
        assert category["name"]=="Проценты по вкладам"
        assert category["kind"]=="income"
        assert category["archived"]==0

        operation={
            "id":"manual_deposit_interest",
            "date":"2026-12-10",
            "kind":"income",
            "amount":12_345,
            "account_id":"interest_deposit",
            "category_id":category["id"],
            "note":"Проценты по вкладу",
        }
        saved=client.post(url+"/operations",json=operation)
        assert saved.status_code==200,saved.text

        after=client.get(url).json()
        account_row=next(item for item in after["accounts"] if item["id"]=="interest_deposit")
        saved_operation=next(item for item in after["operations"] if item["id"]==operation["id"])
        assert account_row["current_balance"]==1_012_345
        assert saved_operation["kind"]=="income"
        assert saved_operation["amount"]==12_345
        assert saved_operation["category_id"]=="rule_inc_deposit_interest"
        assert saved_operation["balance_after"]==1_012_345
