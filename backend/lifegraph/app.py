"""HTTP-сервер LifeGraph (Starlette — ядро FastAPI).

Все адреса API начинаются с /api, остальное — файлы интерфейса из папки frontend/.
Сервер по умолчанию доступен только с этого компьютера (127.0.0.1).
"""
from __future__ import annotations

import asyncio
import json
import logging
import sqlite3
import time
from contextlib import asynccontextmanager
from pathlib import Path

from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from . import VERSION, cloud_secret, cloud_sync, db, device, repo, manual_snapshot
from .ai import kb, memory
from . import modules
from .ai.assistant import AIUnavailable, Assistant
from .ai.ollama import OllamaCancelled, OllamaError
from .catalog import EDGE_TYPES, NODE_TYPES
from .config import Config, default_data_dir, frontend_dir

log = logging.getLogger("lifegraph")

CLOUD_RETRY_SECONDS = 30
CLOUD_DEBOUNCE_SECONDS = 2


async def auto_cloud_worker(app, cfg):
    """Send only committed data, coalesce edits and retry without browser input.
    Receiving a snapshot remains an offline operation to protect live clients.
    """
    wake = app.state.cloud_wake
    while not app.state.cloud_stop:
        try:
            await asyncio.wait_for(wake.wait(), timeout=CLOUD_RETRY_SECONDS)
        except asyncio.TimeoutError:
            pass
        wake.clear()
        if app.state.cloud_stop:
            break
        await asyncio.sleep(CLOUD_DEBOUNCE_SECONDS)
        if app.state.cloud_stop:
            break
        generation = app.state.cloud_generation
        app.state.cloud_busy = True
        try:
            await run_in_threadpool(app.state.cloud_auto_publish)
            app.state.cloud_published_generation = generation
        except (cloud_sync.SyncError, OSError, ValueError, RuntimeError, sqlite3.Error):
            # synchronize() writes a safe diagnostic receipt. Retry at the next
            # interval or edit; no dialog and no destructive fallback.
            log.debug("Автоматический обмен отложен")
        finally:
            app.state.cloud_busy = False



class NoCacheStatic(StaticFiles):
    """Файлы интерфейса без кэша браузера: после обновления программы сразу видна новая версия."""
    async def get_response(self, path, scope):
        resp = await super().get_response(path, scope)
        resp.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
        return resp


def create_app(cfg: Config | None = None, static_dir: Path | None = None, assistant: Assistant | None = None) -> Starlette:
    cfg = cfg or Config(default_data_dir())
    static_dir = static_dir or frontend_dir()
    ai = assistant or Assistant(cfg)

    @asynccontextmanager
    async def lifespan(app):
        applied = db.migrate(cfg)
        if applied:
            log.info("Применены миграции: %s", ", ".join(applied))
        b = db.daily_backup(cfg)
        if b:
            log.info("Резервная копия: %s", b.name)
        task = None
        if callable(getattr(app.state, "cloud_auto_publish", None)):
            app.state.cloud_wake = asyncio.Event()
            app.state.cloud_stop = False
            app.state.cloud_busy = False
            app.state.cloud_generation = 0
            app.state.cloud_published_generation = 0
            app.state.cloud_wake.set()
            task = asyncio.create_task(auto_cloud_worker(app, cfg))
        try:
            yield
        finally:
            if task is not None:
                app.state.cloud_stop = True
                app.state.cloud_wake.set()
                await task
            app.state.graceful_shutdown = True

    # ------------------------------------------------------------ помощники
    async def body(request: Request):
        try:
            return await request.json()
        except (json.JSONDecodeError, UnicodeDecodeError):
            raise HTTPException(400, "Тело запроса — не JSON") from None

    def ok(data=None, status=200):
        return JSONResponse(data if data is not None else {"ok": True}, status_code=status)

    def write(fn):
        """Выполнить изменение в транзакции; ошибки данных — 400 с текстом."""
        try:
            with db.session(cfg) as conn:
                result = fn(conn)
            if hasattr(app.state, "cloud_wake"):
                app.state.cloud_generation += 1
                app.state.cloud_wake.set()
            return result
        except repo.ValidationError as e:
            raise HTTPException(400, str(e)) from None

    # ------------------------------------------------------------ служебные
    async def health(request):
        return ok({"ok": True, "app": "LifeGraph", "version": VERSION})

    async def info(request):
        with db.reader(cfg) as conn:
            c = repo.counts(conn); ver = db.schema_version(conn)
        size = cfg.db_path.stat().st_size if cfg.db_path.exists() else 0
        return ok({"version": VERSION, "schema": ver, "dataDir": str(cfg.data_dir), "dbPath": str(cfg.db_path),
                   "dbSize": size, "counts": c, "backups": db.list_backups(cfg)[:5]})

    async def cloud_status(request):
        try:
            result = cloud_sync.status(cfg)
        except (cloud_sync.SyncError, OSError, ValueError, TypeError):
            raise HTTPException(400, "Не удалось прочитать локальные настройки синхронизации.") from None
        result["sessionEnabled"] = bool(getattr(request.app.state, "cloud_sync_session", False))
        result["canPublish"] = callable(getattr(request.app.state, "cloud_publish", None))
        result["passwordRemembered"] = cloud_secret.supported() and cloud_secret.path(cfg).is_file()
        result["automatic"] = callable(getattr(request.app.state, "cloud_auto_publish", None))
        result["busy"] = bool(getattr(request.app.state, "cloud_busy", False))
        result["pending"] = getattr(request.app.state, "cloud_generation", 0) != getattr(request.app.state, "cloud_published_generation", 0)
        return ok(result)

    async def cloud_publish(request):
        publish = getattr(request.app.state, "cloud_publish", None)
        if not callable(publish):
            raise HTTPException(409, "Запустите LGR с помощью start-sync.bat.")
        try:
            message = await run_in_threadpool(publish)
        except cloud_sync.SyncError as e:
            raise HTTPException(409, str(e)) from None
        except (OSError, ValueError, RuntimeError, sqlite3.Error) as e:
            raise HTTPException(500, "Отправка не завершена. Локальная база сохранена; проверьте состояние обмена.") from None
        return ok({"ok": True, "message": message})

    async def cloud_configure(request):
        if getattr(request.app.state, "cloud_sync_session", False):
            raise HTTPException(409, "Изменение папки во время сеанса синхронизации запрещено.")
        data = await body(request)
        folder = data.get("folder") if isinstance(data, dict) else None
        if not isinstance(folder, str) or not folder.strip() or len(folder) > 4096:
            raise HTTPException(400, "Укажите полный путь к облачной папке.")
        try:
            path = Path(folder.strip()).expanduser()
            if not path.is_absolute():
                raise cloud_sync.SyncError("Укажите полный абсолютный путь к облачной папке.")
            cloud_sync.configure(cfg, path)
        except (cloud_sync.SyncError, OSError, ValueError, RuntimeError) as e:
            raise HTTPException(400, str(e)) from None
        return await cloud_status(request)

    async def manual_status(request):
        return ok({"pending": manual_snapshot.status(cfg), "linked": cloud_sync.baseline_path(cfg).exists(),
                   "sessionEnabled": bool(getattr(request.app.state, "cloud_sync_session", False))})

    async def manual_export(request):
        data = await body(request)
        if not isinstance(data, dict):
            raise HTTPException(400, "Неверный запрос.")
        try:
            payload = await run_in_threadpool(manual_snapshot.export_snapshot, cfg, data.get("password"))
        except (cloud_sync.SyncError, OSError, sqlite3.Error, ValueError) as e:
            raise HTTPException(400, str(e)) from None
        return Response(payload, media_type="application/octet-stream",
                        headers={"Content-Disposition": f'attachment; filename="lifegraph-{time.strftime("%Y-%m-%d-%H%M%S")}.lgrsync"', "Cache-Control":"no-store"})

    async def manual_import(request):
        if getattr(request.app.state, "cloud_sync_session", False):
            raise HTTPException(409, "Закройте сеанс облачного обмена и запустите LGR через start.bat.")
        # Read a bounded multipart body; no password is stored on disk or in a URL.
        raw = bytearray()
        async for chunk in request.stream():
            raw.extend(chunk)
            if len(raw) > manual_snapshot.MAX_BYTES:
                raise HTTPException(413, "Размер файла превышает 128 МиБ.")
        # Password and explicit detach confirmation are sent in headers, never query parameters.
        import base64
        try:
            password = base64.b64decode(request.headers.get("x-snapshot-password", ""), validate=True).decode("utf-8")
            result = await run_in_threadpool(manual_snapshot.stage, cfg, bytes(raw), password,
                                             request.headers.get("x-snapshot-detach") == "yes")
        except (cloud_sync.SyncError, OSError, sqlite3.Error, ValueError) as e:
            raise HTTPException(400, str(e)) from None
        return ok({"ok": True, "pending": result})

    async def manual_cancel(request):
        await run_in_threadpool(manual_snapshot.cancel, cfg)
        return ok()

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
            s = repo.load_state(conn)
        s = {"format": "lifegraph", "schemaVersion": 1, "exported": time.strftime("%Y-%m-%dT%H:%M:%S"), **s}
        name = f"lifegraph-{time.strftime('%Y-%m-%d')}.json"
        return Response(json.dumps(s, ensure_ascii=False, indent=1), media_type="application/json",
                        headers={"Content-Disposition": f'attachment; filename="{name}"'})

    async def import_state(request):
        data = await body(request)
        if cfg.db_path.exists():
            db.backup(cfg, reason="before-import")
        stats = write(lambda conn: repo.replace_all(conn, data))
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
                                web_queries=wq, use_library=d.get("library")))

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
        Route("/api/health", health), Route("/api/info", info), Route("/api/backup", make_backup, methods=["POST"]),
        Route("/api/cloud-sync", cloud_status), Route("/api/cloud-sync/configure", cloud_configure, methods=["POST"]),
        Route("/api/cloud-sync/publish", cloud_publish, methods=["POST"]),
        Route("/api/manual-snapshot", manual_status), Route("/api/manual-snapshot/export", manual_export, methods=["POST"]),
        Route("/api/manual-snapshot/import", manual_import, methods=["POST"]), Route("/api/manual-snapshot/cancel", manual_cancel, methods=["POST"]),
        Route("/api/state", state), Route("/api/sync", sync, methods=["POST"]),
        Route("/api/modules", modules_list), Route("/api/modules/{module}", module_state),
        Route("/api/modules/{module}/{kind}", module_write, methods=["POST"]),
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

    app = Starlette(routes=routes, lifespan=lifespan, exception_handlers={HTTPException: http_error})
    app.state.cfg = cfg
    app.state.ai = ai
    return app
