'use strict';
/* ================= Справочники ================= */
const TYPES = {
  sphere:   {label:'Сфера жизни', short:'Сфера',    shape:'ellipse',         icon:'◎'},
  goal:     {label:'Цель',        short:'Цель',     shape:'round-rectangle', icon:'◆'},
  action:   {label:'Действие',    short:'Действие', shape:'rectangle',       icon:'☐'},
  habit:    {label:'Привычка',    short:'Привычка', shape:'round-hexagon',   icon:'↻'},
  skill:    {label:'Навык / качество', short:'Навык', shape:'round-diamond', icon:'✦'},
  metric:   {label:'Метрика',     short:'Метрика',  shape:'barrel',          icon:'∿'},
  barrier:  {label:'Барьер',      short:'Барьер',   shape:'round-triangle',  icon:'▲'},
  element:  {label:'Элемент', short:'Элемент', shape:'round-rectangle', icon:'◇'},
  resource: {label:'Ресурс',      short:'Ресурс',   shape:'round-pentagon',  icon:'⬟'},
};
const ELEMENT_NATURES = {entity:'Сущность',property:'Свойство',state:'Состояние',process:'Процесс',event:'Событие',intention:'Намерение',representation:'Представление'};
const EDGE_TYPES = {
  relates:    {label:'относится к', hint:'Смысловая связь без утверждения о влиянии, зависимости или расходе'},
  part:       {label:'часть',      hint:'подцель → цель, действие → цель, цель → сфера'},
  influences: {label:'влияет',     hint:'вес +: усиливает / приводит к; вес −: ослабляет'},
  requires:   {label:'требует',    hint:'A требует B: A нельзя начать, пока не готово B'},
  measures:   {label:'измеряет',   hint:'метрика → узел, по ней считается прогресс'},
  uses:       {label:'использует', hint:'узел → ресурс, вес = расход (ч/нед и т.п.)'},
};
const STATUSES = {idea:'Идея', active:'Активно', paused:'На паузе', done:'Достигнуто', dropped:'Отказался'};
const JOURNAL_TYPES = {entry:'запись', thought:'мысль', reflection:'рефлексия', goal:'цель', idea:'идея', error:'ошибка', insight:'инсайт', plan:'план', eval:'оценка', discovery:'что сегодня узнал нового', event:'событие', question:'вопрос'};
const DEFAULT_THOUGHT_LIBRARY_TYPES = Object.freeze(['reflection', 'thought', 'idea', 'insight']);
const RECORD_ICONS={entry:'journal',thought:'reflection',reflection:'reflection',goal:'goal',idea:'discovery',error:'barrier',insight:'quick',plan:'today',eval:'analytics',discovery:'growth',event:'events',question:'help'};
const recordType=t=>Object.hasOwn(JOURNAL_TYPES,t)?t:'entry';
const thoughtLibraryTypes = () => {
  const configured = D.s.settings?.thoughtLibraryTypes;
  const values = Array.isArray(configured) ? configured : DEFAULT_THOUGHT_LIBRARY_TYPES;
  return new Set(values.filter(type => Object.hasOwn(JOURNAL_TYPES, type)));
};
const thoughtLibraryItems = () => (D.s.inbox || []).filter(item => thoughtLibraryTypes().has(recordType(item.type)));
const recordDate=x=>x.date||iso(new Date(x.t));
// Origin, not node type: user-created journal records linked to skills stay visible.
const isSkillPractice=x=>x?.source==='Практика навыка'||String(x?.source||'').startsWith('Ответ внешнего ИИ · Практика навыка · ');
const generalDiscoveries=()=> (D.s.discoveries||[]).filter(x=>!isSkillPractice(x));
const recordOptions=(type='entry')=>Object.entries(JOURNAL_TYPES).map(([k,v])=>`<option value="${k}" ${recordType(type)===k?'selected':''}>${esc(v)}</option>`).join('');
const recordGlyph=(type,cls='lg-glyph')=>LGRIcons.glyph(RECORD_ICONS[recordType(type)],cls);
// Preserve stored colors; render legacy or custom red hues as orange.
const displaySphereColor=value=>{
  if(typeof value!=='string'||!/^#(?:[\da-f]{3}|[\da-f]{6})$/i.test(value))return '#8a8a90';
  let h=value.slice(1).toLowerCase();if(h.length===3)h=h.split('').map(c=>c+c).join('');
  const [r,g,b]=[0,2,4].map(i=>parseInt(h.slice(i,i+2),16));
  return r>g&&r>b&&Math.abs(g-b)<=(r-Math.min(g,b))*.25?'#c56a28':'#'+h;
};
const SPHERE_COLORS = ['#2f9e6b','#3b6ef5','#e8823a','#8b5cf6','#c56a28','#0ea5a4','#b7791f','#64748b'];
const WD = ['Пн','Вт','Ср','Чт','Пт','Сб','Вс'];
const MONTHS = ['января','февраля','марта','апреля','мая','июня','июля','августа','сентября','октября','ноября','декабря'];
const STORE_KEY = 'lifegraph.proto.v1';
const DEFAULT_ASSISTANT_PROMPTS = [
  'Покажи слабые места',
  'Проанализируй вес узла работа и предложи перераспределение',
  'Добавь цель повысить выносливость',
  'Свяжи навык бег с целью выносливости',
  'Что на сегодня?',
  'Прогноз по целям',
  'Сон 7,5'
];

/* ================= Утилиты ================= */
const $ = (s, r=document) => r.querySelector(s);
const $$ = (s, r=document) => [...r.querySelectorAll(s)];
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
let _uidc = 0;
const uid = (p='n') => p + '_' + Date.now().toString(36).slice(-5) + (_uidc++).toString(36) + Math.random().toString(36).slice(2,5);
const clamp = (x,a,b) => Math.max(a, Math.min(b, x));
const round = (x, d=1) => Math.round(x * 10**d) / 10**d;
const pad = n => String(n).padStart(2,'0');
const iso = d => `${d.getFullYear()}-${pad(d.getMonth()+1)}-${pad(d.getDate())}`;
const parseISO = s => { const [y,m,d] = s.split('-').map(Number); return new Date(y, m-1, d); };
const todayISO = () => iso(new Date());
const addDays = (s, n) => { const d = parseISO(s); d.setDate(d.getDate()+n); return iso(d); };
const diffDays = (a, b) => Math.round((parseISO(b) - parseISO(a)) / 864e5);
const weekday = s => { const w = parseISO(s).getDay(); return w === 0 ? 7 : w; }; // 1=Пн..7=Вс
const fmtDate = s => { if(!s) return '—'; const d = parseISO(s); return `${d.getDate()} ${MONTHS[d.getMonth()]}`; };
const fmtDateY = s => { if(!s) return '—'; const d = parseISO(s); return `${d.getDate()} ${MONTHS[d.getMonth()]} ${d.getFullYear()}`; };
const fmtTime = t => { const d = new Date(t); return `${pad(d.getDate())}.${pad(d.getMonth()+1)} ${pad(d.getHours())}:${pad(d.getMinutes())}`; };
const norm = s => String(s||'').toLowerCase().replace(/ё/g,'е').replace(/[^a-zа-я0-9\s]/g,' ').replace(/\s+/g,' ').trim();
function mulberry32(a){ return function(){ a |= 0; a = a + 0x6D2B79F5 | 0; let t = Math.imul(a ^ a >>> 15, 1 | a); t = t + Math.imul(t ^ t >>> 7, 61 | t) ^ t; return ((t ^ t >>> 14) >>> 0) / 4294967296; }; }

/* ================= Хранилище, отмена, журнал изменений ================= */
const Store = {
  state: null, rev: 0, undoStack: [], redoStack: [], listeners: [], persistOk: true, memoryOnly: false,
  server: false,
  async load(){
    if (await Server.detect()) {             // режим с сервером: данные в базе SQLite
      this.state = migrate(await Server.loadState()); this.server = true; return;
    }
    try { const s = localStorage.getItem(STORE_KEY); if (s) { this.state = migrate(JSON.parse(s)); return; } }
    catch(e){ this.persistOk = false; }
    this.state = makeDemo();
    this.save();
  },
  save(){
    if (this.memoryOnly) return;
    if (this.server) return Server.schedule();
    try { localStorage.setItem(STORE_KEY, JSON.stringify(this.state)); this.persistOk = true; }
    catch(e){ this.persistOk = false; }
  },
  on(fn){ this.listeners.push(fn); },
  emit(kind){ this.listeners.forEach(f => f(kind)); },
  checkpoint(label){
    this.undoStack.push({label, snap: JSON.stringify(this.state)});
    if (this.undoStack.length > 60) this.undoStack.shift();
    this.redoStack = [];
  },
  /** Любое изменение данных проходит через change(): снимок для отмены + запись в журнал */
  change(label, fn, opts={}){
    this.checkpoint(label);
    const r = fn(this.state);
    this.state.log.unshift({t: Date.now(), label, ids: opts.ids || [], origin: opts.origin || this.originOverride || 'user'});
    if (this.state.log.length > 400) this.state.log.length = 400;
    this.commit(opts.kind || 'data');
    return r;
  },
  commit(kind='data'){ this.rev++; Analytics.invalidate(); this.save(); this.emit(kind); },
  undo(){
    const u = this.undoStack.pop(); if (!u) return toast('Нечего отменять');
    this.redoStack.push({label:u.label, snap: JSON.stringify(this.state)});
    this.state = JSON.parse(u.snap); this.commit('reset'); toast('Отменено: ' + u.label);
  },
  redo(){
    const r = this.redoStack.pop(); if (!r) return toast('Нечего повторять');
    this.undoStack.push({label:r.label, snap: JSON.stringify(this.state)});
    this.state = JSON.parse(r.snap); this.commit('reset'); toast('Повторено: ' + r.label);
  },
  replace(state, label){ this.checkpoint(label); this.state = migrate(state); this.state.log.unshift({t:Date.now(), label, ids:[]}); this.commit('reset'); }
};

// Whitelisted local fonts: no external font downloads, no CSS from imported data.
const UI_FONTS=Object.freeze({
  system:{label:'Системный (по умолчанию)',family:'system-ui,-apple-system,"Segoe UI",Roboto,"Helvetica Neue",Arial,sans-serif'},
  segoe:{label:'Segoe UI',family:'"Segoe UI",Arial,sans-serif'},
  arial:{label:'Arial',family:'Arial,sans-serif'},
  tahoma:{label:'Tahoma',family:'Tahoma,Arial,sans-serif'},
  verdana:{label:'Verdana',family:'Verdana,Arial,sans-serif'},
  calibri:{label:'Calibri',family:'Calibri,"Segoe UI",Arial,sans-serif'},
  roboto:{label:'Roboto',family:'Roboto,"Segoe UI",Arial,sans-serif'},
  inter:{label:'Inter',family:'Inter,"Segoe UI",Arial,sans-serif'},
  georgia:{label:'Georgia',family:'Georgia,"Times New Roman",serif'},
  times:{label:'Times New Roman',family:'"Times New Roman",Georgia,serif'}
});
const uiFontKey=v=>typeof v==='string'&&Object.hasOwn(UI_FONTS,v)?v:'system';
const uiFontSize=v=>typeof v==='number'&&Number.isInteger(v)&&v>=12&&v<=18?v:14;
const uiFontFamily=s=>UI_FONTS[uiFontKey(s?.uiFont)].family;

function migrate(s){
  s.version = s.version || 1;
  s.nodes = s.nodes || []; s.edges = s.edges || [];
  s.checks = s.checks || {}; s.metricValues = s.metricValues || {}; s.journal = s.journal || {};
  s.log = s.log || []; s.reviews = s.reviews || {};
  s.settings = Object.assign({theme:'light', uiFont:'system', uiFontSize:14, language:'ru', wipLimit:7, abandonDays:14, imbalancePp:15, bottleneckShare:30, focusDepth:1}, s.settings || {});
  s.settings.thoughtLibraryTypes = Array.isArray(s.settings.thoughtLibraryTypes)
    ? [...new Set(s.settings.thoughtLibraryTypes.filter(type => Object.hasOwn(JOURNAL_TYPES, type)))]
    : [...DEFAULT_THOUGHT_LIBRARY_TYPES];
  s.settings.language = s.settings.language === 'en' ? 'en' : 'ru';
  s.settings.overviewItems = s.settings.overviewItems && typeof s.settings.overviewItems === 'object' && !Array.isArray(s.settings.overviewItems) ? s.settings.overviewItems : {};
  s.settings.uiFont=uiFontKey(s.settings.uiFont);
  s.settings.uiFontSize=uiFontSize(s.settings.uiFontSize);
  if (!Array.isArray(s.settings.assistantPrompts)) {
    s.settings.assistantPrompts = DEFAULT_ASSISTANT_PROMPTS.map((text, i) => ({id:'assistant-' + (i + 1), text}));
  } else {
    s.settings.assistantPrompts = s.settings.assistantPrompts
      .filter(p => p && typeof p.text === 'string')
      .map((p, i) => ({id: typeof p.id === 'string' && p.id ? p.id : 'assistant-' + (i + 1), text: p.text.trim().slice(0, 500)}))
      .filter(p => p.text);
  }
  const nodeIds = new Set(s.nodes.map(n => n.id));
  for (const e of Object.values(s.journal)) {
    if (Array.isArray(e.nodeIds)) e.nodeIds = [...new Set(e.nodeIds.filter(id => nodeIds.has(id)))].sort();
    else delete e.nodeIds;
  }
  s.discoveries = Array.isArray(s.discoveries) ? s.discoveries : [];
  s.inbox = Array.isArray(s.inbox) ? s.inbox : [];
  s.thoughtBranches = Array.isArray(s.thoughtBranches) ? s.thoughtBranches : [];
  s.thoughtEvents = Array.isArray(s.thoughtEvents) ? s.thoughtEvents : [];
  s.thoughtFields = Array.isArray(s.thoughtFields) ? s.thoughtFields.filter(field =>
    field && typeof field.id === 'string' && typeof field.title === 'string'
  ) : [];
  const thoughtFieldIds = new Set(s.thoughtFields.map(field => field.id));
  const thoughtIds = new Set(s.inbox.map(item => item.id));
  const memberships = [];
  const membershipKeys = new Set();
  const addMembership = (thoughtId, fieldId) => {
    if (typeof thoughtId !== 'string' || !thoughtIds.has(thoughtId) ||
        typeof fieldId !== 'string' || !thoughtFieldIds.has(fieldId)) return;
    const key = JSON.stringify([thoughtId, fieldId]);
    if (membershipKeys.has(key)) return;
    membershipKeys.add(key);
    memberships.push({thoughtId, fieldId});
  };
  if (Array.isArray(s.thoughtFieldMemberships)) {
    for (const membership of s.thoughtFieldMemberships) {
      if (membership && typeof membership === 'object') {
        addMembership(membership.thoughtId, membership.fieldId);
      }
    }
  }
  // Migrate old single-PM state from core v2 / existing local browser caches.
  for (const item of s.inbox) {
    if (Array.isArray(item.thoughtFieldIds)) {
      for (const fieldId of item.thoughtFieldIds) addMembership(item.id, fieldId);
    } else if (item.thoughtFieldId != null) {
      addMembership(item.id, item.thoughtFieldId);
    }
    delete item.thoughtFieldId;
    delete item.thoughtFieldIds;
  }
  s.thoughtFieldMemberships = memberships;
  s.thoughtLinks = Array.isArray(s.thoughtLinks) ? s.thoughtLinks.filter(link =>
    link && thoughtIds.has(link.sourceThoughtId) && thoughtIds.has(link.targetThoughtId) &&
    link.sourceThoughtId !== link.targetThoughtId
  ) : [];
  for(const item of s.inbox){if(Array.isArray(item.nodeIds))item.nodeIds=[...new Set(item.nodeIds.filter(id=>nodeIds.has(id)))].sort();}
  for (const item of s.discoveries) item.nodeIds = [...new Set((item.nodeIds || []).filter(id => nodeIds.has(id)))].sort();
  s.views = s.views || [];
  return s;
}

/* ================= Доступ к данным ================= */
const D = {
  get s(){ return Store.state; },
  _ix: null, _ixState: null, _ixRev: -1,
  ix(){
    if (this._ixState === Store.state && this._ixRev === Store.rev && this._ix) return this._ix;
    const node = new Map(), out = new Map(), inc = new Map(), live = [];
    for (const n of this.s.nodes) node.set(n.id, n);
    for (const e of this.s.edges) {
      const a = node.get(e.source), b = node.get(e.target);
      if (!a || !b || a.archived || b.archived) continue;
      live.push(e);
      if (!out.has(e.source)) out.set(e.source, []); out.get(e.source).push(e);
      if (!inc.has(e.target)) inc.set(e.target, []); inc.get(e.target).push(e);
    }
    this._ix = {node, out, inc, live}; this._ixState = Store.state; this._ixRev = Store.rev;
    return this._ix;
  },
  node(id){ return this.ix().node.get(id) || this.s.nodes.find(n => n.id === id); },
  nodes(type, all=false){ return this.s.nodes.filter(n => (all || !n.archived) && (!type || n.type === type)); },
  edges(){ return this.ix().live; },
  out(id, type){ const l = this.ix().out.get(id) || []; return type ? l.filter(e => e.type === type) : l; },
  inc(id, type){ const l = this.ix().inc.get(id) || []; return type ? l.filter(e => e.type === type) : l; },
  parent(id){ const e = this.out(id, 'part')[0]; return e ? this.node(e.target) : null; },
  children(id){ return this.inc(id, 'part').map(e => this.node(e.source)); },
  sphereOf(id, seen = new Set()){
    if (seen.has(id)) return null; seen.add(id);
    const n = this.node(id); if (!n) return null;
    if (n.type === 'sphere') return n;
    const p = this.parent(id); if (p) { const s = this.sphereOf(p.id, seen); if (s) return s; }
    for (const e of this.out(id)) { if (e.type === 'part') continue; if (e.type==='influences' && e.weight < 0) continue; const s = this.sphereOf(e.target, seen); if (s) return s; }
    return null;
  },
  color(id){ const s = this.sphereOf(id); return displaySphereColor(s?.color); },
  check(date, id){ return this.s.checks[date + '|' + id]; },
  metricVal(mid, date){ const m = this.s.metricValues[mid]; return m ? m[date] : undefined; },
  isScheduled(h, date){
    if (h.type !== 'habit' || h.archived || h.status === 'paused' || h.status === 'dropped') return false;
    if (h.start && date < h.start) return false;
    const sc = h.schedule || {mode:'days', days:[1,2,3,4,5,6,7]};
    return sc.mode === 'perWeek' ? true : sc.days.includes(weekday(date));
  },
  allTags(){ const t = new Set(); this.nodes().forEach(n => (n.tags||[]).forEach(x => t.add(x))); return [...t].sort(); },
  findByTitle(q, type){
    const nq = norm(q); if (!nq) return [];
    const qt = nq.split(' ').filter(w => w.length > 1);
    const stem = w => w.length > 5 ? w.slice(0, w.length - 2) : w.length > 3 ? w.slice(0, w.length-1) : w;
    const res = [];
    for (const n of this.nodes(type)) {
      const nt = norm(n.title); const tw = nt.split(' ');
      let score = 0;
      if (nt === nq) score = 100;
      else if (nq.length >= 4 && nt.includes(nq)) score = 60;
      else { let hit = 0; for (const w of qt) { const sw = stem(w); if (tw.some(x => x === w || stem(x) === sw || (sw.length >= 4 && x.startsWith(sw)))) hit++; } if (hit) score = 40 * hit / qt.length + 10 * hit / Math.max(tw.length, 1); }
      if (score >= 20) res.push({n, score});
    }
    return res.sort((a,b) => b.score - a.score);
  }
};

function makeNode(type, title, extra={}){
  const now = Date.now();
  const n = {id: uid(type.slice(0,2)), type, title: title || 'Без названия', desc:'', tags:[], importance:3, status:'active', created: now, updated: now, ...extra};
  if (type === 'element') { delete n.status; delete n.importance; }
  if (type === 'sphere') { n.color = n.color || SPHERE_COLORS[D.nodes('sphere', true).length % SPHERE_COLORS.length]; n.share = n.share ?? 25; delete n.status; }
  if (type === 'habit') n.schedule = n.schedule || {mode:'days', days:[1,2,3,4,5,6,7]};
  if (type === 'metric') Object.assign(n, {unit:'', kind:'number', agg:'avg', better:'up', daily:true}, extra);
  if (type === 'skill') { n.level = n.level ?? 2; n.targetLevel = n.targetLevel ?? 4; }
  return n;
}

/** Проверка допустимости связи. Возвращает текст ошибки или null */
function validateEdge(s, t, type, ignoreId){
  const a = D.node(s), b = D.node(t);
  if (!a || !b) return 'Узел не найден';
  if (s === t) return 'Нельзя связать узел с самим собой';
  if (D.edges().some(e => e.id !== ignoreId && e.source === s && e.target === t && e.type === type)) return 'Такая связь уже есть';
  if (type === 'part') {
    if (!['goal','sphere'].includes(b.type)) return '«Часть» может вести только к цели или сфере';
    if (a.type === 'sphere') return 'Сфера не может быть частью другого узла';
    if (a.type === 'metric' || a.type === 'resource') return 'Метрика и ресурс не входят в иерархию — используйте «измеряет» / «использует»';
    if (reach(t, s, 'part')) return 'Получится цикл в иерархии';
  }
  if (type === 'requires' && reach(t, s, 'requires')) return 'Получится цикл зависимостей';
  if (type === 'measures' && a.type !== 'metric') return '«Измеряет» начинается с метрики';
  if (type === 'uses' && b.type !== 'resource') return '«Использует» ведёт к ресурсу';
  if (type === 'influences' && b.type === 'sphere') return 'Для сферы используйте связь «часть»';
  return null;
}
function reach(from, to, type){ const st = [from], seen = new Set(); while (st.length) { const x = st.pop(); if (x === to) return true; if (seen.has(x)) continue; seen.add(x); D.out(x, type).forEach(e => st.push(e.target)); } return false; }

/* Операции изменения (всегда через Store.change) */
const Ops = {
  addNode(type, title, extra={}, link=null, origin='user'){
    let node;
    Store.change(`Создан узел «${title}»`, s => {
      node = makeNode(type, title, extra); s.nodes.push(node);
      if (link) { const err = validateEdge(link.source || node.id, link.target || node.id, link.type); if (!err) s.edges.push({id:uid('e'), source: link.source || node.id, target: link.target || node.id, type: link.type, weight: link.weight ?? (link.type==='influences'?0.6:1), origin}); }
    }, {ids:[], origin});
    D.s.log[0].ids = [node.id, link?.target, link?.source].filter(Boolean);
    return node;
  },
  updateNode(id, patch, label){
    const n = D.node(id); if (!n) return;
    const changes = {...patch};
    if (n.type === 'goal' && Object.hasOwn(changes, 'deadline')) {
      const requested = changes.deadline === '' ? null : changes.deadline;
      const oldDeadline = n.deadline || null;
      const reason = typeof changes.deadlineReason === 'string' ? changes.deadlineReason.trim().slice(0, 4000) : '';
      delete changes.deadlineReason;
      if (requested !== null && (typeof requested !== 'string' || !/^\d{4}-\d{2}-\d{2}$/.test(requested) || iso(parseISO(requested)) !== requested)) {
        toast('Укажите корректную дату срока', 'bad');
        return;
      }
      if (requested !== oldDeadline) {
        if (oldDeadline && !reason) {
          toast('Чтобы перенести или снять срок, укажите причину', 'bad');
          return;
        }
        const changedAt = Date.now();
        const historyEntry = {id:uid('dlh'), changedAt, changedOn:todayISO(), from:oldDeadline, to:requested};
        if (reason) historyEntry.reason = reason;
        const historyLabel = oldDeadline
          ? (requested ? `Перенесён срок цели «${n.title}»` : `Снят срок цели «${n.title}»`)
          : `Установлен срок цели «${n.title}»`;
        Store.change(label || historyLabel, s => {
          const x = s.nodes.find(q => q.id === id);
          Object.assign(x, changes, {deadline:requested, updated:changedAt});
          x.deadlineHistory = [...(x.deadlineHistory || []), historyEntry];
        }, {ids:[id], kind:'node'});
        return;
      }
      if (!Object.keys(changes).length) return;
    }
    Store.change(label || `Изменён узел «${n.title}»`, s => { const x = s.nodes.find(q => q.id === id); Object.assign(x, changes, {updated: Date.now()}); }, {ids:[id], kind: 'node'});
  },
  recordSemanticChange(id, {date, after, reason='', journalDate=''}){
    const n = D.node(id);
    if (!n || n.archived) return false;
    const before = n.desc || '';
    if (typeof after !== 'string' || after.length > 20000 || before.length > 20000 || typeof reason !== 'string' || reason.length > 4000) return false;
    if (!/^\d{4}-\d{2}-\d{2}$/.test(date) || iso(parseISO(date)) !== date || date > todayISO()) return false;
    if (before.trim() === after.trim() || !after.trim()) return false;
    const entry = journalDate ? D.s.journal[journalDate] : null;
    if (journalDate && (!entry || !(entry.nodeIds || []).includes(id))) return false;
    const t = Date.now();
    const change = {id:uid('rev'), date, t, before, after:after.trim(), reason:reason.trim()};
    if (entry) change.source = {date:journalDate, text:entry.text};
    Store.change(`Зафиксировано смысловое изменение «${n.title}»`, s => {
      const current = s.nodes.find(x => x.id === id);
      current.semanticHistory = [...(current.semanticHistory || []), change];
      current.desc = change.after;
      current.updated = t;
    }, {ids:[id], kind:'node'});
    return true;
  },
  archive(id){ const n = D.node(id); if (!n) return; Store.change(`В архив: «${n.title}»`, s => { s.nodes.find(q => q.id===id).archived = true; }, {ids:[id]}); },
  restore(id){ const n = D.node(id); Store.change(`Восстановлен «${n.title}»`, s => { s.nodes.find(q => q.id===id).archived = false; }, {ids:[id]}); },
  purge(id){ const n = D.node(id); Store.change(`Удалён навсегда «${n.title}»`, s => { s.nodes = s.nodes.filter(q => q.id !== id); s.edges = s.edges.filter(e => e.source !== id && e.target !== id); for (const entry of Object.values(s.journal)) if (entry.nodeIds) entry.nodeIds = entry.nodeIds.filter(x => x !== id); for (const item of [...(s.discoveries || []),...(s.inbox||[])]) if(item.nodeIds) item.nodeIds = item.nodeIds.filter(x => x !== id); }, {ids:[id]}); },
  addEdge(source, target, type, weight, origin='user'){
    const err = validateEdge(source, target, type); if (err) { toast(err, 'bad'); return null; }
    let edge;
    Store.change(`Связь «${D.node(source).title}» —${EDGE_TYPES[type].label}→ «${D.node(target).title}»`, s => {
      if (type === 'part') s.edges = s.edges.filter(e => !(e.source === source && e.type === 'part')); // один родитель
      edge = {id: uid('e'), source, target, type, weight: type === 'relates' ? 1 : (weight ?? (type === 'influences' ? 0.6 : 1)), origin}; s.edges.push(edge);
    }, {ids:[source, target], origin});
    return edge;
  },
  updateEdge(id, patch){ Store.change('Изменена связь', s => Object.assign(s.edges.find(e => e.id === id), patch), {kind:'edge'}); },
  removeEdge(id){ const e = D.s.edges.find(x => x.id === id); if (!e) return; Store.change(`Удалена связь «${D.node(e.source)?.title}» → «${D.node(e.target)?.title}»`, s => { s.edges = s.edges.filter(x => x.id !== id); }); },
  setCheck(date, id, result){
    const n = D.node(id); const key = date + '|' + id;
    Store.change(result ? `Отметка «${n.title}»: ${({done:'сделано',partial:'частично',skip:'пропущено'})[result]}` : `Снята отметка «${n.title}»`, s => {
      if (result) s.checks[key] = {result, t: Date.now()}; else delete s.checks[key];
      if (n.type === 'action') { const x = s.nodes.find(q => q.id === id); if (result === 'done') { x.status = 'done'; x.doneDate = date; } else if (x.status === 'done') { x.status = 'active'; delete x.doneDate; } }
    }, {ids:[id], kind:'check'});
  },
  setMetric(mid, date, value){
    const m = D.node(mid);
    Store.change(`Метрика «${m.title}» за ${fmtDate(date)}`, s => { s.metricValues[mid] = s.metricValues[mid] || {}; if (value === '' || value === null || isNaN(value)) delete s.metricValues[mid][date]; else s.metricValues[mid][date] = Number(value); }, {ids:[mid], kind:'metric'});
  },
  setJournal(date, text, extra={}){ Store.change(`Запись дня ${fmtDate(date)}`, s => {
      if (!text.trim()) { delete s.journal[date]; return; }
      const e = {...(s.journal[date] || {}), text, t: Date.now(), ...extra};
      if (!e.type || e.type === 'entry') delete e.type; if (!e.tags || !e.tags.length) delete e.tags;
      s.journal[date] = e; }, {kind:'journal'}); },
  saveInbox(text, id=null, extra={}){
    if (typeof text !== 'string' || !text.trim() || text.length > 20000) return false;
    const old = id ? D.s.inbox.find(x=>x.id===id) : null;
    if(id && !old) return false;
    const t = old?.t || Date.now();
    const date=old?recordDate(old):(extra.date||todayISO());
    if(!/^\d{4}-\d{2}-\d{2}$/.test(date)||iso(parseISO(date))!==date||date>todayISO())return false;
    const type=recordType(extra.type??old?.type);
    const ids=[...new Set((extra.nodeIds??old?.nodeIds??[]).filter(nid=>D.node(nid)))].sort();
    const thoughtFieldId = Object.hasOwn(extra, 'thoughtFieldId')
      ? extra.thoughtFieldId
      : (old?.thoughtFieldId ?? null);
    const item = {
      id:id || uid('inbox'), text:text.trim(), t, updated:Math.max(t, Date.now()),
      date,type,nodeIds:ids,thoughtFieldId
    };
    Store.change(old?'Уточнена входящая запись':'Добавлена входящая запись', s=>{
      if(old) s.inbox = s.inbox.map(x=>x.id===id?item:x); else s.inbox.push(item);
    }, {kind:'inbox',ids:[...new Set([...(old?.nodeIds||[]),...ids])]});
    return item;
  },
  // A thought is still a dated record; its graph representation is an independent element.
  thoughtElement(id){ return D.s.nodes.find(n=>n.sourceRecordId===id); },
  convertThought(id){
    const item=D.s.inbox.find(x=>x.id===id);
    if(!item||!item.text.trim())return null;
    const existing=this.thoughtElement(id);
    if(existing)return {node:existing,created:false};
    const normalized=item.text.trim().replace(/\s+/g,' ');
    const chars=Array.from(normalized);
    const title=chars.length>100?chars.slice(0,99).join('').trimEnd()+'…':normalized;
    const candidate='thought_'+item.id;
    const extra={desc:item.text,sourceRecordId:item.id};
    if(candidate.length<=64&&!D.node(candidate))extra.id=candidate;
    const node=makeNode('element',title,extra);
    const ids=[...new Set([...(item.nodeIds||[]),node.id])].sort();
    Store.change('Мысль преобразована в элемент «'+title+'»',s=>{
      s.nodes.push(node);
      s.inbox=s.inbox.map(x=>x.id===id?{...x,nodeIds:ids,updated:Math.max(x.updated||0,x.t||0,Date.now())}:x);
    },{kind:'node',ids:[node.id,...(item.nodeIds||[])]});
    return {node,created:true};
  },
  removeInbox(id){
    if(!D.s.inbox.some(x=>x.id===id)) return;
    Store.change('Удалена запись', s=>{
      s.inbox=s.inbox.filter(x=>x.id!==id);
      const branchIds=new Set((s.thoughtBranches||[]).filter(b=>b.thoughtId===id).map(b=>b.id));
      s.thoughtEvents=(s.thoughtEvents||[]).filter(e=>e.thoughtId!==id&&!branchIds.has(e.branchId));
      s.thoughtLinks=(s.thoughtLinks||[]).filter(link=>link.sourceThoughtId!==id&&link.targetThoughtId!==id);
      s.thoughtBranches=(s.thoughtBranches||[]).filter(b=>b.thoughtId!==id);
    }, {kind:'inbox',ids:D.s.inbox.find(x=>x.id===id)?.nodeIds||[]});
  },
  saveDiscovery({id=null, date, text, source='', application='', nodeIds=[]}){
    if (!/^\d{4}-\d{2}-\d{2}$/.test(date) || iso(parseISO(date)) !== date || date > todayISO()) return false;
    if (typeof text !== 'string' || !text.trim() || text.length > 20000 || typeof source !== 'string' || source.length > 2000 || typeof application !== 'string' || application.length > 4000) return false;
    const old = id ? D.s.discoveries.find(x => x.id === id) : null;
    if (id && !old) return false;
    const ids = [...new Set(nodeIds.filter(nid => D.node(nid)))].sort();
    const t = Date.now();
    const item = {id:id || uid('disc'), date, text:text.trim(), source:source.trim(), application:application.trim(), t:old?.t || t, updated:Math.max(t, old?.t || t), nodeIds:ids};
    Store.change(old ? 'Уточнено открытие дня' : 'Записано открытие дня', s => {
      if (old) s.discoveries = s.discoveries.map(x => x.id === id ? item : x);
      else s.discoveries.push(item);
    }, {ids:[...new Set([...(old?.nodeIds || []), ...ids])], kind:'discovery'});
    return item;
  },
  removeDiscovery(id){
    const item = D.s.discoveries.find(x => x.id === id); if (!item) return;
    Store.change('Удалено открытие дня', s => { s.discoveries = s.discoveries.filter(x => x.id !== id); }, {ids:item.nodeIds, kind:'discovery'});
  },
  setJournalNodes(date, ids){
    const entry = D.s.journal[date]; if (!entry) return;
    const next = [...new Set(ids.filter(id => D.node(id)))].sort();
    const old = [...(entry.nodeIds || [])].sort();
    if (JSON.stringify(old) === JSON.stringify(next)) return;
    Store.change(`Уточнены связанные элементы записи ${fmtDate(date)}`, s => {
      s.journal[date].nodeIds = next;
    }, {kind:'journal', ids:[...new Set([...old, ...next])]});
  },
};

/* ================= Демо-данные ================= */
function makeDemo(){
  const s = migrate({nodes:[], edges:[], checks:{}, metricValues:{}, journal:{}, log:[], settings:{}});
  const prev = Store.state; Store.state = s; // makeNode обращается к D
  const T = todayISO(); const rnd = mulberry32(42);
  const N = (type, title, extra={}) => { const n = makeNode(type, title, extra); n.created = Date.now() - 80*864e5; s.nodes.push(n); return n.id; };
  const E = (a, b, type, weight) => s.edges.push({id: uid('e'), source:a, target:b, type, weight: weight ?? (type==='influences'?0.6:1), origin:'user'});

  const health = N('sphere','Здоровье',{color:SPHERE_COLORS[0], share:30, desc:'Сон, движение, питание'});
  const work   = N('sphere','Работа',{color:SPHERE_COLORS[1], share:35, desc:'Профессиональные цели'});
  const family = N('sphere','Семья',{color:SPHERE_COLORS[2], share:20});
  const growth = N('sphere','Развитие',{color:SPHERE_COLORS[3], share:15, desc:'Чтение, языки, мышление'});

  // Здоровье
  const g10k = N('goal','Пробежать 10 км без остановки',{importance:5, criterion:'10 км в одной пробежке без шага', deadline: addDays(T, 150), startValue:3, targetValue:10, tags:['бег']});
  const g5k  = N('goal','Выйти на 5 км',{importance:4, criterion:'3 пробежки по 5 км за неделю', deadline: addDays(T, 20), startValue:3, targetValue:5, tags:['бег']});
  const gSleep = N('goal','Спать в среднем 7,5 часа',{importance:4, deadline: addDays(T, 60), startValue:6.4, targetValue:7.5});
  const hRun = N('habit','Пробежка',{importance:4, schedule:{mode:'days', days:[1,3,6]}, tags:['бег'], minutes:40});
  const hBed = N('habit','Отбой до 23:00',{importance:3, schedule:{mode:'days', days:[1,2,3,4,5,6,7]}});
  const aShoes = N('action','Купить беговые кроссовки',{status:'done', doneDate: addDays(T,-60), importance:3});
  const aCoach = N('action','Записаться к тренеру на разбор техники',{due: addDays(T, 3), importance:3});
  const sEnd = N('skill','Выносливость',{level:2, targetLevel:4, subtype:'качество'});
  const bMorning = N('barrier','Нет времени утром',{probability:0.6, countermeasure:'', importance:3});
  const bLate = N('barrier','Поздний отход ко сну',{probability:0.7, countermeasure:'Будильник «пора спать» в 22:30', importance:3});
  E(g10k, health, 'part'); E(g5k, g10k, 'part', 0.4); E(gSleep, health, 'part');
  E(hRun, g5k, 'part'); E(aShoes, g10k, 'part', 0.1); E(aCoach, g10k, 'part', 0.2); E(hBed, gSleep, 'part');
  E(hRun, sEnd, 'influences', 0.8); E(sEnd, g10k, 'influences', 0.9); E(gSleep, sEnd, 'influences', 0.3);
  E(bMorning, hRun, 'influences', -0.6); E(bLate, gSleep, 'influences', -0.7); E(bLate, hBed, 'influences', -0.5);

  // Работа
  const gNC = N('goal','Запустить электронный учёт несоответствий',{importance:5, criterion:'Все несоответствия цеха регистрируются в системе, отчёт формируется автоматически', deadline: addDays(T, 90), tags:['ОТК']});
  const gNC1 = N('goal','Описать процесс регистрации несоответствий',{importance:4, deadline: addDays(T, 14), tags:['ОТК']});
  const gNC2 = N('goal','Пилот на одном участке',{importance:4, deadline: addDays(T, 45), status:'idea', tags:['ОТК']});
  const aMap = N('action','Нарисовать схему текущего процесса',{status:'done', doneDate: addDays(T,-9)});
  const aForms = N('action','Собрать формы актов и журналов',{due: addDays(T,-2)});
  const aMeet = N('action','Согласовать поля карточки с технологами',{due: addDays(T, 5)});
  const gCert = N('goal','Пройти аттестацию НК II уровня',{importance:4, deadline: addDays(T, 120), tags:['ОТК']});
  const sLead = N('skill','Делегирование',{level:2, targetLevel:4});
  const sSys = N('skill','Системное мышление',{level:3, targetLevel:4});
  const rTime = N('resource','Свободное время',{kind:'время', capacity:10, unit:'ч/нед'});
  const bMeet = N('barrier','Много оперативных совещаний',{probability:0.8, countermeasure:''});
  E(gNC, work, 'part'); E(gNC1, gNC, 'part', 0.3); E(gNC2, gNC, 'part', 0.7); E(gCert, work, 'part');
  E(aMap, gNC1, 'part'); E(aForms, gNC1, 'part'); E(aMeet, gNC1, 'part');
  const hDeep = N('habit','Час глубокой работы без совещаний',{schedule:{mode:'days', days:[1,2,3,4,5]}, importance:4, minutes:60, tags:['ОТК']});
  E(hDeep, gNC, 'part', 0.4); E(hDeep, sLead, 'influences', 0.3); E(bMeet, hDeep, 'influences', -0.6);
  E(gNC2, gNC1, 'requires'); E(sLead, gNC, 'influences', 0.5); E(sSys, gNC, 'influences', 0.4); E(bMeet, gNC, 'influences', -0.5);
  E(gNC, rTime, 'uses', 3); E(gCert, rTime, 'uses', 3);

  // Семья
  const gVac = N('goal','Летний отпуск всей семьёй',{importance:4, deadline: addDays(T, 200), criterion:'Поездка состоялась, все довольны'});
  const aPlace = N('action','Выбрать место отпуска',{due: addDays(T, 30), status:'idea'});
  const hDinner = N('habit','Ужин без телефонов',{schedule:{mode:'perWeek', n:5}, importance:4});
  const gTogether = N('goal','Больше времени с семьёй',{importance:5, criterion:'Ужин вместе 5 раз в неделю, выходной день без работы'});
  const rBudget = N('resource','Отпускной бюджет',{kind:'деньги', capacity:200000, unit:'₽'});
  E(gVac, family, 'part'); E(gTogether, family, 'part'); E(aPlace, gVac, 'part'); E(hDinner, gTogether, 'part'); E(gVac, rBudget, 'uses', 150000);

  // Развитие
  const gBooks = N('goal','Прочитать 24 книги за год',{importance:3, startValue:0, targetValue:24, deadline: `${new Date().getFullYear()}-12-31`});
  const hRead = N('habit','Чтение 30 минут',{schedule:{mode:'days', days:[1,2,3,4,5,6,7]}, minutes:30});
  const gEng = N('goal','Английский до уровня B2',{importance:3, deadline: addDays(T, 300), criterion:'Сдан тест B2'});
  const hEng = N('habit','Английский 20 минут',{schedule:{mode:'days', days:[2,4,7]}, minutes:20});
  E(gBooks, growth, 'part'); E(gEng, growth, 'part'); E(hRead, gBooks, 'part'); E(hEng, gEng, 'part');
  E(hRead, sSys, 'influences', 0.4); E(hRead, rTime, 'uses', 3.5); E(hEng, rTime, 'uses', 1); E(hRun, rTime, 'uses', 2);
  const aGarage = N('action','Разобрать гараж',{due: addDays(T, 10), importance:2});

  // Метрики
  const mSleep = N('metric','Сон',{unit:'ч', kind:'number', agg:'avg', better:'up', target:7.5});
  const mMood = N('metric','Настроение',{unit:'балл', kind:'scale', agg:'avg', better:'up'});
  const mProd = N('metric','Продуктивность',{unit:'балл', kind:'scale', agg:'avg', better:'up'});
  const mSteps = N('metric','Шаги',{unit:'шаг', kind:'number', agg:'avg', better:'up', target:9000});
  const mDist = N('metric','Дистанция пробежки',{unit:'км', kind:'number', agg:'last', better:'up', daily:false});
  const mBooks = N('metric','Прочитано книг',{unit:'шт', kind:'number', agg:'sum', better:'up', daily:false});
  E(mSleep, gSleep, 'measures'); E(mDist, g10k, 'measures'); E(mDist, g5k, 'measures'); E(mBooks, gBooks, 'measures');
  E(mSteps, sEnd, 'measures'); E(mProd, gNC, 'influences', 0.2); E(mMood, gTogether, 'influences', 0.2);

  // История: 75 дней
  const DAYS = 75; let dist = 3.0; let books = 0; const year = new Date().getFullYear();
  const booksBefore = 8; // книги, прочитанные до начала истории
  let sleepPrev = 6.5;
  for (let i = DAYS; i >= 1; i--) {
    const d = addDays(T, -i); const w = weekday(d); const progress = (DAYS - i) / DAYS;
    const sleep = round(clamp(6.1 + progress * 1.1 + (rnd()-0.5) * 0.9 - (w===5?0.3:0), 4.5, 9), 1);
    s.metricValues[mSleep] = s.metricValues[mSleep] || {}; s.metricValues[mSleep][d] = sleep;
    const prod = Math.round(clamp(4 + (sleepPrev - 6) * 1.6 + (rnd()-0.5) * 3 + (w>=6?-1:0), 1, 10));
    const mood = Math.round(clamp(5 + (sleep - 6.5) * 1.1 + (rnd()-0.5) * 3 + (w>=6?1:0), 1, 10));
    (s.metricValues[mProd] = s.metricValues[mProd] || {})[d] = prod;
    (s.metricValues[mMood] = s.metricValues[mMood] || {})[d] = mood;
    (s.metricValues[mSteps] = s.metricValues[mSteps] || {})[d] = Math.round(5500 + rnd()*5000 + ([1,3,6].includes(w) ? 4000 : 0));
    sleepPrev = sleep;
    const C = (id, p) => { const r = rnd(); if (r < p) s.checks[d+'|'+id] = {result:'done', t:0}; else if (r < p + 0.08) s.checks[d+'|'+id] = {result:'partial', t:0}; };
    if ([1,3,6].includes(w)) { C(hRun, 0.62 + progress*0.25); if (s.checks[d+'|'+hRun]?.result === 'done') { dist = Math.min(10, dist + 0.06 + rnd()*0.07); (s.metricValues[mDist] = s.metricValues[mDist] || {})[d] = round(dist + (rnd()-0.5)*0.4, 1); } }
    C(hBed, 0.35 + progress*0.35);
    C(hRead, 0.55);
    if (w <= 5) C(hDeep, 0.45 + progress * 0.2);
    if ([2,4,7].includes(w)) C(hEng, i > 30 ? 0.6 : 0.15); // английский забросили
    if (rnd() < 0.62) s.checks[d+'|'+hDinner] = {result:'done', t:0};
    if (rnd() < 0.09) { books++; (s.metricValues[mBooks] = s.metricValues[mBooks] || {})[d] = 1; }
  }
  s.metricValues[mBooks][addDays(T, -DAYS-1)] = booksBefore; // книги до начала периода (сумма за год)
  s.checks[addDays(T,-60)+'|'+aShoes] = {result:'done', t:0};
  s.checks[addDays(T,-9)+'|'+aMap] = {result:'done', t:0};
  const J = [
    [-1, 'Пробежал 5,8 км, дыхание ровное. Вечером засиделся с документами — опять лёг поздно.'],
    [-2, 'Тяжёлый день, три совещания подряд. @Собрать формы актов и журналов так и не успел.'],
    [-4, 'Хорошо выспался, продуктивный день. Обсудили с семьёй варианты отпуска.'],
    [-7, 'Неделя в целом ровная. Заметил: после 7+ часов сна работа идёт заметно легче.'],
    [-10, 'Нарисовал схему процесса регистрации несоответствий — получилось 11 шагов, 3 лишних согласования.'],
    [-15, 'Пропустил две пробежки — утром не было времени. Нужно переносить на вечер.'],
  ];
  J.forEach(([o, t]) => s.journal[addDays(T, o)] = {text: t, t: 0});
  s.log.unshift({t: Date.now(), label:'Загружены демо-данные', ids:[]});
  Store.state = prev;
  return s;
}

/* Синтетический граф для проверки производительности */
function makeStress(n=2000){
  const s = migrate({nodes:[], edges:[], checks:{}, metricValues:{}, journal:{}, log:[], settings: Store.state?.settings});
  const prev = Store.state; Store.state = s; const rnd = mulberry32(7);
  const spheres = []; for (let i=0;i<8;i++){ const x = makeNode('sphere', 'Сфера ' + (i+1)); x.color = SPHERE_COLORS[i]; s.nodes.push(x); spheres.push(x.id); }
  const goals = [];
  const types = ['action','habit','skill','metric','barrier','resource'];
  for (let i = 8; i < n; i++) {
    const isGoal = i < 8 + n * 0.18;
    const t = isGoal ? 'goal' : types[Math.floor(rnd()*types.length)];
    const x = makeNode(t, `${TYPES[t].short} ${i}`); x.importance = 1 + Math.floor(rnd()*5); s.nodes.push(x);
    if (isGoal) { const parent = goals.length && rnd() < 0.6 ? goals[Math.floor(rnd()*goals.length)] : spheres[Math.floor(rnd()*8)]; s.edges.push({id:uid('e'), source:x.id, target:parent, type:'part', weight:1}); goals.push(x.id); }
    else if (t === 'action' || t === 'habit') s.edges.push({id:uid('e'), source:x.id, target:goals[Math.floor(rnd()*goals.length)], type:'part', weight:1});
    else if (t === 'metric') s.edges.push({id:uid('e'), source:x.id, target:goals[Math.floor(rnd()*goals.length)], type:'measures', weight:1});
    else s.edges.push({id:uid('e'), source:x.id, target:goals[Math.floor(rnd()*goals.length)], type:'influences', weight: t==='barrier' ? -0.5 : 0.5});
  }
  const ids = s.nodes.filter(x => x.type !== 'sphere').map(x => x.id);
  for (let k = 0; k < n * 0.8; k++) { const a = ids[Math.floor(rnd()*ids.length)], b = ids[Math.floor(rnd()*ids.length)]; if (a !== b) s.edges.push({id:uid('e'), source:a, target:b, type:'influences', weight: round(rnd()*1.6 - 0.4, 1)}); }
  s.log.unshift({t: Date.now(), label:`Сгенерирован тестовый граф: ${s.nodes.length} узлов, ${s.edges.length} связей`, ids:[]});
  Store.state = prev; return s;
}
