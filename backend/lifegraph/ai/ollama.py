"""Клиент локального сервера Ollama (http://127.0.0.1:11434). Только стандартная библиотека Python."""
from __future__ import annotations

import http.client
import json
import socket
import threading
import time
import urllib.error
import urllib.request


class OllamaError(RuntimeError):
    pass


class OllamaCancelled(OllamaError):
    """Generation was explicitly interrupted by the user."""


class Ollama:
    def __init__(self, url: str = "http://127.0.0.1:11434", timeout: float = 300):
        self.url = url.rstrip("/")
        self.timeout = timeout
        self._active_response = None
        self._active_lock = threading.Lock()
        self._cancel_event = threading.Event()

    # ------------------------------------------------------------ транспорт
    def _req(self, path: str, body: dict | None = None, timeout: float | None = None) -> dict:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
        req = urllib.request.Request(self.url + path, data=data, method="POST" if body is not None else "GET",
                                     headers={"Content-Type": "application/json"})
        response = None
        try:
            response = urllib.request.urlopen(req, timeout=timeout or self.timeout)
            with self._active_lock:
                self._active_response = response
            if self._cancel_event.is_set():
                self.cancel_active()
                raise OllamaCancelled("Запрос отменён пользователем")
            raw = response.read()
            if self._cancel_event.is_set():
                raise OllamaCancelled("Запрос отменён пользователем")
            return json.loads(raw.decode("utf-8"))
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", "replace")
            try:
                detail = json.loads(detail).get("error", detail)
            except ValueError:
                pass
            raise OllamaError(f"Ollama ответила ошибкой {e.code}: {detail}") from None
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError, ValueError, AttributeError, http.client.HTTPException) as e:
            if self._cancel_event.is_set():
                raise OllamaCancelled("Запрос отменён пользователем") from None
            raise OllamaError(f"Нет связи с Ollama ({self.url}): {getattr(e, 'reason', e)}") from None
        finally:
            with self._active_lock:
                if self._active_response is response:
                    self._active_response = None
            if response is not None:
                try:
                    response.close()
                except (OSError, ValueError, AttributeError):
                    pass

    def cancel_active(self) -> bool:
        """Interrupt the current HTTP request to Ollama by closing its response socket."""
        self._cancel_event.set()
        with self._active_lock:
            response = self._active_response
        if response is None:
            return True
        try:
            # First interrupt a blocking recv/read on the underlying socket.
            sock = getattr(getattr(getattr(response, "fp", None), "raw", None), "_sock", None)
            if sock is not None:
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
            # Also close the HTTP response/file wrapper. On some Python/platform
            # combinations shutdown alone does not wake a buffered readline().
            try:
                response.close()
            except (OSError, ValueError, AttributeError, RuntimeError):
                pass
        except (OSError, ValueError, AttributeError, RuntimeError):
            pass
        return True

    def _chat_req(self, body: dict) -> dict:
        if self._cancel_event.is_set():
            raise OllamaCancelled("Запрос отменён пользователем")
        req = urllib.request.Request(self.url + "/api/chat", data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
                                     method="POST", headers={"Content-Type": "application/json"})
        response = None
        try:
            response = urllib.request.urlopen(req, timeout=self.timeout)
            with self._active_lock:
                self._active_response = response
            if self._cancel_event.is_set():
                self.cancel_active()
                raise OllamaCancelled("Запрос отменён пользователем")
            content, thinking, final = [], [], {}
            for raw in response:
                if self._cancel_event.is_set():
                    raise OllamaCancelled("Запрос отменён пользователем")
                if not raw.strip():
                    continue
                try:
                    chunk = json.loads(raw.decode("utf-8"))
                except (UnicodeDecodeError, ValueError) as e:
                    raise OllamaError(f"Некорректный поток от Ollama: {e}") from None
                msg = chunk.get("message") or {}
                if msg.get("content"):
                    content.append(msg["content"])
                if msg.get("thinking"):
                    thinking.append(msg["thinking"])
                if chunk.get("done"):
                    final.update(chunk)
            if self._cancel_event.is_set():
                raise OllamaCancelled("Запрос отменён пользователем")
            return {
                "message": {"content": "".join(content), "thinking": "".join(thinking)},
                "done_reason": final.get("done_reason"),
                "model": final.get("model"),
                "load_duration": final.get("load_duration", 0),
                "prompt_eval_duration": final.get("prompt_eval_duration", 0),
                "prompt_eval_count": final.get("prompt_eval_count", 0),
                "eval_duration": final.get("eval_duration", 0),
                "eval_count": final.get("eval_count", 0),
            }
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", "replace")
            try:
                detail = json.loads(detail).get("error", detail)
            except ValueError:
                pass
            raise OllamaError(f"Ollama ответила ошибкой {e.code}: {detail}") from None
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError, ValueError, AttributeError, http.client.HTTPException) as e:
            if self._cancel_event.is_set():
                raise OllamaCancelled("Запрос отменён пользователем") from None
            raise OllamaError(f"Нет связи с Ollama ({self.url}): {getattr(e, 'reason', e)}") from None
        finally:
            with self._active_lock:
                if self._active_response is response:
                    self._active_response = None
            if response is not None:
                try:
                    response.close()
                except (OSError, ValueError, AttributeError):
                    pass

    # ------------------------------------------------------------ сведения
    def models(self) -> list[dict]:
        return self._req("/api/tags", timeout=3).get("models", [])

    def loaded(self) -> list[dict]:
        return self._req("/api/ps", timeout=3).get("models", [])

    # ------------------------------------------------------------ генерация
    def chat(self, model: str, messages: list[dict], *, schema: dict | None = None, think: bool | None = False,
             temperature: float = 0.2, num_ctx: int = 8192, keep_alive: str = "5m",
             num_predict: int | None = None) -> dict:
        """Ответ модели. Возвращает {'content', 'thinking', 'ms', 'promptTokens', 'evalTokens', 'tokensPerSec'}."""
        body = {"model": model, "messages": messages, "stream": False, "keep_alive": keep_alive,
                "options": {"temperature": temperature, "num_ctx": num_ctx}}
        if num_predict is not None:
            body["options"]["num_predict"] = max(1, int(num_predict))
        if schema is not None:
            body["format"] = schema
        if think is not None:
            body["think"] = think
        t0 = time.perf_counter()
        body["stream"] = True
        try:
            r = self._chat_req(body)
        except OllamaError as e:
            if not isinstance(e, OllamaCancelled) and "think" in str(e).lower() and "think" in body:   # модель без режима рассуждений
                body.pop("think")
                r = self._chat_req(body)
            else:
                raise
        msg = r.get("message") or {}
        ev, evd = r.get("eval_count", 0), r.get("eval_duration", 0)
        return {"content": msg.get("content", ""), "thinking": msg.get("thinking", ""),
                "doneReason": r.get("done_reason"),
                "ms": round((time.perf_counter() - t0) * 1000), "loadMs": round(r.get("load_duration", 0) / 1e6),
                "promptMs": round(r.get("prompt_eval_duration", 0) / 1e6), "promptTokens": r.get("prompt_eval_count", 0),
                "evalTokens": ev, "tokensPerSec": round(ev / (evd / 1e9), 1) if evd else None,
                "requestedNumPredict": body["options"].get("num_predict"),
                "responseModel": r.get("model")}

    def embed(self, model: str, texts: list[str], cpu: bool = True) -> list[list[float]]:
        """Векторы текстов. По умолчанию модель поиска считается на процессоре (num_gpu=0), чтобы не вытеснять
        из видеопамяти основную модель — иначе каждый вопрос начинается с её перезагрузки."""
        if not texts:
            return []
        body = {"model": model, "input": texts, "keep_alive": "10m"}
        if cpu:
            body["options"] = {"num_gpu": 0}
        r = self._req("/api/embed", body)
        return r.get("embeddings", [])
