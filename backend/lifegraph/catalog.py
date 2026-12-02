"""Справочники: типы узлов, типы связей, статусы.

Чтобы добавить новый тип узла или связи, достаточно дописать его сюда
и в справочник интерфейса (frontend/js/data.js: TYPES / EDGE_TYPES).
"""
NODE_TYPES = {
    "sphere": "Сфера жизни",
    "goal": "Цель",
    "action": "Действие",
    "habit": "Привычка",
    "skill": "Навык / качество",
    "metric": "Метрика",
    "barrier": "Барьер",
    "resource": "Ресурс",
    "element": "Элемент",
}

ELEMENT_NATURES = {"entity": "Сущность", "property": "Свойство", "state": "Состояние",
                   "process": "Процесс", "event": "Событие", "intention": "Намерение",
                   "representation": "Представление"}

EDGE_TYPES = {
    "relates": "относится к",
    "part": "часть",
    "influences": "влияет",
    "requires": "требует",
    "measures": "измеряет",
    "uses": "использует",
}

JOURNAL_TYPES = {
    "entry": "запись", "thought": "мысль", "reflection": "рефлексия", "goal": "цель", "idea": "идея",
    "error": "ошибка", "insight": "инсайт", "plan": "план", "eval": "оценка",
    "discovery": "что сегодня узнал нового", "event": "событие", "question": "вопрос",
}

STATUSES = {"idea", "active", "paused", "done", "dropped"}
CHECK_RESULTS = {"done", "partial", "skip"}

# Поля узла, которые хранятся в отдельных столбцах; всё остальное — в props (JSON)
NODE_COLUMNS = {"id", "type", "title", "desc", "tags", "importance", "status", "archived", "created", "updated", "pos"}
