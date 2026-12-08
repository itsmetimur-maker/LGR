'use strict';
/* ================= ИИ: связь интерфейса с локальной моделью через сервер =================
   Режимы: «Помощник», «Анализ дневника», «Обзор периода», «Аудит модели жизни».
   Если ИИ на этом компьютере выключен или недоступен — чат работает на шаблонах (chat.js),
   а тяжёлые запросы можно поставить в очередь «сделать дома». */
const AI = {
  status: null, mode: 'assistant', days: 30, includeFinance: false, checking: false, modelWatchInstalled: false, reviewTimer: null, dailyBusy: false, dailyPending: false, llmBusy: false, chatBusy: false, cancelRequested: false, llmTail: Promise.resolve(),

  get on(){ return !!(Store.server && this.status && this.status.enabled); },

  async refresh(){
    if (!Store.server) { this.status = null; this.renderBar(); return null; }
    this.checking = true; this.renderBar();
    try { const r = await fetch('api/ai/status', {cache: 'no-store'}); this.status = await r.json(); }
    catch(e) { this.status = null; }
    this.checking = false; this.renderBar();
    this.watchModelChanges();
    return this.status;
  },

  /** После изменения пользовательских данных откладывает анализ, чтобы не запускать его на каждый ввод символа. */
  watchModelChanges(){
    if (this.modelWatchInstalled || !Store.server || typeof Store.on !== 'function') return;
    this.modelWatchInstalled = true;
    Store.on(() => {
      if (!Store.server || !this.on || !this.status?.autoDaily) return;
      clearTimeout(this.reviewTimer);
      this.reviewTimer = setTimeout(async () => {
        this.reviewTimer = null;
        const status = await this.refresh();
        if (status?.autoDaily) this.makeDailyInsight();
      }, 4000);
    });
  },

  /** Сжатая сводка аналитики для модели: ИИ объясняет готовые цифры, а не считает сам */
  snapshot(days=30){
    const goals = D.nodes('goal').filter(g => ['active', 'idea', 'paused'].includes(g.status)).map(g => {
      const p = Analytics.progress(g.id), f = Analytics.forecast(g.id);
      return {id: g.id, title: g.title, progress: p ? round(p.value, 2) : null, forecast: f ? f.text : ''};
    });
    const I = Analytics.influence();
    const influence = D.nodes().filter(n => !['goal', 'sphere'].includes(n.type)).map(n => ({id: n.id, title: n.title, score: Math.round(I.score.get(n.id)?.score || 0)}))
      .sort((a, b) => b.score - a.score).slice(0, 8);
    const comparison = Analytics.periodComparison(days);
    const corr = Analytics.correlations(days).pairs.filter(p => Math.abs(p.rho) >= 0.3).sort((a, b) => Math.abs(b.rho) - Math.abs(a.rho)).slice(0, 4)
      .map(p => `«${p.a.title}» → «${p.b.title}»${p.lag ? ` через ${p.lag} дн.` : ''}: ${fmtNum(p.rho)}`);
    return {
      goals,
      diagnostics: Analytics.diagnostics().slice(0, 10).map(d => ({title: d.title, text: d.text})),
      periodComparison: comparison,
      correlationInfo: {days, minMatchedPoints: 30, windowCanSupportCorrelation: days >= 30, availablePairs: Analytics.correlations(days).pairs.length},
      habits: D.nodes('habit').map(h => ({id: h.id, title: h.title, rate: Analytics.adherence(h.id, days)?.rate ?? null})),
      balance: Analytics.sphereBalance(days).map(b => ({sphere: b.sphere.title, actual: b.count ? round(b.actual, 2) : null, desired: round(b.desired, 2), count: b.count})),
      influence, correlations: corr,
    };
  },

  async post(url, body){
    const r = await fetch(url, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body || {})});
    const j = await r.json().catch(() => ({}));
    if (!r.ok) { const e = new Error(j.error || ('HTTP ' + r.status)); e.status = r.status; throw e; }
    return j;
  },
  async cancel(){
    if (!this.chatBusy || this.cancelRequested) return false;
    this.cancelRequested = true; this.renderBar();
    try {
      const r = await fetch('api/ai/cancel', {method:'POST'});
      const j = await r.json().catch(() => ({}));
      if (!r.ok) { const e = new Error(j.error || ('HTTP ' + r.status)); e.status = r.status; throw e; }
      if (!j.cancelled) this.cancelRequested = false;
      this.renderBar();
      return !!j.cancelled;
    } catch(e) {
      this.cancelRequested = false; this.renderBar();
      throw e;
    }
  },
  async withLLM(task){
    const previous = this.llmTail;
    let release;
    this.llmTail = new Promise(resolve => { release = resolve; });
    await previous;
    this.llmBusy = true; this.renderBar();
    try { return await task(); }
    finally { this.llmBusy = false; this.cancelRequested = false; this.renderBar(); release(); }
  },
  ask(mode, text, webQueries, focus=App.sel?.kind === 'node' ? App.sel.id : null){
    const period = mode === 'assistant' ? 30 : this.days;
    return this.withLLM(() => {
      this.chatBusy = true; this.renderBar();
      return this.post('api/ai/chat', {mode, text, analytics: this.snapshot(period), focus,
        days: mode === 'assistant' ? null : this.days, webQueries: webQueries || null,
        includeFinance: mode === 'assistant' && this.includeFinance});
    }).finally(() => { this.chatBusy = false; this.cancelRequested = false; this.renderBar(); });
  },

  /** Короткий фоновый разбор новых записей; повторные вызовы сворачиваются backend-отпечатком. */
  async makeDailyInsight(){
    if (!this.on || !this.status?.autoDaily) return;
    if (this.dailyBusy) { this.dailyPending = true; return; }
    this.dailyBusy = true; this.renderBar();
    try {
      const r = await this.withLLM(() => this.post('api/ai/daily', {analytics: this.snapshot()}));
      if (r.updated && r.reply && typeof Chat !== 'undefined') {
        const message = Chat.bot('<div class="small" style="font-weight:700;margin-bottom:7px">Ежедневное наблюдение LifeGraph</div><div>' + this.md(r.reply) + '</div>');
        const bub = message.querySelector('.bub');
        const st = r.stats || {};
        if (st.ms) bub.insertAdjacentHTML('beforeend', '<div class="faint small" style="margin-top:6px">Фоновый разбор · ' + fmtNum(st.ms / 1000) + ' с</div>');
        Chat.addCopyButton(bub);
        toast('ИИ подготовил новое ежедневное наблюдение — открой чат', null, true);
      }
    } catch(e) {
      console.warn('Ежедневный анализ LifeGraph не выполнен:', e);
    } finally {
      this.dailyBusy = false; this.renderBar();
      if (this.dailyPending) {
        this.dailyPending = false;
        setTimeout(() => this.makeDailyInsight(), 1200);
      }
    }
  },

  /* ---------- интернет: запросы всегда показываются перед отправкой ---------- */
  async confirmWeb(text){
    let qs; try { qs = (await this.withLLM(() => this.post('api/ai/web/plan', {text: text || '', analytics: this.snapshot()}))).queries; } catch(e) { if (e.status === 409 && e.message.includes('Запрос отменён')) throw e; toast('Не удалось составить запрос: ' + e.message, 'bad'); return null; }
    if (!qs.length) return null;
    return new Promise(res => {
      UI.open(`<h3>Поиск в интернете</h3>
        <div class="muted small" style="margin-bottom:10px">В интернет уйдёт <b>только этот текст</b> (${this.status.webProvider === 'wikipedia' ? 'в Википедию' : 'в DuckDuckGo'}). Ваши записи, цели и цифры не отправляются. Запросы можно исправить; пустая строка не отправляется.</div>
        ${qs.map((q, i) => `<input class="inp" style="margin-bottom:6px" data-wq="${i}" value="${esc(q)}">`).join('')}
        <div class="actions"><button class="btn" id="wqNo">Без интернета</button><button class="btn primary" id="wqYes" autofocus>Искать</button></div>`);
      $('#wqNo').onclick = () => { UI.close(); res(null); };
      $('#wqYes').onclick = () => { const v = $$('[data-wq]').map(i => i.value.trim()).filter(Boolean); UI.close(); res(v.length ? v : null); };
    });
  },
  srcLink(x){
    if (x.kind === 'web' || x.url) return `<a href="${esc(x.url)}" target="_blank" rel="noopener noreferrer">${esc(x.title)}</a> <span class="faint">${esc(x.site || 'интернет')}</span>`;
    if (x.chunk) return `<a href="#" data-act="kbChunk" data-id="${x.chunk}">${esc(x.title)}, ${esc(x.locator || '')}</a> <span class="faint">библиотека</span>`;
    return esc(x.title || '');
  },

  /* ---------- подсказки ---------- */
  suggestions: [], suggBusy: false, suggNotes: [],
  async loadSuggestions(){
    if (!Store.server) return;
    try { this.suggestions = await (await fetch('api/ai/suggestions', {cache: 'no-store'})).json(); } catch(e) { this.suggestions = []; }
    this.renderSuggestions();
  },
  async makeSuggestions(withWeb, notify=false){
    if (this.suggBusy) return; this.suggBusy = true; this.suggNotes = []; this.renderSuggestions();
    try {
      let wq = null; if (withWeb && this.status?.web) wq = await this.confirmWeb('');
      const r = await this.withLLM(() => this.post('api/ai/suggest', {analytics: this.snapshot(), webQueries: wq}));
      this.suggestions = r.suggestions; this.suggNotes = r.notes || [];
      if (!r.added.length && !this.suggNotes.length) this.suggNotes = ['Новых подсказок нет — ИИ не нашёл, что добавить к уже предложенному.'];
      if (notify && r.added.length) Chat.bot('<div class="small" style="font-weight:700;margin-bottom:7px">Анализ модели жизни</div>' + esc('Я обнаружил изменения в модели жизни и подготовил предложения: ' + r.added.map(x => x.title).join('; ') + '. Посмотри предложения ниже и реши, что принять.'));
    } catch(e) { this.suggNotes = ['Не удалось получить подсказки: ' + e.message]; }
    this.suggBusy = false; await this.refresh(); this.renderSuggestions();
  },
  async decide(id, status){
    const sg = this.suggestions.find(x => x.id === id); if (!sg) return;
    let created = [];
    if (status === 'accepted' || status === 'open') {
      const r = Chat.run(sg.commands); created = r.created;
      if (sg.commands.length) toast('Подсказка применена', null, true);
    }
    try { await this.post('api/ai/suggestions/' + id, {status: status === 'open' ? 'accepted' : status}); } catch(e) { toast(e.message, 'bad'); }
    this.suggestions = this.suggestions.filter(x => x.id !== id); this.renderSuggestions();
    if (status === 'open') { const target = created[0] || sg.commands.map(c => c.id || c.target).find(x => x && D.node(x)); if (target) { App.select(target); App.panelTab = 'props'; App.renderPanel(); } }
  },
  suggHtml(){
    const SRC = {data: ['ваши данные', ''], library: ['библиотека', 'acc'], web: ['интернет', 'warn'], general: ['общая рекомендация, без источника', '']};
    const canAsk = this.on;
    let h = `<h3>Анализ модели жизни <span class="sub">${this.suggestions.length ? this.suggestions.length + ' предложений · решение за вами' : ''}</span></h3>`;
    h += this.suggestions.map(sg => `<div class="sugg">
        <div class="row" style="align-items:flex-start"><b style="flex:1">${esc(sg.title)}</b><span class="pill ${SRC[sg.source]?.[1] || ''}">${SRC[sg.source]?.[0] || sg.source}</span></div>
        <div class="small muted" style="margin:3px 0">${esc(sg.reason)}</div>
        ${sg.source === 'library' || sg.source === 'web' ? `<div class="small" style="margin:3px 0">Источник: ${this.srcLink(sg.src)}${sg.src.excerpt ? `<div class="faint" style="margin-top:2px">«${esc(sg.src.excerpt.slice(0, 220))}${sg.src.excerpt.length > 220 ? '…' : ''}»</div>` : ''}</div>` : ''}
        ${sg.commands.length ? `<ul class="small" style="margin:4px 0 6px;padding-left:18px">${sg.commands.map(c => `<li>${Chat.describe(c, sg.commands)}</li>`).join('')}</ul>` : '<div class="small faint" style="margin:4px 0 6px">Совет без изменений в графе.</div>'}
        <div class="row wrap"><button class="btn sm primary" data-act="suggDecide" data-id="${sg.id}" data-v="accepted">${sg.commands.length ? 'Принять' : 'Учту'}</button>
          ${sg.commands.length ? `<button class="btn sm" data-act="suggDecide" data-id="${sg.id}" data-v="open" title="Применить и открыть узел для правки">Принять и изменить</button>` : ''}
          <button class="btn sm" data-act="suggDecide" data-id="${sg.id}" data-v="snoozed" title="Напомнить через неделю">Позже</button>
          <button class="btn sm ghost danger" data-act="suggDecide" data-id="${sg.id}" data-v="rejected" title="Больше не предлагать">Отклонить</button></div></div>`).join('');
    if (!this.suggestions.length) h += `<div class="muted small" style="margin-bottom:8px">${canAsk ? 'Сейчас подсказок нет.' : Store.server ? 'ИИ на этом компьютере выключен. Подсказки, приготовленные на компьютере с ИИ, появятся здесь после синхронизации.' : 'Подсказки доступны при работе через сервер.'}</div>`;
    h += this.suggNotes.map(n => `<div class="small faint" style="margin:4px 0">${esc(n)}</div>`).join('');
    if (canAsk) h += `<div class="row wrap" style="margin-top:8px"><button class="btn sm" data-act="suggMake" ${this.suggBusy ? 'disabled' : ''}>${this.suggBusy ? 'ИИ думает…' : 'Что посоветуешь?'}</button>
      ${this.status.web ? `<button class="btn sm" data-act="suggMake" data-web="1" ${this.suggBusy ? 'disabled' : ''}>…с поиском в интернете</button>` : ''}
      <span class="faint small">источники: ваши данные${this.status.library && this.status.libraryDocs ? ' + библиотека (' + this.status.libraryDocs + ')' : ''}${this.status.web ? ' + интернет по кнопке' : ''}</span></div>`;
    return h;
  },
  renderSuggestions(){ const el = $('#suggCard'); if (el) el.innerHTML = this.suggHtml(); },
  /** Периодический анализ модели жизни при запуске. Интернет автоматически не используется. */
  async autoSuggest(){
    await this.loadSuggestions();
    const hasPersonalData = D.s.nodes.length > 0 || Object.keys(D.s.journal || {}).length > 0;
    if (this.on && hasPersonalData && this.status.autoSuggest && this.status.suggestionDue && this.suggestions.length < 3) this.makeSuggestions(false, true);
  },

  async queue(mode, text){
    const period = mode === 'assistant' ? 30 : this.days;
    const r = await fetch('api/ai/queue', {method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({mode, text, days: mode === 'assistant' ? null : this.days, analytics: this.snapshot(period)})});
    if (!r.ok) throw new Error((await r.json().catch(() => ({}))).error || 'ошибка');
    await this.refresh();
  },
  async runQueue(){
    const r = await this.withLLM(() => fetch('api/ai/queue/run', {method: 'POST'})); const j = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(j.error || 'ошибка');
    const items = await (await fetch('api/ai/queue', {cache: 'no-store'})).json();
    await this.refresh();
    return items.filter(x => j.some(d => d.id === x.id));
  },
  async history(limit=8){ try { return await (await fetch('api/ai/history?limit=' + limit, {cache: 'no-store'})).json(); } catch(e) { return []; } },
  async config(patch){
    const r = await fetch('api/ai/config', {method: 'PUT', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({ai: patch})});
    if (!r.ok) throw new Error((await r.json().catch(() => ({}))).error || 'ошибка');
    const status = await this.refresh();
    if (patch.autoDaily === true) this.makeDailyInsight();
    return status;
  },

  /** Простой Markdown → HTML: **жирный**, списки «- » и «1.», абзацы */
  md(text){
    const lines = esc(String(text || '').trim()).split(/\n/); let html = '', list = null;
    const close = () => { if (list) { html += `</${list}>`; list = null; } };
    for (let l of lines) {
      l = l.replace(/\*\*(.+?)\*\*/g, '<b>$1</b>');
      let m;
      if ((m = l.match(/^\s*[-•*]\s+(.*)$/))) { if (list !== 'ul') { close(); html += '<ul class="md">'; list = 'ul'; } html += `<li>${m[1]}</li>`; }
      else if ((m = l.match(/^\s*\d+[.)]\s+(.*)$/)) && !/^<b>/.test(l.trim())) { if (list !== 'ol') { close(); html += '<ol class="md">'; list = 'ol'; } html += `<li>${m[1]}</li>`; }
      else { close(); html += l.trim() ? `<div>${l}</div>` : '<div style="height:6px"></div>'; }
    }
    close(); return html;
  },

  renderBar(){
    const el = $('#aiBar'); if (!el) return;
    const s = this.status; const modes = [['assistant', 'Помощник'], ['journal', 'Анализ дневника'], ['review', 'Обзор периода'], ['audit', 'Аудит модели жизни']];
    let badge;
    if (!Store.server) badge = '<span class="pill" title="Файл открыт без сервера">ИИ недоступен — шаблоны</span>';
    else if (this.checking && !s) badge = '<span class="pill">проверяю ИИ…</span>';
    else if (this.on) badge = `<span class="pill good" title="${esc(s.url)}">ИИ: ${esc(s.model)}${this.dailyBusy ? ' · фоновый анализ…' : this.llmBusy ? ' · выполняет запрос…' : ''}</span>`;
    else badge = `<span class="pill" title="${esc(s?.error || '')}">ИИ выключен — шаблоны</span>`;
    const q = s?.queue ? (this.on ? `<button class="btn sm" data-act="aiQueueRun">Очередь: ${s.queue} — выполнить</button>` : `<span class="pill warn" title="Выполнится на компьютере с ИИ">в очереди: ${s.queue}</span>`) : '';
    el.innerHTML = `<div class="seg">${modes.map(([k, l]) => `<button class="${this.mode === k ? 'on' : ''}" data-act="aiMode" data-v="${k}">${l}</button>`).join('')}</div>
      ${this.mode !== 'assistant' ? `<select class="inp sm" data-ch="aiDays" title="Период">${[[7, '7 дней'], [14, '14 дней'], [30, '30 дней'], [90, '90 дней']].map(([v, l]) => `<option value="${v}" ${this.days == v ? 'selected' : ''}>${l}</option>`).join('')}</select>` : ''}
      ${this.on && this.mode === 'assistant' ? `<label class="chk small" title="Передать агрегированную сводку счетов, денежных потоков и бюджетов в текущий запрос к локальному ИИ. Список операций и личные заметки не передаются."><input type="checkbox" data-ch="aiFinance" ${this.includeFinance ? 'checked' : ''}> Финансы</label>` : ''}
      ${this.on && this.mode !== 'audit' ? `<label class="chk small" title="Искать ответы в загруженных книгах и статьях"><input type="checkbox" data-ch="aiSrc" data-k="library" ${s.library ? 'checked' : ''}> Библиотека${s.libraryDocs ? ' (' + s.libraryDocs + ')' : ''}</label>
        <label class="chk small" title="На вопросы — поиск в интернете. Запрос показывается перед отправкой"><input type="checkbox" data-ch="aiSrc" data-k="web" ${s.web ? 'checked' : ''}> Интернет</label>` : ''}
      <span style="flex:1"></span>${q}${badge}`;
    const sug = $('#chatSuggest'); if (sug) sug.style.display = this.mode === 'assistant' ? '' : 'none';
    const inp = $('#chatInput');
    if (inp) inp.placeholder = this.mode === 'assistant' ? 'Например: «Добавь цель повысить выносливость» или «Покажи слабые места»   ( / — фокус )'
      : this.mode === 'journal' ? 'Вопрос к дневнику (необязательно), например: «что выбивает меня из колеи?» — и Enter'
      : this.mode === 'audit' ? 'Дополнительный фокус аудита (необязательно) — или оставьте пустым для полного аудита' : 'Вопрос к обзору (необязательно) — и Enter';
    const chat = $('#chat');
    const working = this.on && (this.llmBusy || this.dailyBusy || this.suggBusy);
    if (chat) chat.classList.toggle('ai-working', !!working);
    const activity = $('#chatAiStatus');
    if (activity) {
      activity.hidden = !working;
      activity.textContent = working ? 'Обрабатываю запрос…' : '';
    }
    const cancelButton = $('#chatAiCancel');
    if (cancelButton) {
      cancelButton.hidden = !this.chatBusy;
      cancelButton.disabled = !!this.cancelRequested;
      cancelButton.textContent = this.cancelRequested ? 'Отмена…' : 'Прервать';
      cancelButton.title = this.cancelRequested ? 'Останавливаю генерацию на сервере' : 'Прервать текущий запрос к ИИ';
    }
  },
};
