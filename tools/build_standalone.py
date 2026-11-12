"""Собирает автономный однофайловый HTML (без сервера) из папки frontend/.

    python tools/build_standalone.py      ->  dist/LifeGraph-standalone.html
Такой файл открывается двойным щелчком; данные хранятся в браузере.
"""
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parents[1]
FE = ROOT / "frontend"
html = (FE / "index.html").read_text(encoding="utf-8")
css = (FE / "css" / "style.css").read_text(encoding="utf-8")
html = re.sub(r'<link rel="stylesheet" href="css/style.css">', lambda m: f"<style>{css}</style>", html)


def inline(m):
    js = (FE / m.group(1)).read_text(encoding="utf-8")
    assert "</script" not in js.lower(), m.group(1)
    return f"<script>{js}</script>"


html = re.sub(r'<script src="([^"]+)"></script>', inline, html)
out = ROOT / "dist" / "LifeGraph-standalone.html"
out.parent.mkdir(exist_ok=True)
out.write_text(html, encoding="utf-8")
print(out, len(html) // 1024, "КБ")
