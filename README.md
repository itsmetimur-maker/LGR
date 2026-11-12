# LifeGraph (LGR)

Локальное приложение для ведения графа жизненных целей: сферы, цели, действия,
привычки, навыки, метрики и барьеры — с аналитикой и ИИ-помощником на локальной
модели Ollama. Данные хранятся на вашем компьютере (SQLite), сервер доступен
только с `127.0.0.1`.

* Требования: `LifeGraph ТЗ.txt` · Руководство: `LifeGraph_manual.docx`
* Разбор кода и архитектуры: `ARCHITECTURE.md`

## Быстрый старт (Windows)

```bat
py -3.12 -m venv .venv
.venv\Scripts\pip install -r requirements.txt
start.bat                      :: сервер + открытие браузера
run_tests.bat                  :: тесты + стресс-проверка 2000 узлов
```

Автономная версия без сервера (данные в браузере):
`python tools/build_standalone.py` → `dist/LifeGraph-standalone.html`.

ИИ опционален: нужна [Ollama](https://ollama.com) с моделью `qwen3:8b`
(настройки — `data/device.json`, проверка качества — `ai_eval.bat`).