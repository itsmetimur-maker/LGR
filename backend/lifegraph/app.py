"""HTTP-сервер LifeGraph (Starlette — ядро FastAPI).

Все адреса API начинаются с /api, остальное — файлы интерфейса из папки frontend/.
Сервер по умолчанию доступен только с этого компьютера (127.0.0.1).
"""
from __future__ import annotations

import json
import logging
import io
import sqlite3
import time
from contextlib import asynccontextmanager
from pathlib import Path

from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException
from starlette.middleware import Middleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from . import VERSION, db, device, repo
from .auth import AuthError, AuthRateLimitError, LocalAuth, LocalAuthMiddleware
from .ai import kb, memory
from . import modules, exchange
from .ai.assistant import AIUnavailable, Assistant
from .ai.ollama import OllamaCancelled, OllamaError
from .catalog import EDGE_TYPES, NODE_TYPES
from .config import Config, default_data_dir, frontend_dir

log = logging.getLogger("lifegraph")

class NoCacheStatic(StaticFiles):
    """Файлы интерфейса без кэша браузера: после обновления программы сразу видна новая версия."""
    async def get_response(self, path, scope):
        resp = await super().get_response(path, scope)
        resp.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
        return resp


def create_app(cfg: Config | None = None, static_dir: Path | None = None, assistant: Assistant | None = None, *, cloud_sync_enabled: bool = False) -> Starlette:
    cfg = cfg or Config(default_data_dir())
    static_dir = static_dir or frontend_dir()
    ai = assistant or Assistant(cfg)
    auth = LocalAuth(cfg)

    @asynccontextmanager
    async def lifespan(app):
        applied = db.migrate(cfg)
        if applied:
            log.info("Применены миграции: %s", ", ".join(applied))
        b = db.daily_backup(cfg)
        if b:
            log.info("Резервная копия: %s", b.name)
        try:
            yield
        finally:
            app.state.graceful_shutdown = True

    # ------------------------------------------------------------ помощники
    async def body(request: Request):
        try:
            return await request.json()
        except (json.JSONDecodeError, UnicodeDecodeError):
            raise HTTPException(400, "Тело запроса — не JSON") from None

    def ok(data=None, status=200):
        return JSONResponse(data if data is not None else {"ok": True}, status_code=status)

    # ------------------------------------------------------------ локальная защита
    async def auth_status(request):
        token = request.headers.get("x-lgr-session", "")
        return ok({"enabled": auth.enabled, "authenticated": auth.is_authenticated(token)})

    async def auth_login(request):
        data = await body(request)
        password = data.get("password") if isinstance(data, dict) else None
        try:
            token = auth.login(password)
        except AuthRateLimitError as exc:
            raise HTTPException(429, str(exc)) from None
        except AuthError as exc:
            raise HTTPException(401, str(exc)) from None
        return ok({"token": token, "enabled": True})

    async def auth_setup(request):
        data = await body(request)
        data = data if isinstance(data, dict) else {}
        try:
            token = auth.setup(data.get("password"), data.get("confirmation"))
        except AuthError as exc:
            raise HTTPException(400, str(exc)) from None
        return ok({"token": token, "enabled": True})

    async def auth_change_password(request):
        data = await body(request)
        data = data if isinstance(data, dict) else {}
        try:
            token = auth.change_password(
                data.get("currentPassword"),
                data.get("password"),
                data.get("confirmation"),
            )
        except AuthError as exc:
            raise HTTPException(400, str(exc)) from None
        return ok({"token": token, "enabled": True})

    async def auth_disable(request):
        data = await body(request)
        data = data if isinstance(data, dict) else {}
        try:
            auth.disable(data.get("password"))
        except AuthError as exc:
            raise HTTPException(400, str(exc)) from None
        return ok({"enabled": False})

    async def auth_lock(request):
        auth.lock_all()
        return ok({"locked": True})

    def write(fn):
        """Выполнить изменение в транзакции; ошибки данных — 400 с текстом."""
        try:
            with db.session(cfg) as conn:
                result = fn(conn)
            return result
        except repo.ValidationError as e:
            raise HTTPException(400, str(e)) from None

    # ------------------------------------------------------------ служебные
    async def health(request):
        return ok({"ok": True, "app": "LifeGraph", "version": VERSION})

    async def runtime_mode(request):
        """Режим именно текущего процесса, а не наличие настроенной общей папки."""
        return ok({"cloudSyncEnabled": bool(cloud_sync_enabled),
                   "mode": "sync" if cloud_sync_enabled else "local"})

    async def info(request):
        with db.reader(cfg) as conn:
            c = repo.counts(conn); ver = db.schema_version(conn)
        size = cfg.db_path.stat().st_size if cfg.db_path.exists() else 0
        return ok({"version": VERSION, "schema": ver, "dataDir": str(cfg.data_dir), "dbPath": str(cfg.db_path),
                   "dbSize": size, "counts": c, "backups": db.list_backups(cfg)[:5]})

    async def make_backup(request):
        p = db.backup(cfg, reason="manual")
        return ok({"ok": True, "file": p.name})

    # Bundled modules: independent API, excluded from core/AI state.
    async def modules_list(request):
        return ok(modules.manifests())

    async def module_state(request):
        module = modules.MODULES.get(request.path_params["module"])
        if module is None:
            raise HTTPException(404, "Модуль не найден")
        with db.reader(cfg) as conn:
            return ok(module.state(conn))

    async def module_write(request):
        module = modules.MODULES.get(request.path_params["module"])
        if module is None:
            raise HTTPException(404, "Модуль не найден")
        data = await body(request)
        if request.path_params["kind"] == "import":
            db.backup(cfg, reason="before-finance-import")
        return ok(write(lambda conn: module.mutate(conn, request.path_params["kind"], data)))

    async def finance_report(request):
        from .modules import finance as finance_module
        from starlette.responses import Response
        import datetime as dt
        params=request.query_params; fmt=request.path_params['format']
        if fmt not in ('xlsx','pdf'): raise HTTPException(404,'Формат не поддерживается')
        date_from,date_to=params.get('from',''),params.get('to','')
        if date_from and date_to and date_from>date_to: raise HTTPException(400,'Начальная дата позже конечной')
        for value in (date_from,date_to):
            if value:
                try:
                    if dt.date.fromisoformat(value).isoformat()!=value: raise ValueError()
                except ValueError: raise HTTPException(400,'Некорректная дата периода')
        with db.reader(cfg) as conn: snapshot=finance_module.state(conn)
        accounts={x['id']:x['name'] for x in snapshot['accounts']}; categories={x['id']:x['name'] for x in snapshot['categories']}
        account=params.get('account',''); all_accounts=params.get('all_accounts')=='1'; kind=params.get('kind',''); category=params.get('category',''); query=params.get('query','').strip().casefold()
        if kind and kind not in ('income','expense','transfer'): raise HTTPException(400,'Неизвестный вид операции')
        operations=[]
        for x in snapshot['operations']:
            title=(accounts.get(x['account_id'],'—')+' → '+accounts.get(x.get('target_id'),'—')) if x['kind']=='transfer' else categories.get(x.get('category_id'),'Доход' if x['kind']=='income' else 'Без категории')
            hay=' '.join((title,x.get('note',''),x['date'],x['kind'],accounts.get(x['account_id'],''),categories.get(x.get('category_id'),''))).casefold()
            if date_from and x['date']<date_from or date_to and x['date']>date_to: continue
            if kind and x['kind']!=kind: continue
            if not all_accounts and account and x['account_id']!=account and x.get('target_id')!=account: continue
            if category and x.get('category_id')!=category: continue
            if query and query not in hay: continue
            operations.append(x)
        income=sum(int(x['amount']) for x in operations if x['kind']=='income'); expenses=sum(int(x['amount']) for x in operations if x['kind']=='expense'); transfers=sum(int(x['amount']) for x in operations if x['kind']=='transfer')
        filename=f"lifegraph-finance-{date_from or 'start'}-{date_to or 'end'}.{fmt}"
        if fmt=='xlsx':
            from openpyxl import Workbook
            from openpyxl.styles import Font,PatternFill
            from openpyxl.utils import get_column_letter
            wb=Workbook(); ws=wb.active; ws.title='Операции'
            def safe_text(value):
                value=str(value or '')
                return "'"+value if value.startswith(('=','+','-','@','\\t','\\r','\\n')) else value
            ws.append(['Финансовый отчёт LifeGraph']); ws.append(['Период',date_from or '—','по',date_to or '—']); ws.append(['Счёт','Все счета' if all_accounts or not account else accounts.get(account,'—')])
            ws.append(['Доходы, RUB',income/100]); ws.append(['Расходы, RUB',expenses/100]); ws.append(['Переводы, RUB',transfers/100]); ws.append(['Сальдо, RUB',(income-expenses)/100]); ws.append([])
            ws.append(['Дата','Вид операции','Сумма, RUB','Счёт','Счёт получателя','Категория','Комментарий'])
            for x in operations: ws.append([safe_text(x['date']),{'income':'Доход','expense':'Расход','transfer':'Перевод'}[x['kind']],int(x['amount'])/100,safe_text(accounts.get(x['account_id'],'—')),safe_text(accounts.get(x.get('target_id'),'') if x['kind']=='transfer' else ''),safe_text(categories.get(x.get('category_id'),'') if x.get('category_id') else ''),safe_text(x.get('note',''))])
            for c in ws[1]: c.font=Font(bold=True,size=16,color='FFFFFF'); c.fill=PatternFill('solid',fgColor='243B53')
            for c in ws[9]: c.font=Font(bold=True,color='FFFFFF'); c.fill=PatternFill('solid',fgColor='486581')
            for row in ws.iter_rows(min_row=4,max_row=7,min_col=2,max_col=2): row[0].number_format='#,##0.00'
            for row in ws.iter_rows(min_row=10,min_col=3,max_col=3): row[0].number_format='#,##0.00'
            for i,w in enumerate([14,18,16,28,26,28,48],1): ws.column_dimensions[get_column_letter(i)].width=w
            ws.freeze_panes='A10'; ws.auto_filter.ref=f'A9:G{9+len(operations)}'; out=io.BytesIO(); wb.save(out)
            return Response(out.getvalue(),media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',headers={'Content-Disposition':f'attachment; filename="{filename}"'})
        from reportlab.lib import colors
        from reportlab.lib.pagesizes import A4,landscape
        from reportlab.lib.styles import getSampleStyleSheet,ParagraphStyle
        from reportlab.platypus import SimpleDocTemplate,Table,TableStyle,Paragraph,Spacer
        from reportlab.pdfbase import pdfmetrics
        from reportlab.pdfbase.ttfonts import TTFont
        import os
        candidates=[os.path.join(os.path.dirname(__file__),'assets','DejaVuSans.ttf'),'C:/Windows/Fonts/arial.ttf','/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf']
        for path in candidates:
            if os.path.isfile(path): pdfmetrics.registerFont(TTFont('FinanceUnicode',path)); break
        font='FinanceUnicode' if 'FinanceUnicode' in pdfmetrics.getRegisteredFontNames() else 'Helvetica'; out=io.BytesIO(); doc=SimpleDocTemplate(out,pagesize=landscape(A4),rightMargin=24,leftMargin=24,topMargin=24,bottomMargin=24); styles=getSampleStyleSheet()
        normal=ParagraphStyle('FinanceNormal',parent=styles['Normal'],fontName=font,fontSize=7,leading=9); title=ParagraphStyle('FinanceTitle',parent=styles['Title'],fontName=font,fontSize=16,leading=20)
        story=[Paragraph('Финансовый отчёт LifeGraph',title),Paragraph(f'Период: {date_from or "без начала"} — {date_to or "без окончания"}',normal),Paragraph(f'Счёт: {"Все счета" if all_accounts or not account else accounts.get(account,"—")} · Операций: {len(operations)}',normal),Spacer(1,10)]
        summary=Table([['Доходы, RUB','Расходы, RUB','Переводы, RUB','Сальдо, RUB'],[f'{income/100:,.2f}',f'{expenses/100:,.2f}',f'{transfers/100:,.2f}',f'{(income-expenses)/100:,.2f}']],colWidths=[180]*4)
        summary.setStyle(TableStyle([('FONTNAME',(0,0),(-1,-1),font),('BACKGROUND',(0,0),(-1,0),colors.HexColor('#486581')),('TEXTCOLOR',(0,0),(-1,0),colors.white),('GRID',(0,0),(-1,-1),.4,colors.grey),('ALIGN',(0,0),(-1,-1),'CENTER')]))
        story += [summary,Spacer(1,12)]; data=[['Дата','Вид','Сумма, RUB','Счёт','Получатель','Категория','Комментарий']]
        for x in operations: data.append([x['date'],{'income':'Доход','expense':'Расход','transfer':'Перевод'}[x['kind']],f"{int(x['amount'])/100:,.2f}",accounts.get(x['account_id'],'—'),accounts.get(x.get('target_id'),'') if x['kind']=='transfer' else '',categories.get(x.get('category_id'),'') if x.get('category_id') else '',Paragraph((x.get('note','') or '').replace('&','&amp;').replace('<','&lt;').replace('>','&gt;'),normal)])
        table=Table(data,repeatRows=1,colWidths=[58,52,66,100,100,105,230]); table.setStyle(TableStyle([('FONTNAME',(0,0),(-1,-1),font),('FONTSIZE',(0,0),(-1,-1),7),('BACKGROUND',(0,0),(-1,0),colors.HexColor('#243B53')),('TEXTCOLOR',(0,0),(-1,0),colors.white),('GRID',(0,0),(-1,-1),.35,colors.HexColor('#BCCCDC')),('VALIGN',(0,0),(-1,-1),'TOP'),('ALIGN',(2,1),(2,-1),'RIGHT'),('ROWBACKGROUNDS',(0,1),(-1,-1),[colors.white,colors.HexColor('#F0F4F8')])]))
        story.append(table); doc.build(story)
        return Response(out.getvalue(),media_type='application/pdf',headers={'Content-Disposition':f'attachment; filename="{filename}"'})

    # ------------------------------------------------------------ состояние целиком
    async def state(request):
        with db.reader(cfg) as conn:
            return ok(repo.load_state(conn))

    async def sync(request):
        ops = await body(request)
        t0 = time.perf_counter()
        stats = write(lambda conn: repo.apply_sync(conn, ops))
        return ok({"ok": True, "stats": stats, "ms": round((time.perf_counter() - t0) * 1000, 1)})

    async def export(request):
        with db.reader(cfg) as conn:
            document = exchange.export_document(conn, VERSION)
        name = f"lifegraph-{time.strftime('%Y-%m-%d')}.json"
        return Response(
            json.dumps(document, ensure_ascii=False, indent=2),
            media_type="application/json",
            headers={"Content-Disposition": f'attachment; filename="{name}"'},
        )

    async def import_state(request):
        payload = await body(request)
        try:
            document = exchange.normalize_import(payload)
        except (exchange.ExchangeError, repo.ValidationError) as exc:
            raise HTTPException(400, str(exc)) from None

        # A restore point is created only after the file's envelope and module
        # manifest have passed validation, and before any data is replaced.
        if cfg.db_path.exists():
            db.backup(cfg, reason="before-import")

        def restore(conn):
            finance_links = []
            if "finance" not in document["module_ids"]:
                # Older graph-only files do not contain the finance module.
                # Preserve ledger rows and restore their graph references below.
                finance_links = [
                    (item["id"], item["node_id"])
                    for item in conn.execute(
                        "SELECT id, node_id FROM finance_operations WHERE node_id IS NOT NULL"
                    )
                ]

            stats = repo.replace_all(conn, document["core"])
            restored_modules = modules.replace_export_data(
                conn, document["modules"], document["module_ids"]
            )
            for module_id, module_stats in restored_modules.items():
                stats[module_id] = module_stats

            for operation_id, node_id in finance_links:
                exists = conn.execute("SELECT 1 FROM nodes WHERE id=?", (node_id,)).fetchone()
                if exists:
                    conn.execute(
                        "UPDATE finance_operations SET node_id=? WHERE id=?",
                        (node_id, operation_id),
                    )
            if finance_links:
                stats["financeNodeLinksRestored"] = sum(
                    1 for operation_id, node_id in finance_links
                    if conn.execute(
                        "SELECT 1 FROM finance_operations WHERE id=? AND node_id=?",
                        (operation_id, node_id),
                    ).fetchone()
                )
            return stats

        stats = write(restore)
        return ok({"ok": True, "stats": stats})

    # ------------------------------------------------------------ REST: узлы
    async def nodes_list(request):
        t = request.query_params.get("type")
        if t and t not in NODE_TYPES:
            raise HTTPException(400, f"Неизвестный тип узла: {t}")
        arch = request.query_params.get("archived", "0") == "1"
        with db.reader(cfg) as conn:
            return ok(repo.list_nodes(conn, t, archived=arch))

    async def node_create(request):
        n = await body(request)
        if not isinstance(n, dict):
            raise HTTPException(400, "Ожидался объект узла")
        n.setdefault("id", repo.new_id(str(n.get("type", "n"))[:2]))
        n.setdefault("status", None if n.get("type") == "sphere" else "active")
        n.setdefault("importance", 3)

        def fn(conn):
            if repo.get_node(conn, n["id"]):
                raise repo.ValidationError("Узел с таким id уже есть")
            repo.upsert_node(conn, n)
            repo.validate_graph(conn)
            repo.add_log(conn, f"Создан узел «{n['title']}» (API)", [n["id"]])
            return repo.get_node(conn, n["id"])
        return ok(write(fn), 201)

    async def node_get(request):
        with db.reader(cfg) as conn:
            n = repo.get_node(conn, request.path_params["id"])
        if not n:
            raise HTTPException(404, "Узел не найден")
        return ok(n)

    async def node_patch(request):
        patch = await body(request)
        nid = request.path_params["id"]

        def fn(conn):
            n = repo.get_node(conn, nid)
            if not n:
                raise HTTPException(404, "Узел не найден")
            if not isinstance(patch, dict):
                raise repo.ValidationError("Ожидался объект с изменениями")
            patch.pop("id", None)
            n.update(patch); n["updated"] = repo.now_ms()
            repo.upsert_node(conn, n)
            repo.validate_graph(conn)
            repo.add_log(conn, f"Изменён узел «{n['title']}» (API)", [nid])
            return repo.get_node(conn, nid)
        return ok(write(fn))

    async def node_delete(request):
        nid = request.path_params["id"]; hard = request.query_params.get("hard") == "1"

        def fn(conn):
            n = repo.get_node(conn, nid)
            if not n:
                raise HTTPException(404, "Узел не найден")
            if hard:
                conn.execute("DELETE FROM nodes WHERE id = ?", (nid,))
                repo.add_log(conn, f"Удалён навсегда «{n['title']}» (API)", [nid])
            else:
                conn.execute("UPDATE nodes SET archived = 1, updated = ? WHERE id = ?", (repo.now_ms(), nid))
                repo.add_log(conn, f"В архив: «{n['title']}» (API)", [nid])
            return {"ok": True}
        return ok(write(fn))

    # ------------------------------------------------------------ REST: связи
    async def edges_list(request):
        with db.reader(cfg) as conn:
            return ok(repo.list_edges(conn))

    async def edge_create(request):
        e = await body(request)
        if not isinstance(e, dict):
            raise HTTPException(400, "Ожидался объект связи")
        e.setdefault("id", repo.new_id("e"))
        e.setdefault("weight", 0.6 if e.get("type") == "influences" else 1)

        def fn(conn):
            repo.validate_new_edge(conn, e.get("source"), e.get("target"), e.get("type"), e.get("weight", 1))
            if e["type"] == "part":  # REST сохраняет прежнее поведение: переносит узел к новому родителю
                conn.execute("DELETE FROM edges WHERE source = ? AND type = 'part'", (e["source"],))
            repo.upsert_edge(conn, e)
            repo.validate_graph(conn)
            repo.add_log(conn, f"Связь {e['source']} —{EDGE_TYPES[e['type']]}→ {e['target']} (API)", [e["source"], e["target"]])
            return e
        return ok(write(fn), 201)

    async def edge_delete(request):
        eid = request.path_params["id"]

        def fn(conn):
            cur = conn.execute("DELETE FROM edges WHERE id = ?", (eid,))
            if not cur.rowcount:
                raise HTTPException(404, "Связь не найдена")
            repo.add_log(conn, "Удалена связь (API)", [])
            return {"ok": True}
        return ok(write(fn))

    async def graph(request):
        """Компактный граф для быстрых клиентов и проверки производительности."""
        with db.reader(cfg) as conn:
            nodes = [{"id": r[0], "type": r[1], "title": r[2]} for r in conn.execute("SELECT id, type, title FROM nodes WHERE archived = 0")]
            edges = [{"id": r[0], "source": r[1], "target": r[2], "type": r[3], "weight": r[4]} for r in conn.execute("SELECT id, source, target, type, weight FROM edges")]
        return ok({"nodes": nodes, "edges": edges})

    # ------------------------------------------------------------ ИИ
    async def ai_call(fn, *args, **kw):
        """Долгие обращения к модели — в отдельном потоке; ошибки — понятным текстом."""
        try:
            return await run_in_threadpool(fn, *args, **kw)
        except AIUnavailable as e:
            raise HTTPException(409, str(e)) from None
        except OllamaCancelled as e:
            raise HTTPException(409, str(e)) from None
        except OllamaError as e:
            raise HTTPException(502, str(e)) from None
        except ValueError as e:
            raise HTTPException(400, str(e)) from None

    async def ai_status(request):
        return ok(await run_in_threadpool(ai.status))

    async def ai_cancel(request):
        cancelled = await run_in_threadpool(ai.cancel)
        return ok({"cancelled": bool(cancelled)})

    async def ai_config_get(request):
        return ok(device.load(cfg))

    async def ai_config_put(request):
        data = await body(request)
        try:
            return ok(device.save(cfg, data if isinstance(data, dict) else {}))
        except (ValueError, TypeError) as e:
            raise HTTPException(400, str(e)) from None

    async def ai_chat(request):
        d = await body(request)
        if not isinstance(d, dict):
            raise HTTPException(400, "Ожидался объект запроса")
        wq = d.get("webQueries") if isinstance(d.get("webQueries"), list) else None
        return ok(await ai_call(ai.chat, d.get("mode", "assistant"), d.get("text", ""), d.get("analytics"), d.get("focus"), d.get("days"),
                                web_queries=wq, use_library=d.get("library"),
                                include_finance=d.get("includeFinance") is True))

    async def ai_daily(request):
        d = await body(request)
        d = d if isinstance(d, dict) else {}
        return ok(await ai_call(ai.daily_insight, d.get("analytics")))

    # ---- подсказки
    async def ai_suggestions(request):
        return ok(await run_in_threadpool(ai.suggestions))

    async def ai_suggest(request):
        d = await body(request)
        d = d if isinstance(d, dict) else {}
        wq = d.get("webQueries") if isinstance(d.get("webQueries"), list) else None
        res = await ai_call(ai.suggest, d.get("analytics"), web_queries=wq, use_library=d.get("library"))
        res["suggestions"] = await run_in_threadpool(ai.suggestions)
        return ok(res)

    async def ai_suggestion_decide(request):
        d = await body(request)
        await ai_call(ai.decide, request.path_params["id"], (d or {}).get("status") if isinstance(d, dict) else None)
        return ok()

    async def ai_web_plan(request):
        d = await body(request)
        d = d if isinstance(d, dict) else {}
        return ok({"queries": await ai_call(ai.plan_web, str(d.get("text", "")), d.get("analytics"))})

    # ---- библиотека знаний
    async def kb_list(request):
        with db.reader(cfg) as conn:
            return ok(kb.list_docs(conn))

    async def kb_search(request):
        query = request.query_params.get("q", "").strip()[:200]
        terms = query.casefold().replace("ё", "е").split()[:12]
        if not terms:
            return ok([])
        def search_library():
            with db.reader(cfg) as conn:
                conn.create_function("fold", 1, lambda x: str(x or "").casefold().replace("ё", "е"))
                fields = "fold(d.title || ' ' || c.text || ' ' || c.locator)"
                sql = "SELECT c.id, d.title, c.locator, c.text FROM kb_chunks c JOIN kb_docs d ON d.id=c.doc_id WHERE " + " AND ".join("instr(" + fields + ", ?) > 0" for _ in terms) + " ORDER BY d.id DESC, c.idx LIMIT 15"
                result = []
                for row in conn.execute(sql, terms):
                    text = row[3]
                    folded = text.casefold().replace("ё", "е")
                    offset = next((folded.find(term) for term in terms if term in folded), 0)
                    start = max(0, offset - 45)
                    result.append({"id": row[0], "title": row[1], "locator": row[2],
                                   "preview": ("…" if start else "") + text[start:start + 180]})
                return result
        return ok(await run_in_threadpool(search_library))

    async def kb_upload(request):
        name = request.query_params.get("name", "").strip()
        if not name:
            raise HTTPException(400, "Не указано имя файла")
        data = await request.body()
        if not data:
            raise HTTPException(400, "Пустой файл")
        source_type = request.query_params.get("sourceType", "document")
        if source_type not in ("book", "article", "website", "document"):
            raise HTTPException(400, "Тип источника: book, article, website или document")
        doc = await run_in_threadpool(lambda: write(lambda conn: kb.add_doc(conn, name, data, request.query_params.get("title"), source_type, request.query_params.get("author", ""), request.query_params.get("year", ""), request.query_params.get("url", ""), request.query_params.get("notes", ""))))
        try:   # индекс поиска — сразу, если ИИ доступен; иначе посчитается позже на компьютере с ИИ
            doc["indexed"] = (await run_in_threadpool(ai.refresh_index, 100000))["updated"] if ai.status()["reachable"] else 0
        except OllamaError as e:
            doc["indexed"], doc["note"] = 0, str(e)
        return ok(doc, 201)

    async def kb_delete(request):
        with db.session(cfg) as conn:
            kb.delete_doc(conn, request.path_params["id"])
        return ok()

    async def kb_chunk(request):
        with db.reader(cfg) as conn:
            ch = kb.get_chunk(conn, request.path_params["id"])
        if not ch:
            raise HTTPException(404, "Фрагмент не найден")
        return ok(ch)

    async def ai_history(request):
        n = min(int(request.query_params.get("limit", 30)), 200)
        with db.reader(cfg) as conn:
            return ok(memory.history(conn, n))

    async def ai_history_clear(request):
        with db.session(cfg) as conn:
            conn.execute("DELETE FROM ai_messages")
        return ok()

    async def ai_reindex(request):
        return ok(await ai_call(ai.refresh_index, 5000))

    async def ai_queue_list(request):
        with db.reader(cfg) as conn:
            return ok(memory.queue_list(conn))

    async def ai_queue_add(request):
        d = await body(request)
        if not isinstance(d, dict) or not str(d.get("text", "")).strip() and d.get("mode", "assistant") == "assistant":
            raise HTTPException(400, "Пустой запрос")
        if d.get("mode", "assistant") not in ("assistant", "journal", "review", "audit"):
            raise HTTPException(400, "Неизвестный режим")
        with db.session(cfg) as conn:
            qid = memory.queue_add(conn, d.get("mode", "assistant"), str(d.get("text", "")), {"analytics": d.get("analytics"), "days": d.get("days")})
        return ok({"ok": True, "id": qid}, 201)

    async def ai_queue_run(request):
        return ok(await ai_call(ai.run_queue))

    async def ai_queue_delete(request):
        with db.session(cfg) as conn:
            conn.execute("DELETE FROM ai_queue WHERE id = ?", (request.path_params["id"],))
        return ok()

    async def http_error(request, exc: HTTPException):
        if request.url.path.startswith("/api"):
            return JSONResponse({"ok": False, "error": exc.detail}, status_code=exc.status_code)
        return Response(str(exc.detail), status_code=exc.status_code)

    routes = [
        Route("/api/auth/status", auth_status),
        Route("/api/auth/login", auth_login, methods=["POST"]),
        Route("/api/auth/setup", auth_setup, methods=["POST"]),
        Route("/api/auth/change-password", auth_change_password, methods=["POST"]),
        Route("/api/auth/disable", auth_disable, methods=["POST"]),
        Route("/api/auth/lock", auth_lock, methods=["POST"]),
        Route("/api/health", health), Route("/api/runtime", runtime_mode), Route("/api/info", info), Route("/api/backup", make_backup, methods=["POST"]),
        Route("/api/state", state), Route("/api/sync", sync, methods=["POST"]),
        Route("/api/modules", modules_list), Route("/api/modules/{module}", module_state),
        Route("/api/modules/{module}/{kind}", module_write, methods=["POST"]),
        Route("/api/finance/report/{format}", finance_report, methods=["GET"]),
        Route("/api/export", export), Route("/api/import", import_state, methods=["POST"]),
        Route("/api/graph", graph),
        Route("/api/nodes", nodes_list, methods=["GET"]), Route("/api/nodes", node_create, methods=["POST"]),
        Route("/api/nodes/{id}", node_get, methods=["GET"]), Route("/api/nodes/{id}", node_patch, methods=["PATCH"]),
        Route("/api/nodes/{id}", node_delete, methods=["DELETE"]),
        Route("/api/edges", edges_list, methods=["GET"]), Route("/api/edges", edge_create, methods=["POST"]),
        Route("/api/edges/{id}", edge_delete, methods=["DELETE"]),
        Route("/api/ai/status", ai_status), Route("/api/ai/cancel", ai_cancel, methods=["POST"]),
        Route("/api/ai/config", ai_config_get, methods=["GET"]),
        Route("/api/ai/config", ai_config_put, methods=["PUT"]), Route("/api/ai/chat", ai_chat, methods=["POST"]),
        Route("/api/ai/daily", ai_daily, methods=["POST"]),
        Route("/api/ai/history", ai_history, methods=["GET"]), Route("/api/ai/history", ai_history_clear, methods=["DELETE"]),
        Route("/api/ai/reindex", ai_reindex, methods=["POST"]),
        Route("/api/ai/suggestions", ai_suggestions), Route("/api/ai/suggest", ai_suggest, methods=["POST"]),
        Route("/api/ai/suggestions/{id:int}", ai_suggestion_decide, methods=["POST"]),
        Route("/api/ai/web/plan", ai_web_plan, methods=["POST"]),
        Route("/api/kb", kb_list, methods=["GET"]), Route("/api/kb/search", kb_search), Route("/api/kb", kb_upload, methods=["POST"]),
        Route("/api/kb/{id:int}", kb_delete, methods=["DELETE"]), Route("/api/kb/chunk/{id:int}", kb_chunk),
        Route("/api/ai/queue", ai_queue_list, methods=["GET"]), Route("/api/ai/queue", ai_queue_add, methods=["POST"]),
        Route("/api/ai/queue/run", ai_queue_run, methods=["POST"]), Route("/api/ai/queue/{id:int}", ai_queue_delete, methods=["DELETE"]),
    ]
    if static_dir.exists():
        routes.append(Mount("/", app=NoCacheStatic(directory=str(static_dir), html=True), name="frontend"))

    app = Starlette(routes=routes, lifespan=lifespan, exception_handlers={HTTPException: http_error},
                    middleware=[Middleware(LocalAuthMiddleware, auth=auth)])
    app.state.cfg = cfg
    app.state.ai = ai
    app.state.auth = auth
    return app
