from __future__ import annotations
import sys
from pathlib import Path
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from starlette.testclient import TestClient
from lifegraph import db, cloud_sync as sync
from lifegraph.app import create_app
from lifegraph.config import Config
from lifegraph.modules import finance

def account(key,name,opening=0):
    return {"id":key,"name":name,"opening":opening,"archived":False}

def expense(key, cents=150):
    return {"id":key,"date":"2026-12-03","kind":"expense","amount":cents,"account_id":"a","category_id":"default_food","note":"Хлеб"}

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
        assert save("operations",{**expense("bad2"),"kind":"income"}).status_code==400
        assert save("operations",{**expense("bad3"),"kind":"transfer","target_id":"a"}).status_code==400
        assert save("operations",{**expense("transfer",500),"kind":"transfer","target_id":"b","category_id":None}).status_code==200
        st=c.get(url).json()
        assert len(st["operations"])==2 and st["operations"][0]["amount"]==1234
        assert "finance" not in c.get("/api/state").json()
        old=st["operations"][0]
        assert save("operations",{"id":"one","delete":True,"revision":old["revision"]}).status_code==200
        assert len(c.get(url).json()["operations"])==1

def test_independent_finance_changes_merge_with_graph(tmp_path):
    a,b=Config(tmp_path/"home"),Config(tmp_path/"work")
    folder=tmp_path/"cloud";folder.mkdir()
    db.migrate(a)
    with db.session(a) as c:
        finance.mutate(c,"accounts",account("a","Карта",10000))
    def ex(cfg,**kw):
        sync.configure(cfg,folder)
        with sync.local_lock(cfg):
            sync.synchronize(cfg,folder,"finance-test-password",cfg.data_dir.name,**kw)
    ex(a,initialize=True);ex(b)
    with db.session(a) as c: finance.mutate(c,"operations",expense("home",123))
    with db.session(b) as c:
        finance.mutate(c,"operations",expense("work",456))
        c.execute("INSERT INTO nodes(id,type,title,description,tags,created,updated,props) VALUES ('g','element','Граф','','[]',1,1,'{}')")
    ex(a);ex(b);ex(a)
    for cfg in (a,b):
        with db.reader(cfg) as c:
            assert {x["id"] for x in finance.state(c)["operations"]}=={"home","work"}
            assert c.execute("SELECT title FROM nodes WHERE id='g'").fetchone()[0]=="Граф"
