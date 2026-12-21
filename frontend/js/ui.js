'use strict';
/* ================= Ядро интерфейса ================= */
function toast(msg, kind, undo){
  const el = document.createElement('div'); el.className = 'toast';
  el.innerHTML = `<span>${esc(msg)}</span>${undo ? '<button>Отменить</button>' : ''}`;
  if (kind === 'bad') el.style.background = '#ad571d';
  if (undo) el.querySelector('button').onclick = () => { Store.undo(); el.remove(); };
  $('#toasts').appendChild(el); setTimeout(() => el.remove(), undo ? 5000 : 2600);
}
function download(data, name, type='application/octet-stream'){
  const blob = data instanceof Blob ? data : new Blob([data], {type});
  const a = document.createElement('a'); a.href = URL.createObjectURL(blob); a.download = name; document.body.appendChild(a); a.click(); setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 500);
}

const PRIMARY_VIEWS = ['overview','reflection','development','knowledge','graph'];
const VIEW_ORDER = [...PRIMARY_VIEWS,'today','tree','metrics','journal','analytics','settings'];
const NAV = {reflection:['✎','Мои мысли'],development:['✦','Развитие'],overview:['⌂','Обзор'],knowledge:['◇','Знания'],today:['☀','Сегодня'], graph:['⬡','Граф'], tree:['◆','Цели и навыки'], journal:['✎','Журнал'], metrics:['∿','Метрики'], analytics:['▦','Аналитика'], settings:['⚙','Настройки']};

for(const m of Modules.list()){NAV[m.id]=['',m.label];VIEW_ORDER.push(m.id);}

const App = {
  view: 'overview', sel: null, day: todayISO(), panelTab: 'props', started:false,
  async init(){
    const unlocked = await AuthGate.bootstrap();
    if (!unlocked) return;
    await this.start();
  },
  async start(){
    if (this.started) return;
    try { await Store.load(); }
    catch(e){ document.body.innerHTML = `<div class="empty" style="padding:60px">Не удалось загрузить данные с сервера: ${esc(e.message)}.<br>Проверьте, что окно сервера LifeGraph открыто, и обновите страницу (F5).</div>`; return; }
    this.applyTheme();
    $('#navItems').innerHTML = PRIMARY_VIEWS.map((v, i) => {const label=I18n.t('nav.'+v,NAV[v][1]);return `<button class="nav-item" data-act="view" data-v="${v}" title="${esc(label)}"><span class="ic" aria-hidden="true">${LGRIcons.glyph(v)}</span><span class="lbl">${esc(label)}</span><span class="kbd">${i+1}</span></button>`;}).join('');
    Modules.init();
    Graph.init();
    Store.on(kind => this.onChange(kind));
    Graph.needsLayout = true; Graph.sync();
    Chat.init();
    GlobalSearch.init();
    const v = location.hash.slice(1); this.setView(VIEW_ORDER.includes(v) && (!Modules.items.has(v)||Modules.enabled(v)) ? v : 'overview');
    if(this.view==='overview') Chat.setSize('collapsed');
    this.renderPanel(); this.renderFoot();
    this.renderRuntimeMode();
    if (Store.server && !D.s.nodes.length && !(D.s.inbox||[]).length && !Object.keys(D.s.journal||{}).length && !(D.s.discoveries||[]).length) UI.welcome();
    this.started = true;
  },
  applyTheme(){
    const root=document.documentElement,s=D.s.settings;
    const size=uiFontSize(s.uiFontSize);
    I18n.apply(document);
    root.dataset.theme=s.theme||'light';
    root.dataset.uiFontSize=String(size);
    root.style.setProperty('--font',uiFontFamily(s));
    root.style.setProperty('--ui-font-size',size+'px');
    root.style.setProperty('--ui-font-scale',String(size/14));
  },
  onChange(kind){
    if (kind === 'reset') { this.applyTheme(); $('#navItems').innerHTML = PRIMARY_VIEWS.map((v,i)=>{const label=I18n.t('nav.'+v,NAV[v][1]);return `<button class="nav-item" data-act="view" data-v="${v}" title="${esc(label)}"><span class="ic" aria-hidden="true">${LGRIcons.glyph(v)}</span><span class="lbl">${esc(label)}</span><span class="kbd">${i+1}</span></button>`;}).join(''); Graph.restyle(); if (this.sel && !(this.sel.kind === 'node' ? D.node(this.sel.id) : D.s.edges.find(e => e.id === this.sel.id))) this.sel = null; if (typeof Chat !== 'undefined') Chat.renderPrompts(); }
    Modules.renderNav();
    if(Modules.items.has(this.view)&&!Modules.enabled(this.view))this.setView('overview');
    Graph.sync();
    if (this.view !== 'graph' && (kind !== 'journal' || this.view === 'overview')) this.renderView();
    if (this.view === 'graph') $('#toolbar').innerHTML = Views.graph.toolbar();
    this.renderPanel(); this.renderFoot();
  },
  setView(v){
    if (!VIEW_ORDER.includes(v) || !Views[v] || (Modules.items.has(v)&&!Modules.enabled(v))) return;
    if(v==='today' && this.view==='overview') this.day=todayISO();
    this.view = v; $('#app').classList.toggle('overview-active',v==='overview'); history.replaceState(null, '', '#' + v); this.renderChatContext();
    $$('.nav-item').forEach(b => b.classList.toggle('active', b.dataset.v === v));
    const isG = v === 'graph'; $('#graphWrap').style.display = isG ? 'block' : 'none'; $('#view').style.display = isG ? 'none' : 'block';
    if (isG) { Graph.resize(); if (Graph.needsLayout) { Graph.needsLayout = false; this._fitted = true; setTimeout(() => Graph.layout({randomize: true}), 30); } else { this._fitted = true; setTimeout(() => Graph.fit(), 50); } Graph.selectNode(this.sel?.kind === 'node' ? this.sel.id : null); }
    this.renderView();
    Modules.items.get(v)?.enter?.();
  },
  renderView(){
    const V = Views[this.view];
    $('#viewTitle').innerHTML = LGRIcons.glyph(this.view)+'<span>'+esc(I18n.t('view.'+this.view,V.title))+'</span>'; $('#toolbar').innerHTML = V.toolbar ? V.toolbar() : '';
    if (this.view === 'graph') { Views.graph.after?.(); this.bindGraphSearch(); return; }
    const sc = $('#view').scrollTop;
    const active=document.activeElement, restoreId=this.view==='overview'&&active?.id==='journalBox'?active.id:null;
    const selection=restoreId?[active.selectionStart,active.selectionEnd]:null;
    const detailScroll=this.view==='overview'?$('#view .ov-day-detail')?.scrollTop:0;
    $('#view').innerHTML = V.render(); $('#view').scrollTop = sc; V.after?.();
    if(detailScroll&&this.view==='overview'&&$('#view .ov-day-detail'))$('#view .ov-day-detail').scrollTop=detailScroll;
    if(restoreId){const input=$('#'+restoreId);input?.focus({preventScroll:true});if(input&&selection) input.setSelectionRange(...selection);}
  },
  bindGraphSearch(){
    const s = $('#graphSearch'); if (!s) return; let list = [];
    s.addEventListener('input', () => { list = D.findByTitle(s.value).map(x => x.n.id); Graph.highlight(s.value ? list : null); });
    s.addEventListener('keydown', e => { if (e.key === 'Enter' && list[0]) { this.select(list[0]); Graph.center(list[0]); } if (e.key === 'Escape') { s.value = ''; Graph.highlight(null); } });
  },
  select(id){
    const picked = id ? D.node(id) : null;
    if (picked?.type === 'sphere' && Graph.scopeMode === 'sphere' && Graph.activeSphere !== id) { Graph.setScope('sphere', id); if (this.view === 'graph') this.renderView(); }
    this.sel = id ? {kind:'node', id} : null; this.panelTab = this.panelTab === 'edge' ? 'props' : this.panelTab; this.renderChatContext();
    Graph.selectNode(id); this.renderPanel();
    if (this.view === 'tree') $$('#tree .tnode').forEach(el => el.classList.toggle('sel', el.dataset.id === id));
  },
  selectEdge(id){ this.sel = {kind:'edge', id}; this.panelTab = 'props'; this.renderChatContext(); Graph.selectEdge(id); this.renderPanel(); },
  renderPanel(){
    const panel = $('#panel'), s = this.sel;
    let heading = '';
    if (s?.kind === 'node') {
      const n = D.node(s.id);
      if (n) heading = 'Свойства узла: ' + esc(n.title);
    } else if (s?.kind === 'edge') {
      const e = D.s.edges.find(x => x.id === s.id);
      if (e) {
        const a = D.node(e.source), b = D.node(e.target);
        heading = 'Свойства связи: ' + esc(a?.title || e.source) + ' — ' + esc(b?.title || e.target);
      }
    }
    panel.innerHTML = (heading ? '<div class="panel-heading"><h2>' + heading + '</h2><button class="btn sm ghost panel-close" data-act="panelClose" aria-label="Закрыть свойства">×</button></div>' : '') + Panel.render();
    $('#app').classList.toggle('panel-open', !!s);
    Panel.after();
  },
  renderChatContext(){ const el = $('#chatContext'); if (!el) return; const n = this.sel?.kind === 'node' ? D.node(this.sel.id) : null; el.textContent = (NAV[this.view]?.[1] || 'LifeGraph') + (n ? ' · ' + n.title : ''); },
  renderRuntimeMode(){
    const el = $('#runtimeMode');
    if (!el) return;
    el.className = 'runtime-mode is-loading';
    el.textContent = 'Определяю режим…';
    fetch('api/runtime', {cache:'no-store'}).then(r => {
      if (!r.ok) throw new Error('HTTP ' + r.status);
      return r.json();
    }).then(info => {
      const syncing = info.cloudSyncEnabled === true;
      el.className = 'runtime-mode ' + (syncing ? 'is-sync' : 'is-local');
      el.textContent = syncing ? 'Обмен с общей папкой' : 'Локальный режим';
      el.title = syncing
        ? 'Обмен с общей папкой выполняется при запуске и штатной остановке LifeGraph.'
        : 'Облачный обмен отключён. Изменения сохраняются только в локальной базе и журнале.';
    }).catch(() => {
      el.className = 'runtime-mode is-unknown';
      el.textContent = 'Режим не определён';
      el.title = 'Не удалось получить режим текущего запуска от сервера.';
    });
  },
  renderFoot(){
    $('#saveState').innerHTML = Store.memoryOnly ? '<i class="dot warn"></i><span>Тестовые данные (не сохраняются)</span>'
      : Store.server ? ({ok:'<i class="dot"></i><span>Сохранено на сервере</span>', pending:'<i class="dot"></i><span>Изменения…</span>', saving:'<i class="dot"></i><span>Сохраняю…</span>',
          offline:`<i class="dot warn"></i><span title="${esc(Server.error)}">Нет связи с сервером — повторю через 5 с</span>`})[Server.status]
      : Store.persistOk ? '<i class="dot"></i><span>Сохранено в браузере</span>' : '<i class="dot warn"></i><span>Только в памяти — сделайте экспорт</span>';

    $('#undoBtn').disabled = !Store.undoStack.length; $('#redoBtn').disabled = !Store.redoStack.length;
    $('#undoBtn').title = Store.undoStack.length ? 'Отменить: ' + Store.undoStack[Store.undoStack.length-1].label + ' (Ctrl+Z)' : 'Нечего отменять';
  },
};

/* ================= Правая панель: свойства ================= */
const Panel = {
  render(){
    const s = App.sel;
    if (s?.kind === 'edge') return this.edge(D.s.edges.find(e => e.id === s.id));
    if (s?.kind === 'node' && D.node(s.id)) return this.node(D.node(s.id));
    return this.overview();
  },
  overview(){
    const counts = Object.keys(TYPES).map(t => [t, D.nodes(t).length]).filter(x => x[1]);
    const diags = Analytics.diagnostics();
    return `<h2>LifeGraph</h2><div class="muted small" style="margin-bottom:12px">Выберите узел на графе или в списке, чтобы увидеть и изменить его свойства.</div>
      <div class="card" style="padding:10px 12px"><dl class="kv">${counts.map(([t, c]) => `<dt>${TYPES[t].icon} ${TYPES[t].label}</dt><dd>${c}</dd>`).join('')}<dt>Связей</dt><dd>${D.edges().length}</dd></dl></div>
      <div class="section-title" data-lg-icon="barrier">Слабые места</div>
      ${diags.slice(0, 6).map(d => `<div class="lnk"><span class="sw" style="background:var(--${d.sev==='bad'?'bad':d.sev==='warn'?'warn':'accent'})"></span><span class="nm" data-act="diagShow" data-ids="${d.ids.join(',')}" title="${esc(d.text)}">${esc(d.title)}</span></div>`).join('') || '<div class="muted small">Не найдено</div>'}
      ${diags.length > 6 ? `<a href="#" data-act="view" data-v="analytics" class="small">Все ${diags.length} →</a>` : ''}
      <div class="section-title" data-lg-icon="quick">Быстрые действия</div>
      <div class="row wrap"><button class="btn sm" data-act="quick">Быстрый ввод · Ctrl+B (И)</button><button class="btn sm" data-act="new" data-type="goal">+ Цель</button><button class="btn sm" data-act="chatFocus">Спросить ИИ · /</button></div>
      <div class="explain" style="margin-top:14px">Легенда графа: форма — тип узла, цвет — сфера, размер — влияние, заливка — прогресс. Сплошная стрелка — «влияет +», оранжевый пунктир — «ослабляет», точки — «требует», синий пунктир — «измеряет».</div>`;
  },
  node(n){
    const t = App.panelTab; const out = D.out(n.id), inc = D.inc(n.id);
    const tabs = [['props','Свойства'],['links',`Связи ${out.length + inc.length}`],['calc','Расчёт'],['hist','История']];
    return `<div class="ptype">${icon(n)} ${TYPES[n.type].label} ${n.archived ? '<span class="pill bad">в архиве</span>' : ''} <span style="margin-left:auto">${n.type!=='sphere'?sphereChip(n.id):''}</span></div>
      <input class="inp" style="font-size:1.142857rem;font-weight:650;border-color:transparent;padding:4px 6px;margin-left:-6px" value="${esc(n.title)}" data-ch="title" data-id="${n.id}">
      <div class="ptabs">${tabs.map(([k,l]) => `<button class="${t===k?'on':''}" data-act="ptab" data-v="${k}">${l}</button>`).join('')}</div>
      ${t === 'links' ? this.links(n) : t === 'calc' ? this.calc(n) : t === 'hist' ? this.hist(n) : this.props(n)}`;
  },
  fld(label, html){
    const key = html.match(/data-k="([\w]+)"/)?.[1] || html.match(/data-ch="(etype|eweight|ecomment|tags)"/)?.[1];
    return `<label class="fld"><span${key ? ' data-help="' + esc(key) + '"' : ''}>${label}</span>${html}</label>`;
  },
  props(n){
    const F = (k, label, type='text', extra='') => this.fld(label, `<input class="inp" type="${type}" value="${esc(n[k] ?? '')}" data-ch="field" data-id="${n.id}" data-k="${k}" ${extra}>`);
    let h = '';
    if (!['sphere','element'].includes(n.type)) h += `<div class="row" style="margin-bottom:10px;gap:10px"><select class="inp" style="flex:1" data-ch="field" data-id="${n.id}" data-k="status">${Object.entries(STATUSES).map(([k,v]) => `<option value="${k}" ${n.status===k?'selected':''}>${v}</option>`).join('')}</select>
      <span class="stars" title="Важность">${[1,2,3,4,5].map(k => `<button class="${(n.importance||0)>=k?'on':''}" data-act="imp" data-id="${n.id}" data-v="${k}">★</button>`).join('')}</span></div>`;
    if (n.type === 'element') {
      h += this.fld('Природа (необязательно)', `<select class="inp" data-ch="field" data-id="${esc(n.id)}" data-k="nature"><option value="">Не уточнять</option>${Object.entries(ELEMENT_NATURES).map(([k,v]) => `<option value="${k}" ${n.nature===k?'selected':''}>${v}</option>`).join('')}</select>`);
      h += '<div class="muted small" style="margin-bottom:10px">Роль элемента определяется его связями. Не нужно назначать ему цель, срок или числовой вес.</div>';
    }
    if (n.type === 'goal') {
      const me = D.inc(n.id, 'measures')[0]; const pr = Analytics.progress(n.id);
      h += this.fld('Критерий готовности', `<textarea class="inp" rows="2" data-ch="field" data-id="${n.id}" data-k="criterion" placeholder="Как поймёте, что цель достигнута?">${esc(n.criterion||'')}</textarea>`);
      h += F('deadline', 'Срок достижения', 'date');
      h += this.fld('Причина изменения срока', `<textarea class="inp" id="goalDeadlineReason" rows="2" maxlength="4000" placeholder="Почему срок изменяется? Для переноса или снятия установленного срока причина обязательна."></textarea>`);
      h += '<div class="small muted" style="margin:0 0 8px">Это плановая дата достижения цели. Просрочка не меняет статус цели автоматически.</div>';
      h += `<div class="small muted" style="margin-bottom:4px">Целевая метрика: ${me ? nodeLink(me.source) : '<i>не задана</i> — <a href="#" data-act="ptab" data-v="links">добавить связь «измеряет»</a>'}</div>`;
      if (me) h += `<div class="row">${F('startValue','Старт','number','step="any"')}${F('targetValue','Цель','number','step="any"')}</div>`;
      if (pr) h += `<div class="row" style="margin-bottom:10px">${progBar(pr.value, D.color(n.id))}<b>${pct(pr.value)}</b></div>`;
    }
    if (n.type === 'action') { h += `<div class="row">${F('due','Срок','date')}${F('minutes','Оценка, мин','number')}</div>`; if (n.doneDate) h += `<div class="small muted" style="margin-bottom:8px">Выполнено ${fmtDateY(n.doneDate)}</div>`; }
    if (n.type === 'habit') {
      const sc = n.schedule || {mode:'days', days:[1,2,3,4,5,6,7]};
      h += `<div class="fld"><span class="small muted">Расписание</span><div class="seg" style="margin:4px 0 6px"><button class="${sc.mode!=='perWeek'?'on':''}" data-act="sched" data-id="${n.id}" data-m="days">по дням</button><button class="${sc.mode==='perWeek'?'on':''}" data-act="sched" data-id="${n.id}" data-m="perWeek">N раз в неделю</button></div>
        ${sc.mode === 'perWeek' ? `<input class="inp sm" type="number" min="1" max="7" value="${sc.n}" data-ch="schedN" data-id="${n.id}" style="width:70px"> раз в неделю` : `<div class="seg">${WD.map((w, i) => `<button class="${sc.days.includes(i+1)?'on':''}" data-act="schedDay" data-id="${n.id}" data-d="${i+1}">${w}</button>`).join('')}</div>`}</div>`;
      h += F('minutes', 'Длительность, мин', 'number');
      const a = Analytics.adherence(n.id); if (a) h += `<div class="small muted" style="margin-bottom:8px">Регулярность 28 дн.: <b>${pct(a.rate)}</b> · серия ${a.streak}</div>`;
    }
    if (n.type === 'skill') {
      h += this.fld('Подтип', `<select class="inp" data-ch="field" data-id="${n.id}" data-k="subtype"><option value="навык" ${n.subtype!=='качество'?'selected':''}>Навык</option><option value="качество" ${n.subtype==='качество'?'selected':''}>Личное качество</option></select>`);
      h += `<div class="row">${this.fld(`Уровень сейчас: <b>${n.level}</b>`, `<input type="range" min="1" max="5" value="${n.level}" data-ch="fieldNum" data-id="${n.id}" data-k="level" style="width:100%">`)}${this.fld(`Целевой: <b>${n.targetLevel}</b>`, `<input type="range" min="1" max="5" value="${n.targetLevel}" data-ch="fieldNum" data-id="${n.id}" data-k="targetLevel" style="width:100%">`)}</div>`;
    }
    if (n.type === 'metric') {
      h += `<div class="row">${F('unit','Единица')}${this.fld('Тип', `<select class="inp" data-ch="field" data-id="${n.id}" data-k="kind">${[['number','Число'],['scale','Шкала 1–10'],['bool','Да / нет']].map(([k,v]) => `<option value="${k}" ${n.kind===k?'selected':''}>${v}</option>`).join('')}</select>`)}</div>`;
      h += `<div class="row">${this.fld('Сводное значение', `<select class="inp" data-ch="field" data-id="${n.id}" data-k="agg">${[['avg','Среднее 7 дн.'],['last','Последнее'],['sum','Сумма за год']].map(([k,v]) => `<option value="${k}" ${n.agg===k?'selected':''}>${v}</option>`).join('')}</select>`)}${this.fld('Лучше, когда', `<select class="inp" data-ch="field" data-id="${n.id}" data-k="better"><option value="up" ${n.better!=='down'?'selected':''}>больше</option><option value="down" ${n.better==='down'?'selected':''}>меньше</option></select>`)}</div>`;
      h += `<div class="row">${F('target','Цель','number','step="any"')}<label class="chk" style="margin-top:14px"><input type="checkbox" data-ch="fieldBool" data-id="${n.id}" data-k="daily" ${n.daily!==false?'checked':''}> вводить ежедневно</label></div>`;
      const ser = Analytics.series(n.id).slice(-30); h += `<div style="margin:4px 0 10px">${Charts.spark(ser, D.color(n.id), 300, 46)}</div>`;
    }
    if (n.type === 'barrier') {
      h += this.fld(`Вероятность срабатывания: <b>${Math.round((n.probability ?? 0.5)*100)}%</b>`, `<input type="range" min="0" max="1" step="0.05" value="${n.probability ?? 0.5}" data-ch="fieldNum" data-id="${n.id}" data-k="probability" style="width:100%">`);
      h += this.fld('Контрмера', `<textarea class="inp" rows="2" data-ch="field" data-id="${n.id}" data-k="countermeasure" placeholder="Что сделаю, когда барьер сработает?">${esc(n.countermeasure||'')}</textarea>`);
    }
    if (n.type === 'resource') {
      const used = D.inc(n.id,'uses').reduce((a,e)=>a+(e.weight||0),0);
      h += `<div class="row">${F('kind','Вид')}${F('capacity','Доступно','number','step="any"')}${F('unit','Ед.')}</div><div class="small muted" style="margin-bottom:8px">Запланированный расход: <b>${fmtNum(used)}</b> ${esc(n.unit||'')}</div>`;
    }
    if (n.type === 'sphere') {
      h += this.fld('Цвет', `<div class="row">${SPHERE_COLORS.map(c => `<button class="btn sm" style="background:${c};width:24px;height:24px;padding:0;border:${displaySphereColor(n.color)===c?'3px solid var(--text)':'0'}" data-act="color" data-id="${n.id}" data-v="${c}"></button>`).join('')}</div>`);
      h += F('share', 'Желаемая доля внимания, %', 'number', 'min="0" max="100"');
      const pr = Analytics.progress(n.id); if (pr) h += `<div class="small muted" style="margin-bottom:8px">Средний прогресс целей: <b>${pct(pr.value)}</b></div>`;
    }
    h += this.fld('Теги через запятую', `<input class="inp" value="${esc((n.tags||[]).join(', '))}" data-ch="tags" data-id="${n.id}" placeholder="например: бег, ОТК">`);
    h += this.fld('Описание', `<textarea class="inp" rows="3" data-ch="field" data-id="${n.id}" data-k="desc">${esc(n.desc||'')}</textarea>`);
    if (!n.archived) h += `<button class="btn sm" style="margin-bottom:8px" data-act="semanticChange" data-id="${esc(n.id)}">Зафиксировать изменение</button>`
    h += `<div class="row wrap" style="margin-top:4px">
      <button class="btn sm" data-act="link" data-id="${n.id}">⟶ Связать</button>
      <button class="btn sm" data-act="focusOn" data-id="${n.id}">◎ Фокус на графе</button>
      ${['goal','sphere'].includes(n.type) ? `<button class="btn sm" data-act="addChild" data-id="${n.id}">+ Подцель / действие</button>` : ''}
      ${n.type==='goal' ? `<button class="btn sm" data-act="aiDecompose" data-id="${n.id}">✦ Разложить (ИИ)</button>` : ''}
      ${n.archived ? `<button class="btn sm" data-act="restore" data-id="${n.id}">Восстановить</button>` : `<button class="btn sm danger" data-act="archive" data-id="${n.id}">В архив</button>`}</div>
      <div class="faint small" style="margin-top:10px">Создан ${fmtTime(n.created)} · изменён ${fmtTime(n.updated)}</div>`;
    return h;
  },
  links(n){
    const row = (e, dir) => { const other = D.node(dir === 'out' ? e.target : e.source); const neg = e.type === 'influences' && e.weight < 0;
      return `<div class="lnk"><span class="small ${neg?'':'muted'}" style="width:92px;${neg?'color:var(--bad)':''}">${dir==='out'?'':'← '}${EDGE_TYPES[e.type].label}${dir==='out'?' →':''}</span>
        <span class="nm" data-act="sel" data-id="${other.id}" title="${esc(other.title)}">${TYPES[other.type].icon} ${esc(other.title)}</span>
        ${['influences','uses','part'].includes(e.type) ? `<input class="inp sm" type="number" step="${e.type==='uses'?'any':'0.1'}" ${e.type==='influences'?'min="-1" max="1"':''} value="${e.weight}" data-ch="eweight" data-id="${e.id}" title="Вес">` : ''}
        <button class="btn sm ghost" data-act="selEdge" data-id="${e.id}" title="Свойства связи">⋯</button><button class="btn sm ghost danger" data-act="delEdge" data-id="${e.id}" title="Удалить связь">×</button></div>`; };
    const out = D.out(n.id), inc = D.inc(n.id);
    return `<div class="small muted">Исходящие (${out.length})</div>${out.map(e => row(e, 'out')).join('') || '<div class="faint small">нет</div>'}
      <div class="small muted" style="margin-top:12px">Входящие (${inc.length})</div>${inc.map(e => row(e, 'in')).join('') || '<div class="faint small">нет</div>'}
      <div class="card" style="margin-top:14px;padding:10px 12px"><div class="small" style="font-weight:600;margin-bottom:6px">Новая связь от этого узла</div>
        <div class="row" style="margin-bottom:6px"><select class="inp" id="nlType">${Object.entries(EDGE_TYPES).map(([k,v]) => `<option value="${k}" ${k===(n.type==='metric'?'measures':'relates')?'selected':''}>${v.label}</option>`).join('')}</select><input class="inp" id="nlW" type="number" step="0.1" value="0.6" style="width:70px" title="Вес"></div>
        <input class="inp" id="nlTarget" list="nlList" placeholder="Начните вводить название узла…"><datalist id="nlList">${D.nodes().filter(x => x.id !== n.id).map(x => `<option value="${esc(x.title)}">${TYPES[x.type].short}</option>`).join('')}</datalist>
        <div class="row" style="margin-top:8px"><button class="btn sm primary" data-act="addLink" data-id="${n.id}">Добавить</button><button class="btn sm" data-act="link" data-id="${n.id}">Выбрать на графе</button></div>
        <div class="faint small" style="margin-top:6px" id="nlHint">${esc(EDGE_TYPES[n.type==='metric'?'measures':'relates'].hint)}</div></div>`;
  },
  calc(n){
    const pr = Analytics.progress(n.id); let h = '';
    h += `<div class="card" style="padding:10px 12px;margin-bottom:10px"><b data-help="progress">Прогресс: ${pr ? pct(pr.value) : '—'}</b><div class="explain">${pr ? esc(pr.method) + (pr.parts ? '<br>' + pr.parts.map(esc).join('<br>') : '') : 'Для этого узла прогресс не считается: нет метрики, составных частей или уровня.'}</div></div>`;
    h += `<div class="card" style="padding:10px 12px;margin-bottom:10px"><b data-help="influence">Значимость относительно целей: ${Analytics.influence().seeds ? Math.round(Analytics.inf(n.id)) + ' / 100' : '—'}</b><div class="explain">${esc(Analytics.explainInfluence(n.id))}</div></div>`;
    if (n.type === 'goal') {
      const f = Analytics.forecast(n.id); const bp = Analytics.barrierPressure(n.id);
      h += `<div class="card" style="padding:10px 12px;margin-bottom:10px"><div class="row"><b>Прогноз</b> ${fcPill(f)}</div><div class="explain">${esc(f?.text || '')}${f?.slope != null ? `<br>Темп по тренду: ${fmtNum(f.slope*7)} ${esc(f.metric.unit)}/нед${f.need ? ` · нужен: ${fmtNum(f.need*7)} ${esc(f.metric.unit)}/нед` : ''}<br>Диапазон (квартили наклонов): ${f.etaFast ? fmtDate(f.etaFast) : '—'} … ${f.etaSlow ? fmtDate(f.etaSlow) : 'не достигается'}` : ''}</div>
        ${f?.pts ? Charts.line({series: f.pts.map(p => [addDays(todayISO(), p[0]), p[1]]), target: n.targetValue, avg: false, unit: f.metric.unit, w: 300, h: 160, trend: [[addDays(todayISO(), f.pts[0][0]), f.ts.intercept + f.ts.slope * f.pts[0][0]], [todayISO(), f.ts.intercept]]}) : ''}</div>`;
      h += `<div class="card" style="padding:10px 12px"><b>Давление барьеров: ${fmtNum(bp.value)}</b><div class="explain">${bp.list.length ? bp.list.map(e => `«${esc(D.node(e.source).title)}» → «${esc(D.node(e.target).title)}»: |${e.weight}| × ${Math.round((D.node(e.source).probability ?? .5)*100)}%`).join('<br>') : 'Барьеров, ослабляющих цель или её части, нет.'}</div></div>`;
    }
    if (n.type === 'habit') { const a = Analytics.adherence(n.id); if (a) h += `<div class="explain">Выполнено ${round(a.done,1)} из ${a.expected} запланированных за 28 дней («частично» = 0,5). Серия: ${a.streak}.</div>`; }
    return h;
  },
  hist(n){
    const items = D.s.log.filter(l => (l.ids || []).includes(n.id));
    const observations = Object.entries(D.s.journal).filter(([, e]) => (e.nodeIds || []).includes(n.id)).sort((a,b) => b[0].localeCompare(a[0]));
    const personal=(D.s.inbox||[]).filter(x=>(x.nodeIds||[]).includes(n.id)).sort((a,b)=>b.t-a.t);
    const newLinked='<div class="section-title" data-lg-icon="journal">Связанные записи</div>'+(personal.slice(0,20).map(recordRow).join('')||'<div class="muted small">Нет связанных записей.</div>');
    const linked = `<div class="section-title" data-lg-icon="journal">Связанные записи журнала ${observations.length ? '· ' + observations.length : ''}</div>` +
      (observations.slice(0, 20).map(([date, e]) => `<div class="entry"><button class="btn sm" data-act="journalOpen" data-d="${esc(date)}">${fmtDateY(date)} →</button><div style="white-space:pre-wrap;margin-top:5px">${esc(e.text.length > 240 ? e.text.slice(0,240) + '…' : e.text)}</div></div>`).join('') || '<div class="muted small">Нет связанных записей. Привязка необязательна.</div>') +
      (observations.length > 20 ? '<div class="muted small">Показаны 20 последних записей. Остальные доступны в журнале или в истории соответствующего навыка.</div>' : '');
    const revisions = [...(n.semanticHistory || [])].sort((a,b) => b.date.localeCompare(a.date) || b.t-a.t);
    const evolution = `<div class="section-title" data-lg-icon="history">Смысловые изменения ${revisions.length ? '· '+revisions.length : ''}</div>
      ${n.archived ? '' : `<button class="btn sm" data-act="semanticChange" data-id="${esc(n.id)}">+ Зафиксировать изменение</button>`}
      <div class="muted small" style="margin:6px 0">Изменения, которые вы сами отметили как значимые. Обычная правка текста не создаёт такую запись.</div>` +
      (revisions.map(r => `<div class="entry"><b>${fmtDateY(r.date)}</b>
        <div class="faint small">Было</div><div style="white-space:pre-wrap;overflow-wrap:anywhere">${esc(r.before || 'Описание отсутствовало')}</div>
        <div class="faint small" style="margin-top:5px">Стало</div><div style="white-space:pre-wrap;overflow-wrap:anywhere">${esc(r.after)}</div>
        ${r.reason ? `<div class="faint small" style="margin-top:5px">Почему изменилось</div><div style="white-space:pre-wrap;overflow-wrap:anywhere">${esc(r.reason)}</div>` : ''}
        ${r.source ? `<details style="margin-top:8px"><summary class="small">Основание · ${fmtDateY(r.source.date)}</summary><div style="white-space:pre-wrap;overflow-wrap:anywhere">${esc(r.source.text)}</div>${D.s.journal[r.source.date]?.text === r.source.text ? `<button class="btn sm" data-act="journalOpen" data-d="${esc(r.source.date)}">Открыть запись →</button>` : '<div class="faint small">Сохранённый текст на момент фиксации; исходная запись изменена или удалена.</div>'}</details>` : ''}
        <div class="faint small" style="margin-top:5px">Зафиксировано ${fmtTime(r.t)}</div></div>`).join('') || '<div class="muted small">Пока нет смысловых изменений.</div>');
    const discoveries = (D.s.discoveries || []).filter(x=>(x.nodeIds || []).includes(n.id)).sort((a,b)=>b.date.localeCompare(a.date)||b.t-a.t);
    const learned = '<div class="section-title" data-lg-icon="discovery">Связанные открытия</div>' + (discoveries.slice(0,20).map(x=>discoveryEntry(x,true)).join('') || '<div class="muted small">Нет связанных открытий.</div>') + (discoveries.length>20 ? '<div class="faint small">Показаны 20 последних. Остальные доступны в журнале по названию элемента.</div>' : '');
    const deadlineItems = n.type === 'goal' ? [...(n.deadlineHistory || [])].sort((a,b)=>(b.changedAt||0)-(a.changedAt||0)) : [];
    const deadlineHistory = n.type === 'goal'
      ? '<div class="section-title" data-lg-icon="history">История сроков ' + (deadlineItems.length ? '· ' + deadlineItems.length : '') + '</div>' +
        (deadlineItems.map(h => {
          const from = h.from ? fmtDateY(h.from) : 'не установлен';
          const to = h.to ? fmtDateY(h.to) : 'снят';
          const action = !h.from ? 'Срок установлен' : !h.to ? 'Срок снят' : 'Срок перенесён';
          return `<div class="entry"><b>${esc(action)}</b><div class="small muted">${esc(h.changedOn ? fmtDateY(h.changedOn) : h.changedAt ? fmtDateY(iso(new Date(h.changedAt))) : 'Дата не указана')}</div><div>${esc(from)} → ${esc(to)}</div>${h.reason ? `<div class="small" style="margin-top:5px;white-space:pre-wrap;overflow-wrap:anywhere">${esc(h.reason)}</div>` : ''}</div>`;
        }).join('') || '<div class="muted small">Срок ещё не изменялся.</div>')
      : '';
    return deadlineHistory + evolution + newLinked + linked + learned + '<div class="section-title" data-lg-icon="history">Техническая история узла</div>' + (items.map(l => `<div class="log-item"><time>${fmtTime(l.t)}</time><span>${l.origin==='ai'?'<span class="pill acc">ИИ</span> ':''}${esc(l.label)}</span></div>`).join('') || '<div class="muted small">Изменений пока нет. Здесь появляется каждое действие с этим узлом — включая изменения, сделанные через ИИ-чат.</div>');
  },
  edge(e){
    if (!e) return this.overview(); const a = D.node(e.source), b = D.node(e.target);
    return `<div class="ptype">⟶ Связь</div>
      <div style="margin-top:12px">${this.fld('Тип', `<select class="inp" data-ch="etype" data-id="${e.id}">${Object.entries(EDGE_TYPES).map(([k,v]) => `<option value="${k}" ${e.type===k?'selected':''}>${v.label}</option>`).join('')}</select>`)}
      <div class="faint small" style="margin:-6px 0 10px">${esc(EDGE_TYPES[e.type].hint)}</div>
      ${['influences','uses','part'].includes(e.type) ? this.fld(e.type==='influences' ? `Вес: <b>${e.weight > 0 ? '+' : ''}${e.weight}</b> (−1 ослабляет … +1 усиливает)` : 'Вес', e.type === 'influences' ? `<input type="range" min="-1" max="1" step="0.1" value="${e.weight}" data-ch="eweight" data-id="${e.id}" style="width:100%">` : `<input class="inp" type="number" step="any" value="${e.weight}" data-ch="eweight" data-id="${e.id}">`) : ''}
      ${this.fld('Комментарий', `<textarea class="inp" rows="2" data-ch="ecomment" data-id="${e.id}">${esc(e.comment||'')}</textarea>`)}
      <div class="small muted" style="margin-bottom:10px">Источник: ${e.origin === 'ai' ? 'предложена ИИ и подтверждена' : 'вручную'}</div>
      <div class="row"><button class="btn sm" data-act="flipEdge" data-id="${e.id}">⇄ Развернуть</button><button class="btn sm danger" data-act="delEdge" data-id="${e.id}">Удалить связь</button></div></div>`;
  },
  after(){
    const tSel = $('#nlType'); if (tSel) { const upd = () => { $('#nlHint').textContent = EDGE_TYPES[tSel.value].hint; $('#nlW').style.display = ['influences','uses','part'].includes(tSel.value) ? '' : 'none'; }; tSel.onchange = upd; upd(); }
  }
};

/* ================= Диалоги ================= */
const UI = {
  inboxEdit(id){
    const item=(D.s.inbox||[]).find(x=>x.id===id);if(!item)return;
    const chosen=new Set(item.nodeIds||[]);
    const candidates=D.nodes(undefined,true).sort((a,b)=>a.title.localeCompare(b.title,'ru'));
    this.open(`<h3 data-lg-icon="journal">Запись · ${esc(fmtDateY(recordDate(item)))} · ${esc(fmtTime(item.t))}</h3><textarea class="inp" id="inboxEditText" rows="5" maxlength="20000" autofocus>${esc(item.text)}</textarea><label class="fld"><span>Категория</span><select class="inp" id="inboxEditType">${recordOptions(item.type)}</select></label><div class="section-title" data-lg-icon="graph">Связать с элементами</div><input class="inp" id="recordNodeSearch" placeholder="Найти любой элемент…"><div id="recordNodeOptions" style="max-height:210px;overflow:auto;margin-top:8px"></div><div id="inboxEditError" class="small" role="alert"></div><div class="actions"><button class="btn danger" id="inboxDelete">Удалить</button><span style="flex:1"></span><button class="btn" data-close>Отмена</button><button class="btn primary" id="inboxEditSave">Сохранить</button></div>`);
    const search=$('#recordNodeSearch'),list=$('#recordNodeOptions');
    const render=()=>{const q=norm(search.value);list.innerHTML=candidates.filter(n=>!q||norm(n.title+' '+TYPES[n.type].label).includes(q)).map(n=>`<label class="row" style="padding:5px 0"><input type="checkbox" value="${esc(n.id)}" ${chosen.has(n.id)?'checked':''}>${LGRIcons.node(n,'lg-glyph lg-glyph-small')} ${esc(n.title)} <span class="faint small">${esc(TYPES[n.type].short)}${n.archived?' · архив':''}</span></label>`).join('')||'<div class="muted small">Нет подходящих элементов</div>';};
    search.oninput=render;list.onchange=e=>{const t=e.target;if(t.type==='checkbox'){if(t.checked)chosen.add(t.value);else chosen.delete(t.value);}};render();
    $('#inboxEditSave').onclick=()=>{if(!Ops.saveInbox($('#inboxEditText').value,id,{type:$('#inboxEditType').value,nodeIds:[...chosen]})){ $('#inboxEditError').textContent='Введите текст записи.';return;}this.close();toast('Запись сохранена',null,true);};
    $('#inboxDelete').onclick=()=>{this.close();Ops.removeInbox(id);toast('Запись удалена. Можно отменить',null,true);};
  },
  discoveryEdit(id){
    const item = (D.s.discoveries || []).find(x=>x.id===id); if (!item) return;
    const chosen = new Set(item.nodeIds || []);
    const candidates = D.nodes(undefined,true).filter(n=>!n.archived || chosen.has(n.id)).sort((a,b)=>a.title.localeCompare(b.title,'ru'));
    this.open(`<h3>${isSkillPractice(item)?'Материал практики':'Открытие'} · ${fmtDateY(item.date)}</h3>
      <label class="fld"><span>${isSkillPractice(item)?'Материал / результат практики':'Что узнал нового?'}</span><textarea class="inp" id="discEditText" rows="4" maxlength="20000" autofocus>${esc(item.text)}</textarea></label>
      <label class="fld"><span>Источник (необязательно)</span><input class="inp" id="discSource" maxlength="2000" value="${esc(item.source || '')}" ${isSkillPractice(item)?'readonly':''} placeholder="Книга, автор, разговор, собственное наблюдение"></label>
      <label class="fld"><span>Применение / результат (необязательно)</span><textarea class="inp" id="discApplication" rows="3" maxlength="4000" placeholder="Как можно использовать? Что уже попробовал, что получилось?">${esc(item.application || '')}</textarea></label>
      <div class="section-title" data-lg-icon="graph">Связанные элементы (необязательно)</div>
      <input class="inp" id="discSearch" placeholder="Найти элемент…">
      <div id="discOptions" style="max-height:150px;overflow:auto;margin-top:8px"></div>
      <div id="discError" class="small" style="color:var(--bad)"></div>
      <div class="actions"><button class="btn danger" id="discDelete">Удалить</button><span style="flex:1"></span><button class="btn" data-close>Отмена</button><button class="btn primary" id="discSave">Сохранить</button></div>`);
    const search=$('#discSearch'), list=$('#discOptions');
    const render=()=>{const q=norm(search.value);list.innerHTML=candidates.filter(n=>!q||norm(n.title).includes(q)).map(n=>`<label class="chk" style="display:flex;padding:5px 0"><input type="checkbox" value="${esc(n.id)}" ${chosen.has(n.id)?'checked':''}> ${esc(n.title)} ${n.archived?'(архив)':''}</label>`).join('') || '<div class="muted small">Элементы не найдены</div>';};
    list.addEventListener('change',e=>{const t=e.target;if(t.type==='checkbox')t.checked?chosen.add(t.value):chosen.delete(t.value);});
    search.addEventListener('input',render);render();
    $('#discSave').onclick=()=>{
      if(!Ops.saveDiscovery({id,date:item.date,text:$('#discEditText').value,source:isSkillPractice(item)?item.source:$('#discSource').value,application:$('#discApplication').value,nodeIds:[...chosen]})){ $('#discError').textContent='Введите непустой текст открытия.';return; }
      this.close();toast('Открытие сохранено',null,true);
    };
    $('#discDelete').onclick=()=>{this.close();Ops.removeDiscovery(id);toast('Открытие удалено. Можно отменить',null,true);};
  },
  semanticChange(id){
    const n = D.node(id); if (!n || n.archived) return;
    this.open(`<h3>Изменение · ${esc(n.title)}</h3>
      <div class="muted small" style="margin-bottom:10px">Прежнее описание автоматически сохранится в истории.</div>
      <label class="fld"><span>Новое описание</span><textarea class="inp" id="semanticAfter" rows="5" maxlength="20000" autofocus>${esc(n.desc||'')}</textarea></label>
      <details style="margin-bottom:10px"><summary class="muted small" style="cursor:pointer">Уточнить дату и причину (необязательно)</summary>
        <label class="fld" style="margin-top:8px"><span>Дата изменения</span><input class="inp" id="semanticDate" type="date" value="${todayISO()}" max="${todayISO()}"></label>
        <label class="fld"><span>Почему изменилось</span><textarea class="inp" id="semanticReason" rows="2" maxlength="4000" placeholder="Например, новый опыт или наблюдение"></textarea></label>
      </details>
      <div class="small" id="semanticError" style="color:var(--bad)"></div>
      <div class="actions"><button class="btn" data-close>Отмена</button><button class="btn primary" id="semanticSave">Зафиксировать</button></div>`);
    const save = () => {
      if (!Ops.recordSemanticChange(id,{date:$('#semanticDate').value,after:$('#semanticAfter').value,reason:$('#semanticReason').value})) {
        $('#semanticError').textContent = 'Укажите новое непустое описание и корректную дату.';
        return;
      }
      this.close(); toast('Изменение зафиксировано', null, true);
    };
    $('#semanticSave').onclick = save;
    $('#semanticAfter').addEventListener('keydown', e => { if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') { e.preventDefault(); save(); } });
  },
  journalNodes(date){
    const entry = D.s.journal[date];
    if (!entry || !entry.text.trim()) return toast('Сначала внесите текст записи');
    const chosen = new Set(entry.nodeIds || []);
    const candidates = D.nodes(undefined, true).filter(n => !n.archived || chosen.has(n.id)).sort((a,b) => a.title.localeCompare(b.title, 'ru'));
    this.open(`<h3>Связанные элементы · ${fmtDateY(date)}</h3>
      <div class="muted small" style="margin-bottom:8px">Выберите, к каким существующим элементам относится запись. Это не означает, что между ними доказано влияние.</div>
      <input class="inp" id="journalNodeSearch" placeholder="Найти элемент…" autofocus>
      <div id="journalNodeOptions" style="max-height:300px;overflow:auto;margin-top:10px"></div>
      <div class="actions"><button class="btn" data-close>Отмена</button><button class="btn primary" id="journalNodeSave">Сохранить</button></div>`);
    const search = $('#journalNodeSearch'), list = $('#journalNodeOptions');
    const render = () => {
      const q = norm(search.value);
      list.innerHTML = candidates.filter(n => !q || norm(n.title + ' ' + (TYPES[n.type]?.label || '')).includes(q)).map(n =>
        `<label class="chk" style="display:flex;padding:5px 0"><input type="checkbox" value="${esc(n.id)}" ${chosen.has(n.id) ? 'checked' : ''}> ${esc(n.title)} <span class="faint small">${esc(TYPES[n.type]?.label || n.type)}${n.archived ? ' · архив' : ''}</span></label>`
      ).join('') || '<div class="muted small">Элементы не найдены</div>';
    };
    list.addEventListener('change', e => { const t = e.target; if (t.type === 'checkbox') t.checked ? chosen.add(t.value) : chosen.delete(t.value); });
    search.addEventListener('input', render); render();
    $('#journalNodeSave').onclick = () => { Ops.setJournalNodes(date, [...chosen]); this.close(); App.renderView(); };
  },
  welcome(){
    this.open(`<h3>Добро пожаловать в LifeGraph</h3>
      <div class="muted" style="margin-bottom:14px">База данных пока пустая. С чего начнём? Выбор можно поменять позже в «Настройках».</div>
      <div style="display:flex;flex-direction:column;gap:8px">
        <button class="btn" style="justify-content:flex-start;padding:10px 14px;white-space:normal;text-align:left" data-act="welcomeBlank"><b>Чистый лист</b>&nbsp;<span class="muted">— 4 сферы жизни и базовые метрики</span></button>
        <button class="btn" style="justify-content:flex-start;padding:10px 14px;white-space:normal;text-align:left" data-act="welcomeDemo"><b>Демо-данные</b>&nbsp;<span class="muted">— пример с историей за 75 дней</span></button>
        <label class="btn" style="justify-content:flex-start;padding:10px 14px;white-space:normal;text-align:left"><b>Импорт JSON</b>&nbsp;<span class="muted">— восстановить или перенести данные LifeGraph</span><input type="file" accept=".json,application/json" data-ch="importJson" hidden></label>
      </div>`);
  },
  open(html){ if(typeof HelpGraph!=='undefined') HelpGraph.destroy(); const m = $('#modal'); m.innerHTML = `<div class="dlg">${html}</div>`; m.classList.add('open'); setTimeout(() => { const f = $('.dlg [autofocus]'); f && f.focus(); }, 20); },
  close(){ if(typeof HelpGraph!=='undefined') HelpGraph.destroy(); $('#modal').classList.remove('open'); $('#modal').innerHTML = ''; },
  confirm(text, okLabel='Да'){ return new Promise(res => { this.open(`<h3>${esc(text)}</h3><div class="actions"><button class="btn" id="cNo">Отмена</button><button class="btn primary" id="cYes" autofocus>${okLabel}</button></div>`); $('#cNo').onclick = () => { this.close(); res(false); }; $('#cYes').onclick = () => { this.close(); res(true); }; }); },

  createDialog({type='goal', pos=null, parent=null, title='', due=null}={}){
    const parents = D.nodes().filter(n => ['goal','sphere'].includes(n.type));
    this.open(`<h3>Новый узел</h3>
      <div class="seg node-create-types" style="margin-bottom:12px;flex-wrap:wrap">${Object.entries(TYPES).map(([k,t]) => `<button class="${k===type?'on':''}" data-t="${k}">${LGRIcons.glyph(k,'lg-glyph lg-glyph-small')} ${esc(t.short)}</button>`).join('')}</div>
      <label class="fld"><span>Название</span><input class="inp" id="cTitle" value="${esc(title)}" autofocus placeholder="Например: Пробежать 10 км"></label>
      <label class="fld" id="cParentWrap"><span>Входит в (связь «часть»)</span><select class="inp" id="cParent"><option value="">— без родителя —</option>${parents.map(p => `<option value="${p.id}" ${parent===p.id?'selected':''}>${TYPES[p.type].icon} ${esc(p.title)}</option>`).join('')}</select></label>
      <div class="actions"><button class="btn" data-close>Отмена</button><button class="btn primary" id="cOk">Создать</button></div>`);
    let t = type; const upd = () => { $$('.dlg .seg button').forEach(b => b.classList.toggle('on', b.dataset.t === t)); $('#cParentWrap').style.display = ['metric','resource','sphere'].includes(t) ? 'none' : ''; }; upd();
    $$('.dlg .seg button').forEach(b => b.onclick = () => { t = b.dataset.t; upd(); });
    const ok = () => { const ti = $('#cTitle').value.trim(); if (!ti) return $('#cTitle').focus(); const par = $('#cParent').value;
      const extra = {}; if (pos) extra.pos = pos; if (due && t === 'action') extra.due = due;
      const n = Ops.addNode(t, ti, extra, par && !['metric','resource','sphere'].includes(t) ? {target: par, type: 'part', weight: 1} : null);
      this.close(); App.select(n.id); toast(`Создано: ${ti}`, null, true); };
    $('#cOk').onclick = ok; $('#cTitle').onkeydown = e => { if (e.key === 'Enter') ok(); };
  },

  linkDialog(from, to){
    const a = D.node(from), b = D.node(to);
    let type = a.type === 'metric' ? 'measures' : b.type === 'resource' ? 'uses' : (b.type === 'goal' || b.type === 'sphere') && ['goal','action','habit'].includes(a.type) ? 'part' : 'relates';
    this.open(`<h3>Связь</h3><div style="margin-bottom:12px">${icon(a)} <b>${esc(a.title)}</b> → ${icon(b)} <b>${esc(b.title)}</b></div>
      <label class="fld"><span>Тип связи</span><select class="inp" id="lType">${Object.entries(EDGE_TYPES).map(([k,v]) => `<option value="${k}" ${k===type?'selected':''}>${v.label} — ${v.hint}</option>`).join('')}</select></label>
      <label class="fld" id="lWWrap"><span>Вес: <b id="lWv">+0.6</b></span><input type="range" id="lW" min="-1" max="1" step="0.1" value="0.6" style="width:100%"></label>
      <div id="lErr" class="small" style="color:var(--bad);min-height:18px"></div>
      <div class="actions"><button class="btn" data-act="swapLink" data-a="${from}" data-b="${to}">⇄ Поменять направление</button><span style="flex:1"></span><button class="btn" data-close>Отмена</button><button class="btn primary" id="lOk">Связать</button></div>`);
    const upd = () => { type = $('#lType').value; $('#lWWrap').style.display = type === 'influences' ? '' : 'none'; $('#lWv').textContent = ($('#lW').value > 0 ? '+' : '') + $('#lW').value; const err = validateEdge(from, to, type); $('#lErr').textContent = err || ''; $('#lOk').disabled = !!err; };
    $('#lType').onchange = upd; $('#lW').oninput = upd; upd();
    $('#lOk').onclick = () => { const e = Ops.addEdge(from, to, type, type === 'influences' ? Number($('#lW').value) : 1); this.close(); if (e) toast('Связь создана', null, true); };
  },

  ctxMenu(id, ev){
    const n = D.node(id); const m = document.createElement('div'); m.className = 'card'; m.id = 'ctx';
    Object.assign(m.style, {position:'fixed', left: ev.clientX + 'px', top: ev.clientY + 'px', zIndex: 40, padding: '6px', boxShadow: 'var(--shadow)', minWidth: '200px'});
    const it = (act, label, extra='') => `<div class="qk-item" data-act="${act}" data-id="${id}" ${extra}>${label}</div>`;
    m.innerHTML = `<div class="small muted" style="padding:4px 10px">${esc(n.title)}</div>` + it('link', '⟶ Связать с…') + it('focusOn', '◎ Фокус') + (['goal','sphere'].includes(n.type) ? it('addChild', '+ Подцель / действие') : '') + (n.type==='goal' ? it('aiDecompose', '✦ Разложить на шаги (ИИ)') : '') + it('sel', '✎ Свойства') + it('archive', '🗄 В архив');
    $('#ctx')?.remove(); document.body.appendChild(m);
    setTimeout(() => document.addEventListener('click', () => m.remove(), {once: true}), 10);
  },

  planDay(day=App.day){
    this.open(`<h3>План на ${fmtDate(day)}</h3>
      <div class="muted small" style="margin-bottom:8px">Введите дела по одному на строку. Каждая строка станет отдельным действием со сроком на выбранный день. Существующие привычки и задачи сохраняются.</div>
      <textarea class="inp" id="dayPlanText" rows="7" autofocus placeholder="Подготовить отчёт\nПозвонить поставщику\nПроверить документы"></textarea>
      <div class="actions"><button class="btn" data-close>Отмена</button><button class="btn primary" id="dayPlanSave">Добавить в план</button></div>`);
    const input = $('#dayPlanText');
    $('#dayPlanSave').onclick = () => {
      const titles = [...new Set(input.value.split(/\r?\n/).map(x => x.trim()).filter(Boolean))];
      if (!titles.length) return input.focus();
      titles.forEach(title => Ops.addNode('action', title, {due: day}));
      this.close(); App.renderView();
      toast(`Добавлено в план: ${titles.length} ${titles.length === 1 ? 'действие' : 'действий'}`);
    };
  },

  quick(){
    this.open(`<input class="inp" id="qk" autofocus placeholder="цель: Пробежать полумарафон #бег > Здоровье   — или найдите узел" style="font-size:1.071429rem;padding:9px 12px">
      <div class="qk-list" id="qkList"></div>
      <div class="qk-help">Создание: <code>тип: название</code>, теги <code>#тег</code>, родитель <code>&gt; название цели или сферы</code>, важность <code>!5</code>, срок <code>до 2027-03-01</code>.<br>
      Типы: цель, действие, привычка, навык, качество, метрика, барьер, ресурс, сфера. Без префикса — поиск по узлам. ↑↓ — выбор, Enter — выполнить.</div>`);
    const inp = $('#qk'); let items = [], idx = 0;
    const TYPEWORDS = {цель:'goal', подцель:'goal', действие:'action', задача:'action', шаг:'action', привычка:'habit', навык:'skill', качество:'skill', метрика:'metric', показатель:'metric', барьер:'barrier', ограничение:'barrier', ресурс:'resource', сфера:'sphere'};
    const parse = v => {
      const m = v.match(/^\s*([а-яё]+)\s*:\s*(.+)$/i); if (!m || !TYPEWORDS[m[1].toLowerCase()]) return null;
      let rest = m[2]; const tags = [...rest.matchAll(/#([\wа-яё-]+)/gi)].map(x => x[1]); rest = rest.replace(/#([\wа-яё-]+)/gi, '');
      let imp = rest.match(/!([1-5])/); rest = rest.replace(/!([1-5])/, '');
      let due = rest.match(/до\s+(\d{4}-\d{2}-\d{2})/); rest = rest.replace(/до\s+\d{4}-\d{2}-\d{2}/, '');
      let parent = null; const pm = rest.match(/>\s*(.+)$/); if (pm) { rest = rest.replace(/>\s*(.+)$/, ''); parent = D.findByTitle(pm[1]).map(x => x.n).find(x => ['goal','sphere'].includes(x.type)) || null; }
      return {type: TYPEWORDS[m[1].toLowerCase()], word: m[1].toLowerCase(), title: rest.trim().replace(/\s+/g,' '), tags, imp: imp ? +imp[1] : null, due: due ? due[1] : null, parent};
    };
    const render = () => {
      const v = inp.value; const p = parse(v); items = [];
      if (p && p.title) items.push({kind:'create', p, label: `Создать: ${TYPES[p.type].icon} <b>${esc(p.title)}</b> <span class="faint">${TYPES[p.type].short}${p.parent ? ' → ' + esc(p.parent.title) : ''}${p.tags.length ? ' · #' + p.tags.map(esc).join(' #') : ''}${p.imp ? ' · важность ' + p.imp : ''}${p.due ? ' · до ' + fmtDate(p.due) : ''}</span>`});
      else if (v.trim()) { D.findByTitle(v).slice(0, 8).forEach(x => items.push({kind:'go', id: x.n.id, label: `${icon(x.n)} ${esc(x.n.title)} <span class="faint small">${TYPES[x.n.type].short}</span>`})); items.push({kind:'chat', label: `Спросить ИИ-чат: «${esc(v)}»`}); }
      else VIEW_ORDER.filter(v=>!Modules.items.has(v)||Modules.enabled(v)).forEach((vv, i) => items.push({kind:'view', v: vv, label: `${LGRIcons.glyph(vv,'lg-glyph lg-glyph-small')} Перейти: ${NAV[vv][1]} <span class="faint small">${i<PRIMARY_VIEWS.length?i+1:''}</span>`}));
      idx = Math.min(idx, items.length - 1); if (idx < 0) idx = 0;
      $('#qkList').innerHTML = items.map((it, i) => `<div class="qk-item ${i===idx?'on':''}" data-qi="${i}">${it.label}</div>`).join('');
      $$('[data-qi]').forEach(el => el.onclick = () => { idx = +el.dataset.qi; run(); });
    };
    const run = () => { const it = items[idx]; if (!it) return; this.close();
      if (it.kind === 'create') { const p = it.p; const extra = {tags: p.tags}; if (p.imp) extra.importance = p.imp; if (p.due) extra[p.type === 'goal' ? 'deadline' : 'due'] = p.due; if (p.word === 'качество') extra.subtype = 'качество';
        const n = Ops.addNode(p.type, p.title, extra, p.parent && !['metric','resource','sphere'].includes(p.type) ? {target: p.parent.id, type:'part', weight: 1} : null); App.select(n.id); toast('Создано: ' + p.title, null, true); }
      else if (it.kind === 'go') { App.select(it.id); if (App.view === 'graph') Graph.center(it.id); }
      else if (it.kind === 'view') App.setView(it.v);
      else if (it.kind === 'chat') { Chat.open(true); Chat.send(inp.value); } };
    inp.oninput = () => { idx = 0; render(); };
    inp.onkeydown = e => { if (e.key === 'ArrowDown') { e.preventDefault(); idx = Math.min(items.length-1, idx+1); render(); } else if (e.key === 'ArrowUp') { e.preventDefault(); idx = Math.max(0, idx-1); render(); } else if (e.key === 'Enter') { e.preventDefault(); run(); } };
    render();
  },

  review(){
    const T = todayISO(); const ws = addDays(T, -(weekday(T)-1)); const r = D.s.reviews[ws] || {};
    const habits = D.nodes('habit').map(h => ({h, a: Analytics.adherence(h.id, 7)})).filter(x => x.a);
    const diags = Analytics.diagnostics();
    const Q = [['wins','Что получилось на этой неделе?'],['misses','Что не получилось и почему?'],['change','Что меняю на следующей неделе?']];
    this.open(`<h3>Обзор недели с ${fmtDate(ws)}</h3>
      <div class="small muted" style="margin-bottom:6px">Привычки за 7 дней</div>
      ${habits.map(x => `<div class="row small" style="margin:3px 0"><span style="flex:1">${esc(x.h.title)}</span><div style="width:120px">${progBar(x.a.rate)}</div><span style="width:36px;text-align:right">${pct(x.a.rate)}</span></div>`).join('')}
      <div class="small muted" style="margin:12px 0 6px">Находок диагностики: ${diags.length} (${diags.filter(d=>d.sev==='bad').length} важных)</div>
      ${Q.map(([k, q]) => `<label class="fld"><span>${q}</span><textarea class="inp" rows="2" data-q="${k}">${esc(r[k]||'')}</textarea></label>`).join('')}
      <div class="actions"><button class="btn" data-close>Закрыть</button><button class="btn primary" id="rvOk">Сохранить обзор</button></div>`);
    $('#rvOk').onclick = () => { const v = {}; $$('[data-q]').forEach(t => v[t.dataset.q] = t.value); Store.change(`Обзор недели ${fmtDate(ws)}`, s => { s.reviews[ws] = v; if (v.wins || v.misses || v.change) { const txt = `Обзор недели.\nПолучилось: ${v.wins}\nНе получилось: ${v.misses}\nМеняю: ${v.change}`; s.journal[T] = {...(s.journal[T] || {}), text: (s.journal[T]?.text ? s.journal[T].text + '\n\n' : '') + txt, t: Date.now()}; } }); this.close(); toast('Обзор сохранён и добавлен в журнал'); };
  },
};

/* ================= Экспорт / импорт ================= */
const IO = {
  json(){
    if (Store.server) { window.location.href = 'api/export'; return; }
    const document = {
      format: 'lifegraph',
      formatVersion: 1,
      exportedAt: new Date().toISOString(),
      producer: {application: 'LifeGraph', version: 'browser'},
      manifest: {coreFormatVersion: 1, modules: []},
      data: {core: D.s, modules: {}},
    };
    download(JSON.stringify(document, null, 2), 'lifegraph-' + todayISO() + '.json', 'application/json');
  },
    csvMetrics(){ const ms = D.nodes('metric'); const dates = new Set(); ms.forEach(m => Object.keys(D.s.metricValues[m.id]||{}).forEach(d => dates.add(d)));
    const rows = [['дата', ...ms.map(m => `${m.title} (${m.unit})`)]]; [...dates].sort().forEach(d => rows.push([d, ...ms.map(m => D.metricVal(m.id, d) ?? '')]));
    download('﻿' + rows.map(r => r.map(c => /[;"\n]/.test(String(c)) ? `"${String(c).replace(/"/g,'""')}"` : c).join(';')).join('\n'), `lifegraph-metrics-${todayISO()}.csv`, 'text/csv'); },
  csvJournal(){ const rows = [['дата','запись','отметки','категория']]; const dates = new Set([...Object.keys(D.s.journal), ...Object.keys(D.s.checks).map(k => k.split('|')[0])]);
    [...dates].sort().forEach(d => rows.push([d, D.s.journal[d]?.text || '', Object.entries(D.s.checks).filter(([k]) => k.startsWith(d+'|')).map(([k,c]) => `${D.node(k.split('|')[1])?.title}: ${c.result}`).join(', '),D.s.journal[d]?JOURNAL_TYPES[recordType(D.s.journal[d].type)]:'']));
    for(const x of D.s.inbox||[])rows.push([recordDate(x),x.text,'',JOURNAL_TYPES[recordType(x.type)]]);
    for(const x of generalDiscoveries())rows.push([x.date,x.text,'',JOURNAL_TYPES.discovery]);
    download('﻿' + rows.map(r => r.map(c => `"${String(c).replace(/"/g,'""')}"`).join(';')).join('\n'), `lifegraph-journal-${todayISO()}.csv`, 'text/csv'); },
  graphml(){ const x = s => esc(s); let g = `<?xml version="1.0" encoding="UTF-8"?>\n<graphml xmlns="http://graphml.graphdrawing.org/xmlns">\n<key id="label" for="node" attr.name="label" attr.type="string"/><key id="type" for="node" attr.name="type" attr.type="string"/><key id="etype" for="edge" attr.name="type" attr.type="string"/><key id="w" for="edge" attr.name="weight" attr.type="double"/>\n<graph edgedefault="directed">\n`;
    D.nodes().forEach(n => g += `<node id="${n.id}"><data key="label">${x(n.title)}</data><data key="type">${n.type}</data></node>\n`);
    D.edges().forEach(e => g += `<edge source="${e.source}" target="${e.target}"><data key="etype">${e.type}</data><data key="w">${e.weight}</data></edge>\n`);
    download(g + '</graph></graphml>', `lifegraph-${todayISO()}.graphml`, 'application/xml'); },
  importJson(file){ const r = new FileReader(); r.onload = () => { try {
      const document = JSON.parse(r.result);
      const versioned = document && document.format === 'lifegraph'
        && Object.prototype.hasOwnProperty.call(document, 'formatVersion');
      const core = versioned ? document.data?.core : document;
      const moduleData = versioned ? document.data?.modules : null;
      if (versioned && document.formatVersion !== 1) {
        throw new Error('неподдерживаемая версия формата JSON');
      }
      if (versioned && (!moduleData || typeof moduleData !== 'object' || Array.isArray(moduleData))) {
        throw new Error('в файле отсутствует раздел data.modules');
      }
      const financeData = versioned ? moduleData?.finance : document.finance;
      const hasModules = versioned
        ? Object.keys(moduleData).length > 0
        : !!document.finance;
      if (!core || !Array.isArray(core.nodes) || !Array.isArray(core.edges)) {
        throw new Error('нет обязательных списков nodes/edges');
      }
      if (hasModules && !Store.server) {
        throw new Error('Данные модулей можно восстановить только при запуске LifeGraph через локальный сервер');
      }
      const ids = new Set(core.nodes.map(n => n.id));
      const bad = core.edges.filter(e => !ids.has(e.source) || !ids.has(e.target)).length;
      const financeCount = financeData && financeData.tables && financeData.tables.finance_operations
        ? financeData.tables.finance_operations.length : null;
      const summary = 'Импортировать ' + core.nodes.length + ' узлов и ' + core.edges.length + ' связей'
        + (financeData ? ', финансовых операций: ' + (financeCount === null ? '—' : financeCount) : '')
        + '? Текущие данные будут заменены.'
        + (bad ? ' Связей с отсутствующими узлами: ' + bad + ' — будут пропущены.' : '');
      UI.confirm(summary, 'Импортировать').then(async ok => { if (!ok) return;
        if (Store.server) {
          try {
            const response = await fetch('api/import', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(document)});
            const result = await response.json().catch(() => ({}));
            if (!response.ok) throw new Error(result.error || 'Сервер отклонил импорт');
            const restored = migrate(await Server.loadState());
            Server.last = Server.index(restored);
            Store.replace(restored, 'Импорт из JSON');
            toast(financeData ? 'Импорт графа и финансов выполнен' : 'Импорт графа выполнен', null, true);
          } catch(e) { toast('Импорт не выполнен: ' + e.message, 'bad'); }
          return;
        }
        const state = {...core, edges: core.edges.filter(e => ids.has(e.source) && ids.has(e.target))};
        delete state.format; delete state.schemaVersion; delete state.exported; delete state.exportedAt;
        delete state.producer; delete state.manifest; delete state.data;
        Store.replace(state, 'Импорт из JSON');
        Graph.sync({layout: !state.nodes.every(n => n.pos)});
        toast('Импорт выполнен', null, true);
      });
    } catch(e) { toast('Не удалось прочитать файл: ' + e.message, 'bad'); } }; r.readAsText(file); },
    importMd(file){ const r = new FileReader(); r.onload = () => {
      const lines = r.result.split(/\r?\n/).filter(l => /^\s*[-*+]\s+|^\s*\d+[.)]\s+|^#+\s/.test(l)); if (!lines.length) return toast('В файле нет списков или заголовков', 'bad');
      Store.change(`Импорт целей из Markdown (${lines.length} строк)`, s => { const stack = []; for (const l of lines) {
        const h = l.match(/^(#+)\s+(.+)/); const ind = h ? (h[1].length - 1) * 2 : l.match(/^\s*/)[0].replace(/\t/g,'  ').length + 20; const title = (h ? h[2] : l.replace(/^\s*([-*+]|\d+[.)])\s+/, '')).replace(/\[[ x]\]\s*/i, '').trim();
        const done = /\[x\]/i.test(l); while (stack.length && stack[stack.length-1].ind >= ind) stack.pop(); const par = stack[stack.length-1];
        const type = (!par && h) ? 'sphere' : 'goal';
        const n = makeNode(type, title, done ? {status:'done'} : {}); s.nodes.push(n); if (par) s.edges.push({id: uid('e'), source: n.id, target: par.id, type:'part', weight: 1}); stack.push({ind, id: n.id}); } });
      Graph.sync({layout: true}); toast('Импортировано: ' + lines.length, null, true); }; r.readAsText(file); },
};

/* ================= Обработчики событий ================= */
let stressBackup = null;
const Act = {
  help: () => Help.open(),
  helpGraph: () => HelpGraph.open(),
  inboxEdit: d=>UI.inboxEdit(d.id),
  recordAdd: d=>RecordComposer.add(d.d),
  recordNewDiscovery: d=>{const date=d.d||todayISO();RecordComposer.state(date).type='discovery';App.setView('today');App.day=date;App.renderView();$('#journalBox')?.focus();},
  recordUnlink: d=>{const x=D.s.inbox.find(x=>x.id===d.id);if(x)Ops.saveInbox(x.text,x.id,{nodeIds:(x.nodeIds||[]).filter(id=>id!==d.n)});},
  reflectNote: d=>{Views.reflection.selected=d.id;Views.reflection.screen='workspace';Views.reflection.tab='development';App.setView('reflection');},
  thoughtBack: ()=>{Views.reflection.screen='library';App.renderView();},
  convertThought: d=>{
    Views.reflection.selected=d.id;
    const result=Ops.convertThought(d.id);
    if(!result)return toast('Не удалось преобразовать мысль','bad');
    const n=result.node;
    if(result.created){
      App.select(n.id);
      toast('Создан элемент графа. Исходная запись сохранена.',null,true);
      return;
    }
    if(n.archived){App.select(n.id);toast('Элемент находится в архиве. Его можно восстановить.');return;}
    App.setView('graph');
    Graph.setFocus(null);
    const el=Graph.cy.getElementById(n.id);
    if(el.empty()||el.hasClass('filtered')){
      // Reveal the requested element without changing its semantic properties.
      Graph.filters.types.add(n.type);Graph.filters.statuses.add(n.status||'');
      Graph.filters.sphere='';Graph.filters.tag='';
      let p=D.parent(n.id);
      const seen=new Set();
      while(p&&!seen.has(p.id)){seen.add(p.id);Graph.collapsed.delete(p.id);p=D.parent(p.id);}
      if(Graph.scopeMode!=='all')Graph.setScope('all');
      Graph.sync();
    }
    App.select(n.id);App.renderView();
    setTimeout(()=>{if(App.view==='graph'&&App.sel?.id===n.id)Graph.center(n.id);},400);
  },
  developSkill: d=>{Views.development.selected=d.id;App.setView('development');},
  newSkill: ()=>UI.createDialog({type:'skill'}),
  inboxAll: ()=>{Views.journal.q='';Views.journal.ftype='';App.day=todayISO();App.setView('journal');},
  knowledgeMode: d=>{if(!['inbox','discoveries'].includes(d.v))return;Views.knowledge.mode=d.v;Views.knowledge.q='';App.renderView();},
  overviewCheck: d=>Ops.setCheck(todayISO(),d.id,d.r||null),
  overviewPlan: ()=>{App.day=todayISO();UI.planDay();},
  dayCreateNode: (d, t, e)=>e?.shiftKey?UI.planDay(d.due||App.day):UI.createDialog({type:'action',due:d.due||App.day}),
  overviewHistory: d=>{App.select(d.id);App.panelTab='hist';App.renderPanel();},
  view: d => { if(d.v==='reflection') Views.reflection.screen='library'; App.setView(d.v); }, sel: d => App.select(d.id), selEdge: d => App.selectEdge(d.id), ptab: d => { App.panelTab = d.v; App.renderPanel(); },
  new: d => UI.createDialog({type: d.type || 'goal', parent: App.sel?.kind === 'node' && ['goal','sphere'].includes(D.node(App.sel.id)?.type) && d.type !== 'sphere' && d.type !== 'metric' ? App.sel.id : null, due: d.due}),
  addChild: d => UI.createDialog({type: D.node(d.id).type === 'sphere' ? 'goal' : 'action', parent: d.id}),
  graphLayout: d => { Graph.setLayout(d.v); App.renderView(); },
  graphScope: d => { Graph.setScope(d.v); App.renderView(); },
  graphAddChild: d => { const n = D.node(d.id); if (n && ['sphere','goal'].includes(n.type)) Act.addChild(d); },
  graphToggleBranch: d => Graph.toggleBranch(d.id),
  graphAddSibling: d => {
    const n = D.node(d.id); if (!n) return;
    if (n.type === 'sphere') return UI.createDialog({type:'sphere'});
    const p = D.parent(n.id);
    if (!p) return UI.createDialog({type:n.type});
    if (!['sphere','goal'].includes(p.type)) return toast('Для этого узла нельзя создать соседний элемент', 'bad');
    UI.createDialog({type:n.type, parent:p.id});
  },
  addStep: d => UI.createDialog({type: 'action', parent: d.id}),
  check: d => Ops.setCheck(d.d||App.day, d.id, d.r || null),
  metric: d => Ops.setMetric(d.id, App.day, d.v === '' ? '' : Number(d.v)),
  day: d => { App.day = d.d === '0' ? todayISO() : addDays(App.day, +d.d); if (App.day > todayISO()) App.day = todayISO(); App.renderView(); },
  openDay: d => { App.day = d.d; App.setView('today'); },
  discoveryAdd: d => {
    const t=$('#discoveryText'); if(!t || !t.value.trim()) return t?.focus();
    if(Ops.saveDiscovery({date:d.d,text:t.value})) toast('Открытие сохранено',null,true);
  },
  discoveryEdit: d => UI.discoveryEdit(d.id),
  semanticChange: d => UI.semanticChange(d.id),
  journalNodes: d => UI.journalNodes(d.d),
  journalUnlink: d => {
    const entry = D.s.journal[d.d];
    if (!entry || !(entry.nodeIds || []).includes(d.id)) return;
    Ops.setJournalNodes(d.d, entry.nodeIds.filter(id => id !== d.id));
    App.renderView();
    toast('Привязка снята', null, true);
  },
  journalOpen: d => { App.day = d.d; App.setView('journal'); },
  review: () => UI.review(),
  imp: d => Ops.updateNode(d.id, {importance: +d.v}, `Важность «${D.node(d.id).title}»: ${d.v}`),
  color: d => Ops.updateNode(d.id, {color: d.v}),
  sched: d => { const n = D.node(d.id); Ops.updateNode(d.id, {schedule: d.m === 'perWeek' ? {mode:'perWeek', n: n.schedule?.n || 3, days: n.schedule?.days || [1,2,3,4,5,6,7]} : {mode:'days', days: n.schedule?.days || [1,2,3,4,5,6,7], n: n.schedule?.n}}); },
  schedDay: d => { const n = D.node(d.id); const days = new Set(n.schedule.days); const k = +d.d; days.has(k) ? days.delete(k) : days.add(k); if (!days.size) return toast('Нужен хотя бы один день', 'bad'); Ops.updateNode(d.id, {schedule: {...n.schedule, days: [...days].sort()}}); },
  archive: async d => { const n = D.node(d.id); const k = D.out(d.id).length + D.inc(d.id).length; Ops.archive(d.id); if (App.sel?.id === d.id) App.select(null); toast(`«${n.title}» в архиве${k ? ` (связей: ${k})` : ''}`, null, true); },
  restore: d => Ops.restore(d.id),
  purge: async d => { if (await UI.confirm(`Удалить «${D.node(d.id).title}» навсегда вместе со связями?`, 'Удалить')) Ops.purge(d.id); },
  delEdge: d => { Ops.removeEdge(d.id); if (App.sel?.kind === 'edge') App.select(null); toast('Связь удалена', null, true); },
  flipEdge: d => { const e = D.s.edges.find(x => x.id === d.id); const err = validateEdge(e.target, e.source, e.type, e.id); if (err) return toast(err, 'bad'); Ops.updateEdge(d.id, {source: e.target, target: e.source}); },
  link: d => { if (App.view !== 'graph') App.setView('graph'); Graph.startLink(d.id); },
  swapLink: d => { UI.close(); UI.linkDialog(d.b, d.a); },
  addLink: d => { const t = $('#nlTarget').value.trim(); const m = D.nodes().find(n => n.title === t) || D.findByTitle(t)[0]?.n; if (!m) return toast('Узел не найден', 'bad'); const type = $('#nlType').value; const e = Ops.addEdge(d.id, m.id, type, type === 'influences' ? clamp(Number($('#nlW').value), -1, 1) : Number($('#nlW').value) || 1); if (e) toast('Связь добавлена', null, true); },
  focusOn: d => { App.setView('graph'); App.select(d.id); Graph.setFocus(d.id); $('#toolbar').innerHTML = Views.graph.toolbar(); App.bindGraphSearch(); },
  focus: () => { const id = Graph.focusId ? null : (App.sel?.kind === 'node' ? App.sel.id : null); if (!Graph.focusId && !id) return toast('Сначала выберите узел'); Graph.setFocus(id); App.renderView(); },
  clusters: () => { Graph.clusters = !Graph.clusters; Graph.sync({layout: true}); App.renderView(); },
  layout: () => Graph.layout({randomize: true}),
  hier: () => { if (Graph.clusters) { Graph.clusters = false; Graph.sync(); App.renderView(); } Graph.layout({name:'hier'}); },
  fit: () => Graph.fit(), png: () => Graph.png(),
  full: () => { const el = $('#graphWrap'); document.fullscreenElement ? document.exitFullscreen() : el.requestFullscreen?.().then(() => setTimeout(() => { Graph.resize(); Graph.fit(); }, 100)); },
  fReset: () => { Graph.filters = {types: new Set(Object.keys(TYPES)), statuses: new Set(['idea','active','paused','done','']), sphere:'', tag:'', archived:false}; Graph.sync(); App.renderView(); },
  diagShow: d => { App.setView('graph'); Graph.highlight(d.ids.split(',')); if (d.ids.split(',').length === 1) App.select(d.ids); toast('Подсвечено на графе · Esc — сбросить'); },
  fix: d => { const f = d.fix; if (f === 'focus') Act.focusOn(d); else if (f === 'view') App.setView(d.id); else Act[f]?.(d); },
  treeTog: (d, el, e) => { e.stopPropagation(); const c = Views.tree.collapsed; c.has(d.id) ? c.delete(d.id) : c.add(d.id); App.renderView(); },
  treeAll: d => { const c = Views.tree.collapsed; c.clear(); if (d.v === '0') D.nodes().filter(n => ['goal','sphere'].includes(n.type)).forEach(n => c.add(n.id)); App.renderView(); },
  jColor: d => { Views.journal.colorBy = d.v; App.renderView(); }, jDay: d => { App.day = d.d; App.renderView(); },
  mSel: d => { Views.metrics.sel = d.id; App.renderView(); }, mPeriod: d => { Views.metrics.period = +d.v; App.renderView(); },
  assistantPromptAdd: () => {
    const input = $('#assistantPromptNew'); const text = input?.value.trim() || '';
    const prompts = D.s.settings.assistantPrompts || [];
    if (!text) return toast('Введите текст заготовки', 'bad');
    if (text.length > 500) return toast('Максимум 500 символов', 'bad');
    if (prompts.length >= 20) return toast('Можно сохранить не более 20 заготовок', 'bad');
    Store.change('Добавлена заготовка запроса помощника', s => { s.settings.assistantPrompts.push({id:uid('prompt'), text}); });
    Chat.renderPrompts();
  },
  assistantPromptMove: d => {
    const prompts = D.s.settings.assistantPrompts || []; const from = prompts.findIndex(p => p.id === d.id);
    const to = from + Number(d.dir);
    if (from < 0 || to < 0 || to >= prompts.length) return;
    Store.change('Изменён порядок заготовок помощника', s => { const list = s.settings.assistantPrompts; const [item] = list.splice(from, 1); list.splice(to, 0, item); });
    Chat.renderPrompts();
  },
  assistantPromptDelete: d => {
    const prompts = D.s.settings.assistantPrompts || [];
    if (!prompts.some(p => p.id === d.id)) return;
    Store.change('Удалена заготовка запроса помощника', s => { s.settings.assistantPrompts = s.settings.assistantPrompts.filter(p => p.id !== d.id); });
    Chat.renderPrompts();
  },
  assistantPromptDefaults: async () => {
    if (!await UI.confirm('Вернуть семь стандартных заготовок? Текущий список будет заменён.', 'Вернуть стандартные')) return;
    Store.change('Восстановлены стандартные заготовки помощника', s => {
      s.settings.assistantPrompts = DEFAULT_ASSISTANT_PROMPTS.map((text, i) => ({id:'assistant-' + (i + 1), text}));
    });
    Chat.renderPrompts();
  },
  authEnable: async () => {
    const password = $('#authNewPassword')?.value || '';
    const confirmation = $('#authNewPasswordConfirm')?.value || '';
    try {
      await AuthGate.enable(password, confirmation);
      toast('Защита паролем включена');
      App.renderView();
    } catch(e) { toast(e.message, 'bad'); }
  },
  authDisable: async () => {
    const password = $('#authDisablePassword')?.value || '';
    if (!await UI.confirm('Отключить запрос пароля при загрузке LifeGraph?', 'Отключить защиту')) return;
    try {
      await AuthGate.disable(password);
      toast('Защита паролем отключена');
      App.renderView();
    } catch(e) { toast(e.message, 'bad'); }
  },
  authChange: async () => {
    const current = $('#authChangeCurrent')?.value || '';
    const password = $('#authChangeNew')?.value || '';
    const confirmation = $('#authChangeConfirm')?.value || '';
    try {
      await AuthGate.changePassword(current, password, confirmation);
      toast('Пароль изменён');
      App.renderView();
    } catch(e) { toast(e.message, 'bad'); }
  },
  authLock: () => AuthGate.lock(),
  srvExport: async () => {
    try {
      const response = await fetch('api/export', {cache:'no-store'});
      if (!response.ok) {
        const data = await response.json().catch(() => ({}));
        throw new Error(data.error || ('HTTP ' + response.status));
      }
      download(await response.blob(), 'lifegraph-' + todayISO() + '.json', 'application/json');
    } catch(e) { toast('Не удалось скачать экспорт: ' + e.message, 'bad'); }
  },
  theme: d => Store.change('Тема оформления', s => { s.settings.theme = d.v; }, {kind:'reset'}),
  fontReset: ()=>Store.change('Восстановлен шрифт интерфейса',s=>{s.settings.uiFont='system';s.settings.uiFontSize=14;},{kind:'reset'}),
  thoughtLibraryTypesReset: () => {
    Store.change('Восстановлен рекомендуемый состав раздела «Мои мысли»', s => {
      s.settings.thoughtLibraryTypes = [...DEFAULT_THOUGHT_LIBRARY_TYPES];
    });
    App.renderView();
    toast('В разделе будут показаны рефлексия, мысли, идеи и инсайты', null, true);
  },
  exportJson: () => IO.json(), exportCsv: () => IO.csvMetrics(), exportJournal: () => IO.csvJournal(), exportGraphml: () => IO.graphml(),
  welcomeDemo: () => { UI.close(); Store.replace(makeDemo(), 'Загружены демо-данные'); Graph.needsLayout = true; Graph.sync(); },
  welcomeBlank: () => { UI.close(); Act.blank(true); },
  srvBackup: async () => { try { const r = await Server.backup(); toast('Резервная копия создана: ' + r.file); App.renderView(); } catch(e) { toast('Не удалось: ' + e.message, 'bad'); } },
  demo: async () => { if (await UI.confirm('Заменить текущие данные демо-данными? Можно отменить через Ctrl+Z.', 'Загрузить')) { Store.replace(makeDemo(), 'Загружены демо-данные'); Graph.sync({layout:true}); } },
  blank: async (skip) => { if (skip !== true && !await UI.confirm('Начать с чистого листа? Будут созданы только 4 сферы жизни и базовые метрики. Можно отменить через Ctrl+Z.', 'Начать')) return;
    const s = migrate({nodes:[], edges:[], settings: D.s.settings}); const prev = Store.state; Store.state = s;
    [['Здоровье',30],['Работа',35],['Семья',20],['Развитие',15]].forEach(([t, sh], i) => s.nodes.push(makeNode('sphere', t, {color: SPHERE_COLORS[i], share: sh})));
    [['Сон','ч','number'],['Настроение','балл','scale'],['Продуктивность','балл','scale']].forEach(([t,u,k]) => s.nodes.push(makeNode('metric', t, {unit:u, kind:k})));
    Store.state = prev; Store.replace(s, 'Новый проект с шаблоном сфер'); Graph.sync({layout:true}); },
  stress: d => { if (!Store.memoryOnly) stressBackup = Store.state; const t0 = performance.now(); Store.memoryOnly = true; Graph.clusters = false; Store.state = makeStress(+d.n); Store.undoStack = []; Store.redoStack = []; const gen = Math.round(performance.now() - t0);
    Graph.cy.elements().remove(); App.setView('graph'); Store.commit('reset'); Graph.sync({layout: true}); toast(`Тестовый граф: ${D.s.nodes.length} узлов, ${D.s.edges.length} связей · генерация ${gen} мс`); },
  stressEnd: () => { Store.memoryOnly = false; Store.state = stressBackup; stressBackup = null; Store.undoStack = []; Graph.cy.elements().remove(); Store.commit('reset'); Graph.sync({layout: !D.nodes().every(n => n.pos)}); App.setView('settings'); toast('Ваши данные возвращены'); },
  quick: () => UI.quick(), planDay: d => UI.planDay(d.d||App.day), chatFocus: () => { Chat.open(true); },
  aiDecompose: d => { Chat.open(true); Chat.send(`разложи цель ${D.node(d.id).title}`); },
  panelClose: () => App.select(null),
  chatTog: () => Chat.toggleSize(),
  chatExpand: () => Chat.toggleExpand(),
  chatSend: () => Chat.send($('#chatInput').value),
  chatSug: d => Chat.send(d.v),
  cmdApply: d => Chat.apply(d.id), cmdCancel: d => Chat.cancel(d.id), cmdPick: d => Chat.pick(d.id, d.v),
  undo: () => Store.undo(), redo: () => Store.redo(),
  suggMake: d => AI.makeSuggestions(!!d.web),
  suggDecide: d => AI.decide(+d.id, d.v),
  kbChunk: async d => { try { const c = await (await fetch('api/kb/chunk/' + d.id)).json(); UI.open(`<h3>${esc(c.doc)} <span class="faint small">${esc(c.locator)}</span></h3><div style="white-space:pre-wrap;line-height:1.55">${esc(c.text)}</div><div class="actions"><button class="btn" data-close>Закрыть</button></div>`); } catch(e) { toast('Фрагмент не найден', 'bad'); } },
  kbDel: async d => { if (await UI.confirm(`Удалить «${d.t}» из библиотеки?`, 'Удалить')) { await fetch('api/kb/' + d.id, {method: 'DELETE'}); await AI.refresh(); App.renderView(); } },
  aiMode: d => { AI.mode = d.v; AI.renderBar(); $('#chatInput').focus(); },
  aiCancel: async () => { try { const stopped = await AI.cancel(); if (!stopped) toast('Активный запрос не найден', 'warn'); } catch(e) { toast('Не удалось прервать запрос: ' + e.message, 'bad'); } },
  aiQueue: async (d, el) => { try { await AI.queue(d.mode, d.text || ''); el.outerHTML = '<span class="pill warn">в очереди — выполнится на компьютере с ИИ</span>'; } catch(e) { toast('Не удалось: ' + e.message, 'bad'); } },
  aiQueueRun: async () => { Chat.open(true); const w = Chat.bot('<span class="faint">Выполняю очередь запросов…</span>');
    try { const items = await AI.runQueue(); w.querySelector('.bub').innerHTML = `Выполнено запросов из очереди: ${items.length}.`; Chat.addCopyButton(w.querySelector('.bub'));
      items.forEach(it => { Chat.push('me', esc(it.mode === 'assistant' ? it.text : (it.mode === 'journal' ? 'Анализ дневника' : 'Обзор периода') + (it.text ? ': ' + it.text : ''))); Chat.bot(it.status === 'done' ? AI.md(it.result) : `<span style="color:var(--bad)">${esc(it.result)}</span>`); });
    } catch(e) { w.querySelector('.bub').innerHTML = `<span style="color:var(--bad)">${esc(e.message)}</span>`; Chat.addCopyButton(w.querySelector('.bub')); } },
  aiRefresh: async () => { await AI.refresh(); if (App.view === 'settings') App.renderView(); toast(AI.on ? 'ИИ доступен' : 'ИИ недоступен: ' + (AI.status?.error || '')); },
  aiSetMode: async d => { try { await AI.config({mode: d.v}); App.renderView(); } catch(e) { toast(e.message, 'bad'); } },
  aiReindex: async (d, el) => { el.disabled = true; el.textContent = 'Считаю…'; try { const r = await (await fetch('api/ai/reindex', {method: 'POST'})).json(); toast(r.error ? 'Ошибка: ' + r.error : `Индекс обновлён: ${r.updated}`); } catch(e) { toast(e.message, 'bad'); } await AI.refresh(); App.renderView(); },
  aiClearHist: async () => { if (await UI.confirm('Очистить историю разговоров с ИИ? Конспекты и данные графа не затрагиваются.', 'Очистить')) { await fetch('api/ai/history', {method: 'DELETE'}); toast('История очищена'); } },
  aiQueueDel: async d => { await fetch('api/ai/queue/' + d.id, {method: 'DELETE'}); await AI.refresh(); App.renderView(); },
};
const Ch = {
  title: t => { const v = t.value.trim(); if (v && v !== D.node(t.dataset.id).title) Ops.updateNode(t.dataset.id, {title: v}, `Переименовано в «${v}»`); },
  field: t => {
    const n = D.node(t.dataset.id); if (!n) return;
    let v = t.value; if (t.type === 'number') v = t.value === '' ? null : Number(v);
    if (t.dataset.k === 'deadline' && n.type === 'goal') {
      const current = n.deadline || null, next = v || null;
      if (current === next) return;
      const reasonInput = $('#goalDeadlineReason');
      const reason = reasonInput?.value.trim() || '';
      if (current && !reason) {
        toast('Чтобы перенести или снять срок, укажите причину', 'bad');
        t.value = current;
        reasonInput?.focus();
        return;
      }
      Ops.updateNode(n.id, {deadline:next, deadlineReason:reason});
      return;
    }
    if (n[t.dataset.k] !== v) Ops.updateNode(t.dataset.id, {[t.dataset.k]: v});
  },
  fieldNum: t => Ops.updateNode(t.dataset.id, {[t.dataset.k]: Number(t.value)}),
  fieldBool: t => Ops.updateNode(t.dataset.id, {[t.dataset.k]: t.checked}),
  tags: t => Ops.updateNode(t.dataset.id, {tags: t.value.split(',').map(x => x.trim().replace(/^#/, '')).filter(Boolean)}),
  schedN: t => { const n = D.node(t.dataset.id); Ops.updateNode(t.dataset.id, {schedule: {...n.schedule, n: clamp(+t.value || 1, 1, 7)}}); },
  eweight: t => { const e = D.s.edges.find(x => x.id === t.dataset.id); let v = Number(t.value); if (e.type === 'influences') v = clamp(round(v, 2), -1, 1); if (v === 0 && e.type === 'influences') return toast('Вес 0 — удалите связь вместо этого', 'bad'); Ops.updateEdge(e.id, {weight: v}); },
  etype: t => { const e = D.s.edges.find(x => x.id === t.dataset.id); const err = validateEdge(e.source, e.target, t.value, e.id); if (err) { toast(err, 'bad'); t.value = e.type; return; } Ops.updateEdge(e.id, {type: t.value, weight: t.value === 'influences' ? 0.6 : 1}); },
  ecomment: t => Ops.updateEdge(t.dataset.id, {comment: t.value}),
  metric: t => Ops.setMetric(t.dataset.id, App.day, t.value === '' ? '' : Number(t.value)),
  jText: t => { const d = t.dataset.d; Ops.setJournal(d, t.value, Views.today.pending[d] || {}); if (t.value.trim()) delete Views.today.pending[d]; },
  jType: t => Ch.jMeta(t.dataset.d, {type: t.value}),
  jTags: t => Ch.jMeta(t.dataset.d, {tags: t.value.split(',').map(x => x.trim().replace(/^#/, '')).filter(Boolean)}),
  jMeta: (d, patch) => { const e = D.s.journal[d]; if (e) Ops.setJournal(d, e.text, patch); else { Views.today.pending[d] = {...(Views.today.pending[d] || {}), ...patch}; toast('Сохранится вместе с текстом записи'); } },
  jFilter: t => { Views.journal.ftype = t.value; App.renderView(); },
  aiDays: t => { AI.days = +t.value; },
  aiFinance: t => { AI.includeFinance = !!t.checked; AI.renderBar(); },
  aiSrc: async t => { try { await AI.config({[t.dataset.k]: t.checked}); if (App.view === 'settings') App.renderView(); else AI.renderSuggestions(); } catch(e) { toast(e.message, 'bad'); } },
  kbUpload: async t => { const el = $('#kbInfo'); const meta = new URLSearchParams({sourceType: $('#kbSourceType')?.value || 'document', author: $('#kbAuthor')?.value || '', year: $('#kbYear')?.value || '', url: $('#kbUrl')?.value || '', notes: $('#kbNotes')?.value || '' });
    for (const f of t.files) { if (el) el.innerHTML = `Читаю и индексирую «${esc(f.name)}»… Для большой книги это может занять несколько минут.`;
      try { const r = await fetch('api/kb?name=' + encodeURIComponent(f.name) + '&' + meta.toString(), {method: 'POST', body: f}); const j = await r.json(); if (!r.ok) throw new Error(j.error); toast(`Добавлено как внешний источник: ${j.title} — ${j.chunks} фрагментов`); }
      catch(e) { toast(`${f.name}: ${e.message}`, 'bad'); } }
    t.value = ''; await AI.refresh(); App.renderView(); },
  aiModel: async t => { try { await AI.config({[t.dataset.k]: t.value}); App.renderView(); } catch(e) { toast(e.message, 'bad'); } },
  ftype: t => { t.checked ? Graph.filters.types.add(t.value) : Graph.filters.types.delete(t.value); Graph.applyView(); Graph.stats(); },
  fstatus: t => { t.checked ? Graph.filters.statuses.add(t.value) : Graph.filters.statuses.delete(t.value); Graph.applyView(); Graph.stats(); },
  fsphere: t => { Graph.filters.sphere = t.value; Graph.applyView(); Graph.fit(); Graph.stats(); },
  ftag: t => { Graph.filters.tag = t.value; Graph.applyView(); Graph.stats(); },
  farch: t => { Graph.filters.archived = t.checked; Graph.sync(); },
  graphSphere: t => { Graph.setScope('sphere', t.value); App.renderView(); },
  graphCrossLinks: t => { Graph.showCrossLinks = t.checked; D.s.settings.graphCrossLinks = t.checked; Store.save(); Graph.applyView(); Graph.positionExternalNodes(); Graph.fit(); App.renderView(); },
  depth: t => { D.s.settings.focusDepth = +t.value; Store.save(); Graph.applyView(); },
  treeClosed: t => { Views.tree.showClosed = t.checked; App.renderView(); },
  mCmp: t => { Views.metrics.cmp = t.value; App.renderView(); },
  assistantPromptText: t => {
    const prompt = D.s.settings.assistantPrompts.find(p => p.id === t.dataset.id);
    const text = t.value.trim();
    if (!prompt) return;
    if (!text) { toast('Текст заготовки не может быть пустым', 'bad'); App.renderView(); return; }
    if (prompt.text === text) return;
    Store.change('Изменён текст заготовки помощника', s => {
      const item = s.settings.assistantPrompts.find(p => p.id === t.dataset.id);
      if (item) item.text = text.slice(0, 500);
    });
    Chat.renderPrompts();
  },
  lifeMapMode: t => {
    const n=D.node(t.dataset.id), mode=t.value;
    if(!n||n.archived||!['sphere','skill','goal','element'].includes(n.type)||!['hidden','compact','priority'].includes(mode))return;
    Store.change('Настроена карта жизни',s=>{s.settings.lifeMapModes={...(s.settings.lifeMapModes||{}),[n.id]:mode};});
  },
  thoughtLibraryType: t => {
    const type = t.dataset.v;
    if (!Object.hasOwn(JOURNAL_TYPES, type)) return;
    const next = thoughtLibraryTypes();
    if (t.checked) next.add(type); else next.delete(type);
    if (!next.size) {
      t.checked = true;
      toast('Оставьте хотя бы одну категорию в разделе «Мои мысли».', 'bad');
      return;
    }
    const selected = Object.keys(JOURNAL_TYPES).filter(key => next.has(key));
    Store.change('Изменён состав раздела «Мои мысли»', s => {
      s.settings.thoughtLibraryTypes = selected;
    });
    if (App.view === 'reflection') {
      const visible = thoughtLibraryItems().sort((a,b)=>(b.t||0)-(a.t||0));
      if (!visible.some(item => item.id === Views.reflection.selected)) {
        Views.reflection.selected = visible[0]?.id || null;
        if (Views.reflection.screen === 'workspace') Views.reflection.screen = 'library';
      }
    }
    const count = $('#thoughtLibraryTypeCount');
    if (count) count.textContent = selected.length + ' категорий выбрано';
    if (App.view === 'reflection') App.renderView();
  },
  recordCategory: t=>{
    const x=D.s.inbox.find(x=>x.id===t.dataset.id);
    if(x&&recordType(x.type)!==t.value){
      Ops.saveInbox(x.text,x.id,{type:t.value});
      if(App.view==='reflection'){
        const visible=thoughtLibraryItems().sort((a,b)=>(b.t||0)-(a.t||0));
        if(!visible.some(item=>item.id===Views.reflection.selected)){
          Views.reflection.selected=visible[0]?.id||null;
          if(Views.reflection.screen==='workspace')Views.reflection.screen='library';
        }
        App.renderView();
      }
    }
  },
  language: t=>{const language=t.value==='en'?'en':'ru';if(language!==D.s.settings.language)Store.change('Язык интерфейса',s=>{s.settings.language=language;},{kind:'reset'});},
  uiFont: t=>{
    const key=uiFontKey(t.value);
    if(key!==D.s.settings.uiFont)Store.change('Шрифт интерфейса',s=>{s.settings.uiFont=key;},{kind:'reset'});
  },
  uiFontSize: t=>{
    const size=uiFontSize(Number(t.value));
    if(size!==D.s.settings.uiFontSize)Store.change('Размер шрифта интерфейса',s=>{s.settings.uiFontSize=size;},{kind:'reset'});
  },
  setting: t => Store.change('Настройки диагностики', s => { s.settings[t.dataset.k] = Number(t.value); }),
  importJson: t => { t.files[0] && IO.importJson(t.files[0]); t.value = ''; },
  importMd: t => { t.files[0] && IO.importMd(t.files[0]); t.value = ''; },
};

// Disable browser-stored form history for ordinary text-entry fields.
// Keep explicit datalist controls intact; they are application-provided choices.
const disableBrowserInputHistory = root => {
  const selector = 'input:not([type="hidden"]):not([type="checkbox"]):not([type="radio"]):not([type="file"]):not([type="submit"]):not([type="button"]):not([type="reset"]):not([type="password"]), textarea';
  const fields = [];
  if (root instanceof Element && root.matches(selector)) fields.push(root);
  if (root.querySelectorAll) fields.push(...root.querySelectorAll(selector));
  fields.forEach(field => {
    if (!field.hasAttribute('list')) field.setAttribute('autocomplete', 'off');
  });
};
disableBrowserInputHistory(document.body);
const inputHistoryObserver = new MutationObserver(records => {
  records.forEach(record => record.addedNodes.forEach(node => {
    if (node.nodeType === Node.ELEMENT_NODE) disableBrowserInputHistory(node);
  }));
});
inputHistoryObserver.observe(document.body, {childList:true, subtree:true});

document.addEventListener('pointerdown', e => {
  // Dismiss only when the press starts on the backdrop itself. A text-selection
  // drag that begins inside .dlg and ends outside it must not close the dialog.
  if (e.target.id === 'modal' && e.button === 0) UI.close();
});
document.addEventListener('click', e => {
  if (e.target.closest('[data-close]')) return UI.close();
  const t = e.target.closest('[data-act]'); if (!t) return;
  if (t.tagName === 'A') e.preventDefault();
  const f = Act[t.dataset.act]; if (f) f(t.dataset, t, e);
});
document.addEventListener('change', e => { const t = e.target.closest('[data-ch]'); if (t && Ch[t.dataset.ch]) Ch[t.dataset.ch](t, e); });
document.addEventListener('input', e => { const t = e.target; if (t.type === 'range' && t.dataset.ch === 'eweight') { const b = t.closest('label')?.querySelector('b'); if (b) b.textContent = (t.value > 0 ? '+' : '') + t.value; } if (t.type === 'range' && t.dataset.ch === 'fieldNum') { const b = t.closest('label')?.querySelector('b'); if (b) b.textContent = t.dataset.k === 'probability' ? Math.round(t.value*100) + '%' : t.value; } });
document.addEventListener('keydown', e => {
  if (typeof AuthGate !== 'undefined' && AuthGate.handleShortcut(e)) return;
  const typing = /INPUT|TEXTAREA|SELECT/.test(document.activeElement?.tagName);
  if ((e.ctrlKey || e.metaKey) && !e.shiftKey && !e.altKey &&
      (e.code === 'KeyB' || ['b','и'].includes(e.key.toLowerCase()))) {
    e.preventDefault();
    if (!e.repeat) return UI.quick();
    return;
  }
  if (e.key === 'Escape') { if ($('#modal').classList.contains('open')) return UI.close(); if (Graph.linkFrom) return Graph.endLink(); if (Graph.highlighted || Graph.focusId) { Graph.highlighted = null; Graph.focusId = null; Graph.applyView(); if (App.view === 'graph') App.renderView(); return; } if (typing) return document.activeElement.blur(); return App.select(null); }
  if (typing || (typeof HelpGraph!=='undefined' && HelpGraph.cy)) return;
  if (App.view === 'graph' && !e.ctrlKey && !e.metaKey && !e.altKey) {
    const selected = App.sel?.kind === 'node' ? D.node(App.sel.id) : null;
    if (e.key === 'Insert') {
      const parent = selected || D.node(Graph.scopeMode === 'node' ? Graph.activeRoot : Graph.activeSphere);
      if (parent && ['sphere','goal'].includes(parent.type)) {
        e.preventDefault();
        return Act.addChild({id:parent.id});
      }
    }
    if (e.key === 'Enter' && selected) {
      e.preventDefault(); return Act.graphAddSibling({id:selected.id});
    }
  }
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'z') { e.preventDefault(); return e.shiftKey ? Store.redo() : Store.undo(); }
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'y') { e.preventDefault(); return Store.redo(); }
  if (e.ctrlKey || e.metaKey || e.altKey) return;
  if (e.key === '/') { e.preventDefault(); return Chat.open(true); }
  if (/^[1-5]$/.test(e.key)) return App.setView(PRIMARY_VIEWS[+e.key - 1]);
  if (e.key.toLowerCase() === 'f' || e.key.toLowerCase() === 'а') return Act.focus();
  if ((e.key === 'Delete' || e.key === 'Backspace') && App.sel?.kind === 'node') return Act.archive({id: App.sel.id});
  if ((e.key === 'Delete' || e.key === 'Backspace') && App.sel?.kind === 'edge') return Act.delEdge({id: App.sel.id});
});
document.addEventListener('fullscreenchange', () => {
  const panel = $('#panel'), wrap = $('#graphWrap'), app = $('#app');
  if (document.fullscreenElement === wrap) {
    wrap.appendChild(panel);
  } else if (panel.parentElement === wrap) {
    app.insertBefore(panel, $('#chat'));
  }
  setTimeout(() => { Graph.resize(); if (App.sel) App.renderPanel(); }, 60);
});
window.addEventListener('resize', () => Graph.resize());
