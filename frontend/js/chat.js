'use strict';
/* ================= ИИ-чат (прототип: разбор фраз правилами) =================
   Формат команд совпадает с тем, что в рабочей версии будет выдавать локальная LLM:
   [{op:'create_node', type, title, parent?}, {op:'link', source, target, type, weight}, ...]
   Ссылки «$0», «$1» указывают на узлы, созданные предыдущими командами пакета. */
const TYPE_WORDS = [
  [/^(цел[ьиейюя]+|подцел[ьиейюя]+)$/, 'goal'], [/^(действи[еяюй]+|задач[аиуе]|шаг[аиу]?)$/, 'action'], [/^(привычк[аиуе]|привычкой)$/, 'habit'],
  [/^(навык[аиуом]*|качеств[оауом]+)$/, 'skill'], [/^(метрик[аиуе]|метрикой|показател[ьяюем]+)$/, 'metric'], [/^(барьер[аыуом]*|ограничени[еяюм]+|помех[аиу])$/, 'barrier'],
  [/^(ресурс[аыуом]*)$/, 'resource'], [/^(сфер[аыуе]|сферой)$/, 'sphere'], [/^(узел|узла|узлом|узлу)$/, null],
];
const cap = s => s.charAt(0).toUpperCase() + s.slice(1);
const is_question_like = t => /\?\s*$/.test(t) || /^(как|что|почему|зачем|какой|какая|какие|когда|сколько|где|чем|стоит ли|нужно ли|можно ли|посоветуй|подскажи|расскажи)(\s|$)/i.test(t.trim());
const stripQ = s => s.trim().replace(/^[«"'“]|[»"'”]$/g, '').trim();

const Chat = {
  cards: {}, n: 0,
  init(){
    this.setSize('normal');
    this.renderPrompts();
    $('#chatInput').addEventListener('keydown', e => { if (e.key === 'Enter') { e.preventDefault(); this.send(e.target.value); } if (e.key === 'Escape') { e.target.blur(); } });
    $('#chatLog').addEventListener('click', e => {
      const button = e.target.closest('[data-chat-copy]');
      if (button) this.copyAnswer(button);
    });
    AI.renderBar();
    AI.refresh().then(s => {
      this.bot(AI.on ? `Привет! Я — помощник на локальной модели ${esc(s.model)}. Понимаю обычную речь: создаю узлы и связи, отмечаю привычки, записываю метрики, объясняю аналитику. Режимы «Анализ дневника», «Обзор периода» и «Аудит модели жизни» — над строкой ввода.\nЛюбое изменение сначала показываю карточкой — применяется только после вашего подтверждения.`
        : `Привет! Я помогаю вести граф: создаю узлы и связи, ищу слабые места, объясняю расчёты.\nЛюбое изменение сначала показываю карточкой — применяется только после вашего подтверждения.\n<span class="faint small">${Store.server ? 'ИИ на этом компьютере выключен — работаю по шаблонам фраз. Сложные запросы можно поставить в очередь «сделать дома».' : 'Файл открыт без сервера — работаю по шаблонам фраз.'}</span>`);
      if (AI.on) this.showHistory();
      AI.makeDailyInsight();
      AI.autoSuggest();
    });
  },
  renderPrompts(){
    const prompts = D.s.settings.assistantPrompts || [];
    $('#chatSuggest').innerHTML = prompts.map(p => `<button class="btn sm" data-act="chatSug" data-v="${esc(p.text)}" title="${esc(p.text)}">${esc(p.text)}</button>`).join('');
  },
  open(v){
    if (v) {
      if (window.innerWidth <= 760) this.setSize('expanded');
      else if ($('#app').classList.contains('assistant-collapsed')) this.setSize('normal');
      setTimeout(() => $('#chatInput').focus(), 30);
    }
  },
  setSize(size){
    const app = $('#app');
    app.classList.remove('assistant-collapsed','assistant-expanded');
    if (size === 'collapsed') app.classList.add('assistant-collapsed');
    if (size === 'expanded') app.classList.add('assistant-expanded');
    const collapse = $('.chat-collapse');
    const expand = $('[data-act="chatExpand"]');
    if (collapse) {
      collapse.textContent = size === 'collapsed' ? '›' : '‹';
      collapse.title = size === 'collapsed' ? 'Развернуть панель' : 'Свернуть панель';
      collapse.setAttribute('aria-label', collapse.title);
    }
    if (expand) {
      expand.textContent = size === 'expanded' ? '↔' : '↔';
      expand.title = size === 'expanded' ? 'Обычная ширина панели' : 'Расширить панель';
      expand.setAttribute('aria-label', expand.title);
    }
  },
  toggleSize(){
    if (window.innerWidth <= 760) {
      const expanded = $('#app').classList.contains('assistant-expanded');
      this.setSize(expanded ? 'collapsed' : 'expanded');
      return;
    }
    const collapsed = $('#app').classList.contains('assistant-collapsed');
    this.setSize(collapsed ? 'normal' : 'collapsed');
  },
  toggleExpand(){
    const expanded = $('#app').classList.contains('assistant-expanded');
    this.setSize(expanded ? 'normal' : 'expanded');
  },
  push(who, html){
    const el = document.createElement('div');
    el.className = 'msg ' + who;
    el.innerHTML = `<div class="bub">${html}</div>`;
    if (who === 'bot') this.addCopyButton(el.querySelector('.bub'));
    $('#chatLog').appendChild(el);
    $('#chatLog').scrollTop = 1e9;
    return el;
  },
  bot(html){ return this.push('bot', html); },
  addCopyButton(bub){
    if (!bub || bub.querySelector('[data-chat-copy]')) return;
    const copy = document.createElement('button');
    copy.type = 'button';
    copy.className = 'chat-copy';
    copy.dataset.chatCopy = '1';
    copy.title = 'Скопировать ответ';
    copy.setAttribute('aria-label', 'Скопировать ответ');
    copy.innerHTML = '<svg viewBox="0 0 16 16" aria-hidden="true"><rect x="5" y="5" width="9" height="10" rx="1.5"></rect><path d="M11 3V2.5A1.5 1.5 0 0 0 9.5 1h-7A1.5 1.5 0 0 0 1 2.5v8A1.5 1.5 0 0 0 2.5 12H4"></path></svg>';
    bub.appendChild(copy);
  },
  async copyAnswer(button){
    const bub = button.closest('.bub');
    if (!bub) return;
    const clone = bub.cloneNode(true);
    clone.querySelectorAll('button').forEach(x => x.remove());
    const text = clone.innerText.trim();
    if (!text) return;
    try {
      if (navigator.clipboard && window.isSecureContext) {
        await navigator.clipboard.writeText(text);
      } else {
        const field = document.createElement('textarea');
        field.value = text;
        field.style.position = 'fixed';
        field.style.opacity = '0';
        document.body.appendChild(field);
        field.select();
        const copied = document.execCommand('copy');
        field.remove();
        if (!copied) throw new Error('Копирование недоступно');
      }
      button.title = 'Скопировано';
      button.setAttribute('aria-label', 'Скопировано');
      button.classList.add('copied');
    } catch(e) {
      button.title = 'Не удалось скопировать';
      button.setAttribute('aria-label', 'Не удалось скопировать');
    }
  },
  async send(text){
    text = (text || '').trim(); const mode = AI.mode;
    if (mode === 'assistant' && !text) return;
    $('#chatInput').value = ''; this.open(true);
    const label = mode === 'assistant' ? text : `${mode === 'journal' ? 'Анализ дневника' : mode === 'audit' ? 'Аудит модели жизни' : 'Обзор периода'} за ${AI.days} дн.${text ? ': ' + text : ''}`;
    this.push('me', esc(label)); const wait = this.bot('<span class="faint">…</span>'); const bub = wait.querySelector('.bub');
    const done = html => { bub.innerHTML = html; this.addCopyButton(bub); $('#chatLog').scrollTop = 1e9; };
    if (AI.on) {
      bub.innerHTML = `<span class="faint">ИИ думает…${mode === 'assistant' ? '' : ' Анализ периода может занять до минуты.'}</span>`;
      try {
        let wq = null;
        if (mode === 'assistant' && AI.status.web && is_question_like(text)) {
          bub.innerHTML = '<span class="faint">Готовлю поисковый запрос…</span>';
          wq = await AI.confirmWeb(text);
          bub.innerHTML = `<span class="faint">ИИ думает…${wq ? ' Ищу в интернете: ' + wq.map(esc).join('; ') : ''}</span>`;
        }
        done(this.renderAI(await AI.ask(mode, text, wq)));
      }
      catch(e) {
        const fb = mode === 'assistant' ? '<br><span class="faint small">Ответ по шаблонам:</span><br>' + this.interpret(text) : '';
        done(`<span style="color:var(--bad)">ИИ не ответил: ${esc(e.message)}</span>${fb}`);
        AI.refresh();
      }
      return;
    }
    if (mode !== 'assistant') return done(this.queueOffer(mode, text, 'ИИ на этом компьютере выключен или недоступен, а анализ дневника и обзор делает только ИИ.'));
    setTimeout(() => { let r; try { r = this.interpret(text); } catch(e) { console.error(e); r = 'Ошибка разбора: ' + esc(e.message); }
      if (Store.server && /Не понял запрос/.test(r)) r += this.queueOffer('assistant', text, '');
      done(r); }, 200);
  },
  queueOffer(mode, text, why){
    if (!Store.server) return why ? esc(why) : '';
    return `${why ? esc(why) + '<br>' : ''}<button class="btn sm" style="margin-top:6px" data-act="aiQueue" data-mode="${mode}" data-text="${esc(text)}">Поставить в очередь «сделать дома»</button>`;
  },
  responseTitle(mode){
    return ({
      assistant: '⚡ Анализ на лету',
      journal: 'Анализ дневника',
      review: 'Обзор периода',
      audit: 'Аудит модели жизни',
    })[mode] || 'Ответ ИИ';
  },
  renderAI(r){
    let html = `<div class="small" style="font-weight:700;margin-bottom:7px">${esc(this.responseTitle(r.mode))}</div>` + AI.md(r.reply);
    if (r.commands && r.commands.length) html = this.card(html, r.commands, 'предложено ИИ — проверьте перед применением');
    if (r.notes && r.notes.length) html += `<div class="faint small" style="margin-top:6px">${r.notes.map(esc).join('<br>')}</div>`;
    if (r.sources && r.sources.length) html += `<div class="small" style="margin-top:8px"><span class="muted">Источники:</span>${r.sources.map(x => `<div>[${esc(x.key)}] ${AI.srcLink(x)}</div>`).join('')}</div>`;
    if (r.auditComplete === false && Array.isArray(r.auditDiagnostics) && r.auditDiagnostics.length) {
      const failed = [...r.auditDiagnostics].reverse().find(x => !x.complete || x.validationError);
      if (failed) {
        const details = [
          failed.validationError || 'Проверка структуры не пройдена.',
          failed.responseExcerpt ? 'Фрагмент ответа модели (до 600 символов):\n' + failed.responseExcerpt : ''
        ].filter(Boolean).join('\n\n');
        html += `<details class="faint small" style="margin-top:8px"><summary>Диагностика неудачного прохода ${esc(failed.pass || '')}</summary><pre style="white-space:pre-wrap;overflow-wrap:anywhere;margin:6px 0">${esc(details)}</pre></details>`;
      }
    }
    const st = r.stats || {};
    html += `<div class="faint small" style="margin-top:6px">${esc(st.model || '')} · ${st.ms ? fmtNum(st.ms / 1000) + ' с' : ''}${st.tokensPerSec ? ' · ' + fmtNum(st.tokensPerSec) + ' ток/с' : ''}</div>`;
    return html;
  },
  async showHistory(){
    const h = await AI.history(6); if (!h.length) return;
    this.bot(`<span class="faint small">Последние сообщения из прошлых разговоров с ИИ (память хранится в базе):</span>`);
    h.forEach(m => this.push(m.role === 'user' ? 'me' : 'bot', m.role === 'user' ? esc(m.content) : AI.md(m.content)));
  },

  /* ---------- поиск узла по фразе ---------- */
  ref(phrase){
    let words = stripQ(phrase).split(/\s+/); let type;
    for (const [re, t] of TYPE_WORDS) if (re.test(words[0]?.toLowerCase())) { type = t; words = words.slice(1); break; }
    const q = stripQ(words.join(' ')); if (!q) return {q, type, list: []};
    let list = D.findByTitle(q, type || undefined); let typeMiss = false;
    if (!list.length && type) { list = D.findByTitle(q); typeMiss = list.length > 0; }
    return {q, type, list: list.map(x => x.n), top: list[0], ambiguous: list.length > 1 && list[0].score - list[1].score < 15 && list[0].score < 100, typeMiss};
  },
  choose(r, rebuild){ // уточнение при неоднозначности
    return `Нашёл несколько подходящих узлов для «${esc(r.q)}». Какой имеется в виду?<div class="row wrap" style="margin-top:6px">${r.list.slice(0, 5).map(n => `<button class="btn sm" data-act="chatSug" data-v="${esc(rebuild(n.title))}">${TYPES[n.type].icon} ${esc(n.title)}</button>`).join('')}</div>`;
  },

  /* ---------- карточка команд ---------- */
  card(intro, cmds, note=''){
    const id = 'c' + (++this.n); this.cards[id] = {cmds, state: 'new'};
    const desc = c => {
      const nm = x => x?.startsWith?.('$') ? `«${esc(cmds[+x.slice(1)].title)}» (новый)` : `«${esc(D.node(x)?.title)}»`;
      if (c.op === 'create_node') return `Создать ${TYPES[c.type].short.toLowerCase()} <b>«${esc(c.title)}»</b>${c.parent ? ' как часть ' + nm(c.parent) : ''}${c.desc ? `<div class="faint small">Описание: ${esc(c.desc)}</div>` : ''}${c.schedule ? ` (${c.schedule.mode==='perWeek' ? c.schedule.n + ' раз в неделю' : 'по расписанию'})` : ''}`;
      if (c.op === 'link') return `Связать ${nm(c.source)} —<b>${EDGE_TYPES[c.type].label}${c.type==='influences' ? ' ' + (c.weight > 0 ? '+' : '') + c.weight : ''}</b>→ ${nm(c.target)}`;
      if (c.op === 'update_node') return `Изменить ${nm(c.id)}: ${Object.entries(c.patch).map(([k,v]) => `${({status:'статус', importance:'важность', countermeasure:'контрмера', desc:'описание', title:'название', tags:'теги'})[k] || k} → <b>${esc(k==='status' ? STATUSES[v] : v)}</b>`).join(', ')}`;
      if (c.op === 'archive_node') return `Перенести в архив ${nm(c.id)}`;
      if (c.op === 'check') return `Отметить ${nm(c.id)}: <b>сделано</b> за ${fmtDate(c.date)}`;
      if (c.op === 'set_metric') return `Записать ${nm(c.id)} = <b>${fmtNum(c.value)}</b> за ${fmtDate(c.date)}`;
      return esc(JSON.stringify(c));
    };
    return `${intro}<div class="cmdcard" id="${id}"><ul>${cmds.map(c => `<li>${desc(c)}</li>`).join('')}</ul>
      <details><summary class="small muted" style="cursor:pointer">JSON-команды (${cmds.length})</summary><pre>${esc(JSON.stringify(cmds, null, 1))}</pre></details>
      <div class="row" data-cbtns><button class="btn sm primary" data-act="cmdApply" data-id="${id}">Применить</button><button class="btn sm" data-act="cmdCancel" data-id="${id}">Отмена</button>${note ? `<span class="small faint">${note}</span>` : ''}</div></div>`;
  },
  /** Выполнить команды ИИ. Возвращает {created: [id…], undo: число шагов отмены} */
  run(cmds){
    const before = Store.undoStack.length; const created = [];
    const R = x => (typeof x === 'string' && x.startsWith('$')) ? created[+x.slice(1)] : x;
    Store.originOverride = 'ai';
    try {
      cmds.forEach((cmd, i) => {
        if (cmd.op === 'create_node') { const extra = {}; ['schedule','importance','tags','deadline','due','subtype','unit','kind','desc'].forEach(k => cmd[k] !== undefined && (extra[k] = cmd[k]));
          const n = Ops.addNode(cmd.type, cmd.title, extra, cmd.parent ? {target: R(cmd.parent), type: 'part', weight: 1} : null, 'ai'); created[i] = n.id; }
        else if (!['source','target','id'].every(k => cmd[k] === undefined || R(cmd[k]) && D.node(R(cmd[k])))) toast('Пропущено: узел из подсказки больше не существует', 'bad');
        else if (cmd.op === 'link') Ops.addEdge(R(cmd.source), R(cmd.target), cmd.type, cmd.weight, 'ai');
        else if (cmd.op === 'update_node') Ops.updateNode(R(cmd.id), cmd.patch, `ИИ: изменён «${D.node(R(cmd.id)).title}»`);
        else if (cmd.op === 'archive_node') Ops.archive(R(cmd.id));
        else if (cmd.op === 'check') Ops.setCheck(cmd.date, R(cmd.id), 'done');
        else if (cmd.op === 'set_metric') Ops.setMetric(R(cmd.id), cmd.date, cmd.value);
      });
    } finally { Store.originOverride = null; }
    return {created: created.filter(Boolean), undo: Store.undoStack.length - before};
  },
  /** Описание команды человеческим языком (cmds — весь пакет, для ссылок $0) */
  describe(c, cmds){
    const nm = x => x?.startsWith?.('$') ? `«${esc(cmds[+x.slice(1)]?.title)}» (новый)` : `«${esc(D.node(x)?.title ?? '?')}»`;
    if (c.op === 'create_node') return `Создать ${TYPES[c.type].short.toLowerCase()} <b>«${esc(c.title)}»</b>${c.parent ? ' как часть ' + nm(c.parent) : ''}`;
    if (c.op === 'link') return `Связать ${nm(c.source)} —<b>${EDGE_TYPES[c.type].label}${c.type==='influences' ? ' ' + (c.weight > 0 ? '+' : '') + c.weight : ''}</b>→ ${nm(c.target)}`;
    if (c.op === 'update_node') return `Изменить ${nm(c.id)}: ${Object.entries(c.patch).map(([k,v]) => `${({status:'статус', importance:'важность'})[k] || k} → <b>${esc(k==='status' ? STATUSES[v] : v)}</b>`).join(', ')}`;
    if (c.op === 'archive_node') return `Перенести в архив ${nm(c.id)}`;
    return esc(JSON.stringify(c));
  },
  apply(id){
    const c = this.cards[id]; if (!c || c.state !== 'new') return;
    const r = this.run(c.cmds); const created = r.created;
    c.state = 'done'; c.undo = r.undo;
    $(`#${id} [data-cbtns]`).innerHTML = `<span class="pill good">Применено</span><button class="btn sm" data-act="cmdCancel" data-id="${id}">Отменить</button>${created.length ? `<button class="btn sm" data-act="sel" data-id="${created[0]}">Открыть</button>` : ''}`;
    if (created.length) App.select(created[0]);
  },
  cancel(id){
    const c = this.cards[id]; if (!c) return;
    if (c.state === 'done') { for (let i = 0; i < c.undo; i++) Store.undo(); c.state = 'undone'; $(`#${id} [data-cbtns]`).innerHTML = '<span class="pill">Отменено</span>'; return; }
    c.state = 'cancel'; $(`#${id} [data-cbtns]`).innerHTML = '<span class="pill">Отклонено</span>';
  },

  /* ---------- разбор фраз ---------- */
  interpret(text){
    const t = text.trim(); const low = t.toLowerCase().replace(/ё/g, 'е'); const T = todayISO(); let m;

    if (/^(помощь|help|\?|что ты умеешь|команды)/.test(low)) return `Я понимаю, например:
• «Добавь цель Пробежать полумарафон в сфере Здоровье»
• «Свяжи навык Выносливость с целью Пробежать 10 км» · «… ослабляет …»
• «Покажи слабые места» · «Прогноз по цели 10 км»
• «Проанализируй вес узла Работа и предложи перераспределение»
• «Разложи цель Английский до B2»
• «Отметь пробежку» · «Сон 7,5» · «Что на сегодня?» · «Итоги недели»
• «Поставь на паузу …» · «Убери …»`;

    // --- создание узла
    if ((m = t.match(/^(добавь|создай|заведи|запиши|новая|новый|новое)\s+(цель|подцель|действие|задачу|шаг|привычку|навык|качество|метрику|показатель|барьер|ограничение|ресурс|сферу)\s*[:\-—]?\s+(.+)$/i))) {
      const tw = m[2].toLowerCase(); const type = ({цель:'goal', подцель:'goal', действие:'action', задачу:'action', шаг:'action', привычку:'habit', навык:'skill', качество:'skill', метрику:'metric', показатель:'metric', барьер:'barrier', ограничение:'barrier', ресурс:'resource', сферу:'sphere'})[tw];
      let rest = m[3]; let parent = null; let pinfo = '';
      const pm = rest.match(/\s+(?:в\s+сфер[еуы]|в\s+цел[ьи]|к\s+цели|для\s+цели|в\s+рамках|как\s+часть)\s+(.+)$/i);
      if (pm) { rest = rest.slice(0, pm.index); const r = this.ref(pm[1]); const p = r.list.find(n => ['goal','sphere'].includes(n.type)); if (p) parent = p.id; else pinfo = `<br><span class="small muted">Родитель «${esc(pm[1])}» не найден — узел будет вне иерархии.</span>`; }
      const sched = rest.match(/\s+(\d)\s*раз[а]?\s+в\s+неделю/i); if (sched) rest = rest.replace(sched[0], '');
      const title = cap(stripQ(rest));
      const cmds = [{op:'create_node', type, title, ...(parent ? {parent} : {}), ...(sched && type === 'habit' ? {schedule:{mode:'perWeek', n:+sched[1], days:[1,2,3,4,5,6,7]}} : {}), ...(tw === 'качество' ? {subtype:'качество'} : {})}];
      const sim = D.findByTitle(title).filter(x => x.score < 100).slice(0, 3).map(x => x.n);
      const dup = D.findByTitle(title).find(x => x.score >= 100);
      if (dup) return `Узел «${esc(dup.n.title)}» уже есть (${TYPES[dup.n.type].short.toLowerCase()}). <a href="#" data-act="sel" data-id="${dup.n.id}">Открыть</a>`;
      if (sim.length && type !== 'sphere') sim.forEach(s => { if (s.type === 'goal' && type !== 'goal' && !parent) cmds.push({op:'link', source:'$0', target: s.id, type: ['action','habit'].includes(type) ? 'part' : 'influences', weight: 0.6}); else if (type === 'goal' && ['skill','habit','action'].includes(s.type)) cmds.push({op:'link', source: s.id, target:'$0', type:'influences', weight: 0.6}); else if (type === 'skill' && s.type === 'goal') cmds.push({op:'link', source:'$0', target: s.id, type:'influences', weight: 0.6}); });
      const extraNote = cmds.length > 1 ? `<br><span class="small muted">Нашёл похожие узлы и предлагаю сразу связать — лишнее можно убрать после применения.</span>` : '';
      return this.card(`Понял: новый узел типа «${TYPES[type].label}».${pinfo}${extraNote}`, cmds);
    }

    // --- связь
    if ((m = t.match(/^(свяжи|соедини|привяжи|подключи)\s+(.+?)\s+(?:с|со|к|ко|и)\s+(.+)$/i))) {
      let bText = m[3]; let weight = 0.6; let etype = null;
      if (/(ослабля|меша|негатив|вредит|тормоз)/i.test(t)) weight = -0.6;
      if (/(сильно|очень)/i.test(t)) weight = Math.sign(weight) * 0.9;
      if (/как част/i.test(t)) etype = 'part';
      bText = bText.replace(/\s+(как часть|ослабляет|мешает|сильно|негативно|с весом.*)$/i, '');
      const ra = this.ref(m[2]), rb = this.ref(bText);
      const rebuildA = title => `${m[1]} «${title}» с ${bText}`, rebuildB = title => `${m[1]} ${m[2]} с «${title}»`;
      if (ra.ambiguous) return this.choose(ra, rebuildA);
      if (rb.ambiguous) return this.choose(rb, rebuildB);
      const cmds = []; let note = '';
      let A = ra.top?.n.id, B = rb.top?.n.id;
      if (!A) { const ty = ra.type || 'skill'; cmds.push({op:'create_node', type: ty, title: cap(ra.q)}); A = '$0'; note += `${TYPES[ty].label} «${esc(cap(ra.q))}» не найден — предлагаю создать. `; }
      if (!B) { const ty = rb.type || 'goal'; cmds.push({op:'create_node', type: ty, title: cap(rb.q)}); B = '$' + (cmds.length - 1); note += `${TYPES[ty].label} «${esc(cap(rb.q))}» не найден — предлагаю создать. `; }
      if (ra.typeMiss) note += `Вместо типа «${TYPES[ra.type].short}» нашёл ${TYPES[ra.top.n.type].short.toLowerCase()} «${esc(ra.top.n.title)}». `;
      if (rb.typeMiss) note += `Вместо типа «${TYPES[rb.type].short}» нашёл ${TYPES[rb.top.n.type].short.toLowerCase()} «${esc(rb.top.n.title)}». `;
      const ta = A.startsWith('$') ? cmds[+A.slice(1)].type : D.node(A).type, tb = B.startsWith('$') ? cmds[+B.slice(1)].type : D.node(B).type;
      if (!etype) etype = ta === 'metric' ? 'measures' : tb === 'resource' ? 'uses' : 'influences';
      if (etype === 'part' && !['goal','sphere'].includes(tb)) etype = 'influences';
      if (!A.startsWith('$') && !B.startsWith('$')) { const err = validateEdge(A, B, etype); if (err) return `Не получится: ${esc(err)}.`; }
      cmds.push({op:'link', source: A, target: B, type: etype, weight: etype === 'influences' ? weight : 1});
      return this.card(note ? note : 'Предлагаю связь:', cmds, etype === 'influences' ? 'вес можно поменять потом в свойствах связи' : '');
    }

    // --- разложить цель
    if ((m = t.match(/^(разложи|декомпозируй|разбей|распиши)\s+(?:цель\s+)?(.+?)(?:\s+на\s+(шаги|подцели|действия))?$/i))) {
      const r = this.ref(m[2]); const g = r.list.find(n => n.type === 'goal');
      if (!g) return `Не нашёл цель «${esc(r.q)}». Уточните название или создайте её: «Добавь цель …».`;
      const k = norm(g.title + ' ' + (g.desc || '') + ' ' + (g.criterion || '')); const T2 = todayISO();
      const tpl = /(бег|км|марафон|пробеж)/.test(k) ? [['habit','Длинная пробежка по выходным',{schedule:{mode:'days',days:[6]}}],['action','Составить план тренировок на 8 недель'],['habit','Силовая тренировка 2 раза в неделю',{schedule:{mode:'perWeek',n:2,days:[1,2,3,4,5,6,7]}}],['action','Пробный забег на целевую дистанцию']]
        : /(книг|чита)/.test(k) ? [['action','Составить список книг на квартал'],['habit','Чтение перед сном 20 минут'],['action','Заменить ленту соцсетей на электронную книгу']]
        : /(англ|язык|b2|ielts|toefl)/.test(k) ? [['action','Пройти входной тест уровня'],['habit','Карточки слов 10 минут'],['habit','Разговорная практика 2 раза в неделю',{schedule:{mode:'perWeek',n:2,days:[1,2,3,4,5,6,7]}}],['action','Записаться на пробный экзамен']]
        : /(учет|внедр|систем|процесс|несоотв|электрон)/.test(k) ? [['action','Описать текущий процесс «как есть»'],['action','Собрать требования от участников'],['goal','Пилот на одном участке'],['action','Обучить сотрудников пилотного участка'],['action','Оценить результаты пилота и решить о тиражировании']]
        : /(аттестац|экзамен|сертиф|квалиф)/.test(k) ? [['action','Изучить требования и программу аттестации'],['habit','Подготовка 30 минут в будни',{schedule:{mode:'days',days:[1,2,3,4,5]}}],['action','Пройти пробный тест'],['action','Подать заявку на аттестацию']]
        : /(отпуск|поездк|путешеств)/.test(k) ? [['action','Согласовать даты с работой'],['action','Выбрать 3 варианта и обсудить с семьёй'],['action','Забронировать жильё и билеты']]
        : /(сон|спать)/.test(k) ? [['habit','Экран выключен за час до сна'],['action','Настроить напоминание «пора спать»'],['habit','Кофе не позже 15:00']]
        : [['action','Сформулировать критерий готовности и метрику'],['action','Сделать первый шаг на этой неделе'],['habit','Регулярное действие, приближающее к цели'],['action','Найти наставника или пример']];
      const existing = new Set(D.children(g.id).map(n => norm(n.title)));
      const cmds = tpl.filter(([, title]) => !existing.has(norm(title))).map(([type, title, extra]) => ({op:'create_node', type, title, parent: g.id, ...(extra || {})}));
      if (!cmds.length) return 'Все типовые шаги для этой цели уже есть.';
      return this.card(`Черновик декомпозиции цели «${esc(g.title)}». Отметьте, что подходит: после применения лишнее легко убрать (Ctrl+Z или в архив).`, cmds, 'шаблон по ключевым словам');
    }

    // --- слабые места
    if (/(слаб|проблем|дисбаланс|узк[оие]|что не так|диагност|перегру|риск)/.test(low)) {
      const ds = Analytics.diagnostics(); if (!ds.length) return 'Слабых мест не нашёл: у целей есть действия, сферы сбалансированы, ресурсы не перегружены.';
      const ids = [...new Set(ds.flatMap(d => d.ids))];
      return `Нашёл ${ds.length} ${ds.length < 5 ? 'проблемы' : 'проблем'}. Главные:\n${ds.slice(0, 6).map((d, i) => `${i+1}. <b>${esc(d.title)}</b> — <span class="small">${esc(d.text)}</span>`).join('\n')}
<div class="row wrap" style="margin-top:6px"><button class="btn sm" data-act="diagShow" data-ids="${ids.join(',')}">Показать все на графе</button><button class="btn sm" data-act="view" data-v="analytics">Открыть аналитику</button></div>`;
    }

    // --- анализ веса / перераспределение
    if (/(вес|влияни|перераспредел|значимост)/.test(low)) {
      const mm = t.match(/(?:узла|узел|сферы|сферу|цели|цель|навыка|навык)\s+(.+?)(?:\s+и\s+(?:предложи|дай|покажи).*)?$/i) || t.match(/(?:вес|влияние)\s+(.+?)(?:\s+и\s+.*)?$/i);
      if (!mm) return 'Уточните узел: например, «Проанализируй вес узла Работа».';
      const r = this.ref(mm[1]); if (!r.top) return `Не нашёл узел «${esc(r.q)}».`;
      if (r.ambiguous) return this.choose(r, title => `Проанализируй вес узла «${title}» и предложи перераспределение`);
      const n = r.top.n; let html = `<b>${esc(n.title)}</b> (${TYPES[n.type].short.toLowerCase()}). ${esc(Analytics.explainInfluence(n.id))}`;
      const cmds = [];
      if (n.type === 'sphere') {
        const b = Analytics.sphereBalance(28).find(x => x.sphere.id === n.id);
        const goals = D.children(n.id).filter(g => g.type === 'goal' && g.status === 'active').map(g => ({g, inf: Analytics.inf(g.id), f: Analytics.forecast(g.id)})).sort((a, b2) => a.inf - b2.inf);
        html += `\n\nВнимание к сфере за 28 дней: <b>${pct(b.actual)}</b> отметок при желаемых <b>${pct(b.desired)}</b>. Активных целей: ${goals.length}.`;
        const rs = D.nodes('resource').map(rr => ({rr, used: D.inc(rr.id,'uses').filter(e => !['done','dropped','paused'].includes(D.node(e.source).status)).reduce((a,e)=>a+e.weight,0)})).filter(x => x.rr.capacity && x.used > x.rr.capacity);
        if (rs.length) html += `\nПерегружены ресурсы: ${rs.map(x => `«${esc(x.rr.title)}» ${fmtNum(x.used)} из ${fmtNum(x.rr.capacity)} ${esc(x.rr.unit||'')}`).join(', ')}.`;
        if (goals.length > 1) {
          const weakest = goals.find(x => x.g.status === 'active' && (x.g.importance || 3) <= 4) || goals[0];
          const notStarted = goals.filter(x => (Analytics.progress(x.g.id)?.value || 0) < 0.05 && x !== weakest);
          html += `\n\nПредложение: сфокусировать сферу на ${goals.length > 2 ? '2–3 целях' : 'главной цели'}. Цель с наименьшим влиянием — «${esc(weakest.g.title)}» (${Math.round(weakest.inf)}/100): поставить на паузу, это освободит ресурсы для остальных.`;
          cmds.push({op:'update_node', id: weakest.g.id, patch:{status:'paused'}});
          if (notStarted[0] && (notStarted[0].g.importance || 3) > 3) cmds.push({op:'update_node', id: notStarted[0].g.id, patch:{importance: (notStarted[0].g.importance || 3) - 1}});
        }
        if (b.actual > b.desired + 0.1) html += `\nСфера забирает больше внимания, чем планировалось: либо увеличьте её желаемую долю в свойствах, либо снизьте нагрузку.`;
        else if (b.actual + 0.1 < b.desired) html += `\nСфера недополучает внимания — добавьте в неё регулярную привычку.`;
      } else {
        const ins = D.inc(n.id, 'influences'), outs = D.out(n.id, 'influences');
        const weak = [...outs].filter(e => e.weight > 0 && e.weight < 0.4 && D.node(e.target).type === 'goal');
        html += `\n\nВходящих влияний: ${ins.length} (${ins.filter(e=>e.weight<0).length} ослабляющих), исходящих: ${outs.length}.`;
        ins.filter(e => e.weight < 0).forEach(e => { const b = D.node(e.source); if (b.type === 'barrier' && !b.countermeasure) { html += `\nБарьер «${esc(b.title)}» без контрмеры — предлагаю задать её.`; cmds.push({op:'update_node', id: b.id, patch:{countermeasure:'Определить запасное время и напоминание'}}); } });
        if (weak.length) html += `\nСвязи с низким весом (${weak.map(e => '«' + esc(D.node(e.target).title) + '» ' + e.weight).join(', ')}) мало влияют на расчёт — проверьте, действительно ли связь слабая.`;
        if (!cmds.length) html += `\nПерераспределять ничего не нужно: узел сбалансирован.`;
      }
      return cmds.length ? this.card(html.replace(/\n/g, '<br>'), cmds) : html;
    }

    // --- прогноз
    if (/(прогноз|успею|успеваю|когда достигну)/.test(low)) {
      const q = t.replace(/^.*?(прогноз|успею|успеваю|когда достигну)\s*(по|для)?\s*(целям|цели|цель)?\s*/i, '').replace(/[?.!]$/, '');
      const goals = q ? this.ref(q).list.filter(n => n.type === 'goal') : D.nodes('goal').filter(g => g.status === 'active');
      if (!goals.length) return `Не нашёл цель «${esc(q)}».`;
      return goals.slice(0, 8).map(g => { const f = Analytics.forecast(g.id); return `${fcPill(f)} <a href="#" data-act="sel" data-id="${g.id}">${esc(g.title)}</a> — <span class="small">${esc(f?.text || '')}</span>`; }).join('\n') + `\n<span class="faint small">Прогноз — по темпу за 6 недель (регрессия Тейла–Сена). Для целей без метрики прогноз недоступен.</span>`;
    }

    // --- пауза / статус
    if ((m = t.match(/^(поставь на паузу|приостанови|заморозь|возобнови|активируй|заверши|отметь достигнут\S*|откажись от)\s+(.+)$/i))) {
      const r = this.ref(m[2]); if (!r.top) return `Не нашёл «${esc(r.q)}».`; if (r.ambiguous) return this.choose(r, ti => `${m[1]} «${ti}»`);
      const st = /пауз|приостан|замор/i.test(m[1]) ? 'paused' : /возобнов|актив/i.test(m[1]) ? 'active' : /откаж/i.test(m[1]) ? 'dropped' : 'done';
      return this.card('Изменение статуса:', [{op:'update_node', id: r.top.n.id, patch:{status: st}}]);
    }

    // --- архив
    if ((m = t.match(/^(удали|убери|архивируй|выкинь)\s+(.+)$/i))) {
      const r = this.ref(m[2]); if (!r.top) return `Не нашёл «${esc(r.q)}».`; if (r.ambiguous) return this.choose(r, ti => `${m[1]} «${ti}»`);
      const k = D.out(r.top.n.id).length + D.inc(r.top.n.id).length;
      return this.card(`Узел уходит в архив (не удаляется). Связей у него: ${k}.`, [{op:'archive_node', id: r.top.n.id}]);
    }

    // --- значение метрики: «сон 7,5», «шаги 12000», «запиши настроение 8»
    if ((m = low.match(/^(?:запиши|внеси|отметь)?\s*([а-яa-z ]+?)\s*[:=]?\s*(-?\d+(?:[.,]\d+)?)\s*([а-я.]*)\s*(вчера)?$/i))) {
      const r = this.ref(m[1]); const mt = r.list.find(n => n.type === 'metric');
      if (mt) { const v = Number(m[2].replace(',', '.')); const date = m[4] ? addDays(T, -1) : T; return this.card(`Метрика «${esc(mt.title)}»:`, [{op:'set_metric', id: mt.id, date, value: v}]); }
    }

    // --- отметка выполнения
    if ((m = t.match(/^(отметь|выполнил[аи]?|сделал[аи]?|сделано|готово)\s*:?\s*(.+?)(\s+вчера)?$/i))) {
      const r = this.ref(m[2].replace(/\s*(как\s+)?(выполнен\S*|сделан\S*)$/i, '')); const n = r.list.find(x => ['habit','action'].includes(x.type));
      if (!n) return `Не нашёл привычку или действие «${esc(r.q)}».`;
      const date = m[3] ? addDays(T, -1) : T; return this.card('Отметка выполнения:', [{op:'check', id: n.id, date}]);
    }

    // --- план на сегодня
    if (/(что на сегодня|план на сегодня|что сегодня|что делать сегодня|^сегодня)/.test(low)) {
      const hs = D.nodes('habit').filter(h => D.isScheduled(h, T)); const as = D.nodes('action').filter(a => a.status === 'active' && a.due && a.due <= T);
      const items = [...hs, ...as]; if (!items.length) return 'На сегодня ничего не запланировано.';
      return `На сегодня ${items.length}:\n` + items.map(n => { const c = D.check(T, n.id); return `${c?.result === 'done' ? '✅' : '◻️'} <a href="#" data-act="sel" data-id="${n.id}">${esc(n.title)}</a>${n.due && n.due < T ? ' <span class="pill bad">просрочено</span>' : ''}`; }).join('\n') + `\n<a href="#" data-act="view" data-v="today">Открыть «Сегодня»</a>`;
    }

    // --- итоги
    if (/(итог|как дела|сводк|статистик|неделя)/.test(low)) {
      const hs = D.nodes('habit').map(h => Analytics.adherence(h.id, 7)).filter(Boolean); const avg = hs.length ? hs.reduce((a,x)=>a+x.rate,0)/hs.length : 0;
      const goals = D.nodes('goal').filter(g => g.status === 'active'); const risky = goals.filter(g => ['bad','warn'].includes(Analytics.forecast(g.id)?.status));
      const best = D.nodes('habit').map(h => ({h, a: Analytics.adherence(h.id, 7)})).filter(x => x.a).sort((a,b) => b.a.rate - a.a.rate);
      return `За 7 дней средняя регулярность привычек — <b>${pct(avg)}</b>. Лучше всего: «${esc(best[0]?.h.title || '—')}» (${pct(best[0]?.a.rate)}), хуже всего: «${esc(best[best.length-1]?.h.title || '—')}» (${pct(best[best.length-1]?.a.rate)}).\nАктивных целей: ${goals.length}, под угрозой срыва срока: ${risky.length}${risky.length ? ' (' + risky.map(g => '«' + esc(g.title) + '»').join(', ') + ')' : ''}.\nНаходок диагностики: ${Analytics.diagnostics().length}. <a href="#" data-act="review">Провести обзор недели</a>`;
    }

    // --- поиск / объяснение узла
    const r = this.ref(t.replace(/^(покажи|найди|открой|что такое|расскажи про)\s+/i, ''));
    if (r.top && r.top.score >= 40) { const n = r.top.n; const pr = Analytics.progress(n.id);
      return `Нашёл ${TYPES[n.type].short.toLowerCase()} <a href="#" data-act="sel" data-id="${n.id}">${esc(n.title)}</a>${pr ? `, прогресс ${pct(pr.value)}` : ''}, влияние ${Math.round(Analytics.inf(n.id))}/100. <button class="btn sm" data-act="focusOn" data-id="${n.id}">Показать на графе</button>`; }
    return `Не понял запрос. Попробуйте: «Покажи слабые места», «Добавь цель …», «Свяжи … с …», «Прогноз по целям» или напишите «помощь».`;
  },
};
