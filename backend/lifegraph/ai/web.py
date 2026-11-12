"""Поиск в интернете (по явному разрешению пользователя). Только стандартная библиотека Python.

В сеть уходит только текст поискового запроса — его пользователь видит и подтверждает заранее.
Источники:
  wikipedia  — официальный открытый интерфейс Википедии (русская, при пустом результате — английская);
  duckduckgo — страница результатов html.duckduckgo.com (неофициальный способ: может перестать работать).
"""
from __future__ import annotations

import html
import json
import re
import urllib.error
import urllib.parse
import urllib.request

UA = "LifeGraph/0.4 (personal local app)"


class WebError(RuntimeError):
    pass


def _get(url: str, timeout: float = 12) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "ru,en;q=0.8"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read(2_000_000).decode("utf-8", "replace")
    except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
        raise WebError(f"Нет доступа к {urllib.parse.urlparse(url).netloc}: {getattr(e, 'reason', e)}") from None


def _strip(s: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", "", s))).strip()


def wikipedia(query: str, k: int = 3, base: str | None = None) -> list[dict]:
    out = []
    for lang in ("ru", "en"):
        api = (base or f"https://{lang}.wikipedia.org") + "/w/api.php?"
        q = urllib.parse.urlencode({"action": "query", "generator": "search", "gsrsearch": query, "gsrlimit": k, "prop": "extracts|info",
                                    "exintro": 1, "explaintext": 1, "exchars": 1200, "inprop": "url", "format": "json", "utf8": 1})
        try:
            pages = (json.loads(_get(api + q)).get("query") or {}).get("pages") or {}
        except ValueError:
            raise WebError("Википедия вернула непонятный ответ") from None
        for p in sorted(pages.values(), key=lambda x: x.get("index", 99)):
            if p.get("extract"):
                out.append({"title": p.get("title", ""), "url": p.get("fullurl", ""), "snippet": p["extract"][:1200], "site": "Википедия"})
        if out or base:
            break
    return out


def duckduckgo(query: str, k: int = 5, base: str | None = None) -> list[dict]:
    page = _get((base or "https://html.duckduckgo.com") + "/html/?" + urllib.parse.urlencode({"q": query, "kl": "ru-ru"}))
    out = []
    for m in re.finditer(r'<a[^>]+class="result__a"[^>]+href="([^"]+)"[^>]*>(.*?)</a>(.*?)(?=<a[^>]+class="result__a"|$)', page, flags=re.S):
        url = html.unescape(m.group(1))
        real = urllib.parse.parse_qs(urllib.parse.urlparse(url).query).get("uddg")
        url = real[0] if real else url
        sn = re.search(r'class="result__snippet"[^>]*>(.*?)</a>', m.group(3), flags=re.S)
        if url.startswith("http") and "duckduckgo.com/y.js" not in url:
            out.append({"title": _strip(m.group(2)), "url": url, "snippet": _strip(sn.group(1)) if sn else "", "site": urllib.parse.urlparse(url).netloc})
        if len(out) >= k:
            break
    return out


PROVIDERS = {"wikipedia": wikipedia, "duckduckgo": duckduckgo}


def search(provider: str, query: str, base: str | None = None) -> list[dict]:
    query = re.sub(r"\s+", " ", query).strip()[:200]
    if not query:
        return []
    if provider not in PROVIDERS:
        raise WebError(f"Неизвестный источник поиска: {provider}")
    return PROVIDERS[provider](query, base=base)
