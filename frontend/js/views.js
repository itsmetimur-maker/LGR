'use strict';
/* ================= Экраны ================= */
// The same entry point is used in the full day plan and the overview.
const dayCreateButton=day=>`<button type="button" class="day-create-rocket" data-act="dayCreateNode" data-due="${esc(day)}" title="Создать действие · Shift + нажатие — составить план списком" aria-label="Создать действие. Shift + нажатие — составить план списком"><svg class="day-rocket-raster" viewBox="0 0 287 287" aria-hidden="true" focusable="false"><g fill="none" stroke="currentColor" stroke-width="7" stroke-linecap="round" stroke-linejoin="round"><path d="M143 212 L84 151 L114 109 C151 67 216 13 268 19 C274 49 258 79 239 102 C223 124 205 151 192 174 Z"/><path d="M114 109 L80 98 L20 141 L84 151"/><path d="M192 174 L196 186 L191 211 L144 269 L143 212"/><path d="M193 44 L239 99"/><circle cx="181" cy="116" r="19"/></g></svg></button>`;
const icon = (n, color) => `<span class="ti" style="color:${color || D.color(n.id)}">${TYPES[n.type].icon}</span>`;
const sphereChip = id => { const s = D.sphereOf(id); return s ? `<span class="pill"><i class="sw" style="background:${displaySphereColor(s.color)}"></i>${esc(s.title)}</span>` : ''; };
const statusPill = st => st ? `<span class="pill ${st==='done'?'good':st==='active'?'acc':st==='dropped'?'bad':''}">${STATUSES[st]}</span>` : '';
const progBar = (v, color) => `<div class="bar" title="${pct(v)}"><i style="width:${Math.round((v||0)*100)}%;${color?'background:'+color:''}"></i></div>`;
const fcPill = f => !f ? '' : f.status === 'ok' ? `<span class="pill good">успеваю</span>` : f.status === 'warn' ? `<span class="pill warn">на грани</span>` : f.status === 'bad' ? `<span class="pill bad">не успеваю</span>` : f.status === 'done' ? `<span class="pill good">достигнута</span>` : `<span class="pill" title="${esc(f.text)}">нет прогноза</span>`;
const nodeLink = id => { const n = D.node(id); return n ? `<a href="#" data-act="sel" data-id="${n.id}">${esc(n.title)}</a>` : '—'; };

function renderMentions(text){
  let html = esc(text);
  const titles = D.nodes().map(n => n.title).sort((a,b) => b.length - a.length);
  for (const t of titles) { const et = esc(t); if (html.includes('@' + et)) { const n = D.nodes().find(x => x.title === t); html = html.split('@' + et).join(`<span class="mention" data-act="sel" data-id="${n.id}">@${et}</span>`); } }
  return html;
}

// Связанные элементы — явная тематическая привязка всей дневниковой записи, не причинная связь.
function journalNodeChips(entry, date){
  return (entry?.nodeIds || []).map(id => D.node(id)).filter(Boolean).map(n =>
    `<span class="journal-node-chip"><button class="btn sm" data-act="sel" data-id="${esc(n.id)}" title="Открыть свойства элемента">${esc(n.title)}${n.archived ? ' (архив)' : ''}</button><button class="btn sm ghost journal-node-unlink" data-act="journalUnlink" data-d="${esc(date)}" data-id="${esc(n.id)}" title="Снять привязку" aria-label="Снять привязку: ${esc(n.title)}">×</button></span>`
  ).join('');
}
function journalNodeControls(date){
  const chips = journalNodeChips(D.s.journal[date], date);
  return `<div class="row wrap" style="margin-top:8px">${chips}<button class="btn sm" data-act="journalNodes" data-d="${esc(date)}">Связать с элементами</button></div>`;
}

function discoveryEntry(item, showDate=false){
  return `<div class="entry" style="overflow-wrap:anywhere"><div class="row small muted">${recordGlyph('discovery')}<span>Что сегодня узнал нового</span></div>
    ${showDate ? `<button class="btn sm" data-act="journalOpen" data-d="${esc(item.date)}">${fmtDateY(item.date)} →</button>` : ''}
    <div style="white-space:pre-wrap;margin:5px 0">${esc(item.text)}</div>
    ${item.source ? `<div class="muted small">Источник: ${esc(item.source)}</div>` : ''}
    ${item.application ? `<div class="small" style="margin-top:5px"><b>Применение / результат:</b> ${esc(item.application)}</div>` : ''}
    <div class="row wrap" style="margin-top:6px">${(item.nodeIds || []).map(id=>D.node(id)).filter(Boolean).map(n=>`<button class="btn sm" data-act="sel" data-id="${esc(n.id)}">${esc(n.title)}${n.archived?' (архив)':''}</button>`).join('')}
      <button class="btn sm ghost" data-act="discoveryEdit" data-id="${esc(item.id)}">Изменить / связать</button>
    </div>
  </div>`;
}
function discoveriesForDay(date){
  const items = generalDiscoveries().filter(x=>x.date===date).sort((a,b)=>a.t-b.t);
  return `<div class="muted small" style="margin-bottom:8px">Новая мысль, фраза, знание или наблюдение. Можно сохранить без цели и привязки.</div>
    <textarea class="inp" id="discoveryText" rows="3" maxlength="20000" placeholder="Что сегодня узнал нового?"></textarea>
    <div class="row wrap" style="margin:6px 0"><button class="btn sm primary" data-act="discoveryAdd" data-d="${esc(date)}">+ Записать открытие</button></div>
    ${items.map(x=>discoveryEntry(x)).join('') || '<div class="faint small">За этот день открытий пока нет.</div>'}`;
}

// One composer for independent records, shared by Today and Journal.
const RecordComposer={
  drafts:new Map(),
  state(date){if(!this.drafts.has(date))this.drafts.set(date,{text:'',type:'entry'});return this.drafts.get(date);},
  html(date){const s=this.state(date);return `<div class="record-composer" data-date="${esc(date)}"><textarea id="journalBox" class="inp" rows="3" maxlength="20000" placeholder="Запишите мысль, идею или событие…">${esc(s.text)}</textarea><div class="row wrap"><select id="recordType" class="inp sm" aria-label="Категория записи">${recordOptions(s.type)}</select><button class="btn primary" id="recordAdd" data-act="recordAdd" data-d="${esc(date)}">Добавить</button></div><div class="faint small">Ctrl+Enter · категорию можно изменить позже</div></div>`;},
  bind(){const box=$('#journalBox'),sel=$('#recordType');if(!box||!sel)return;const date=box.closest('.record-composer')?.dataset.date;if(!date)return;const s=this.state(date);box.oninput=()=>{s.text=box.value;};sel.onchange=()=>{s.type=sel.value;};box.onkeydown=e=>{if((e.ctrlKey||e.metaKey)&&e.key==='Enter'){e.preventDefault();Act.recordAdd({d:date});}};},
  add(date){const box=$('#journalBox'),sel=$('#recordType');if(!box||!box.value.trim())return box?.focus();const old={text:box.value,type:sel.value};this.drafts.set(date,{text:'',type:'entry'});if(!Ops.saveInbox(old.text,null,{date,type:old.type})){this.drafts.set(date,old);toast('Не удалось сохранить запись','bad');return;}$('#journalBox')?.focus();toast('Запись добавлена',null,true);}
};
// Compact, single-line record rows. Full text and links remain accessible.
const recordPreview=x=>String(x.text||'').replace(/\s+/g,' ').trim();
function recordExpandControl(text){
  const value=String(text||'');
  if(value.length<=60)return '';
  return `<details class="record-expand"><summary title="Развернуть или свернуть запись" aria-label="Развернуть или свернуть запись"></summary></details><div class="record-expanded-text">${esc(value)}</div>`;
}
const recordTime=x=>x.t?fmtTime(x.t):'—';
function compactRecordLinks(x,editAct,attr,unlinkAct=''){
  const nodes=(x.nodeIds||[]).map(id=>D.node(id)).filter(Boolean);
  const title=nodes.length?nodes.map(n=>n.title).join('; '):'Связать с элементами';
  return `<span class="record-links"><button type="button" class="btn sm ghost record-link-button" data-act="${editAct}" ${attr} title="${esc(title)}" aria-label="Связанные элементы: ${nodes.length}">${LGRIcons.glyph('link','lg-glyph lg-glyph-small')}<span class="record-link-label">${nodes.length===1?esc(nodes[0].title):nodes.length||''}</span></button>${unlinkAct&&nodes.length===1?`<button type="button" class="btn sm ghost record-unlink" data-act="${unlinkAct}" ${attr} data-n="${esc(nodes[0].id)}" title="Снять привязку" aria-label="Снять привязку: ${esc(nodes[0].title)}">×</button>`:''}</span>`;
}
function recordRow(x){
  const type=recordType(x.type), attr=`data-id="${esc(x.id)}"`;
  return `<article class="entry personal-record compact-record" data-record-id="${esc(x.id)}">${recordGlyph(type)}<select class="inp sm record-category" data-ch="recordCategory" ${attr} aria-label="Категория записи" title="${esc(JOURNAL_TYPES[type])}">${recordOptions(type)}</select><span role="button" tabindex="0" class="record-text" data-act="inboxEdit" ${attr} title="${esc(x.text)}">${esc(recordPreview(x))}</span><time class="small muted record-time">${esc(recordTime(x))}</time>${compactRecordLinks(x,'inboxEdit',attr,'recordUnlink')}${recordExpandControl(x.text)}</article>`;
}
const recordsForDay=date=>(D.s.inbox||[]).filter(x=>recordDate(x)===date).sort((a,b)=>b.t-a.t||b.id.localeCompare(a.id));
const recordDayList=date=>unifiedJournalFeed('', '', date, false);
function legacyJournalRow(date,x){
  const attr=`data-d="${esc(date)}"`, type=recordType(x.type);
  return `<article class="entry compact-record legacy-record">${recordGlyph(type)}<span class="record-category record-static-category" title="Прежняя запись дня · ${esc(JOURNAL_TYPES[type])}">${esc(JOURNAL_TYPES[type])}</span><span role="button" tabindex="0" class="record-text" data-act="journalOpen" ${attr} title="${esc(x.text)}">${esc(recordPreview(x))}</span><time class="small muted record-time">${esc(recordTime(x))}</time>${compactRecordLinks(x,'journalNodes',attr)}${recordExpandControl(x.text)}</article>`;
}
function compactDiscoveryRow(x){
  const attr=`data-id="${esc(x.id)}"`;
  return `<article class="entry compact-record discovery-record">${recordGlyph('discovery')}<span class="record-category record-static-category" title="Что сегодня узнал нового">Открытие</span><span role="button" tabindex="0" class="record-text" data-act="discoveryEdit" ${attr} title="${esc(x.text)}">${esc(recordPreview(x))}</span><time class="small muted record-time">${esc(recordTime(x))}</time>${compactRecordLinks(x,'discoveryEdit',attr)}${recordExpandControl(x.text)}</article>`;
}
function unifiedJournalFeed(q,filter,day=null,group=true){
  const list=[
    ...(D.s.inbox||[]).map(x=>({date:recordDate(x),t:x.t,type:recordType(x.type),x,kind:'record'})),
    ...Object.entries(D.s.journal||{}).map(([date,x])=>({date,t:x.t||0,type:recordType(x.type),x,kind:'legacy'})),
    ...generalDiscoveries().map(x=>({date:x.date,t:x.t,type:'discovery',x,kind:'discovery'}))
  ].filter(r=>(!day||r.date===day)&&(!filter||r.type===filter)&&(!q||norm([JOURNAL_TYPES[r.type],r.x.text,r.x.source,r.x.application,...(r.x.tags||[]),...(r.x.nodeIds||[]).map(id=>D.node(id)?.title||'')].join(' ')).includes(q))).sort((a,b)=>b.date.localeCompare(a.date)||b.t-a.t);
  let prev='';return list.map(r=>{const head=!group||prev===r.date?'':`<div class="section-title" data-lg-icon="journal">${esc(fmtDateY(r.date))}</div>`;prev=r.date;return head+(r.kind==='record'?recordRow(r.x):r.kind==='legacy'?legacyJournalRow(r.date,r.x):compactDiscoveryRow(r.x));}).join('')||'<div class="empty">Записей нет</div>';
}

// Shared plan: identical controls and source data in every view.
function dayPlanData(day){
      const habits = D.nodes('habit').filter(h => D.isScheduled(h, day));
      const actions = D.nodes('action').filter(a => (a.status === 'active' && a.due && a.due <= day) || (a.status === 'active' && !a.due && day === todayISO()) || a.doneDate === day);
      const items = [...habits, ...actions];
      const doneCnt = items.filter(n => D.check(day, n.id)?.result === 'done' || (n.type === 'action' && n.doneDate === day)).length;
      const row = n => {
        const c = D.check(day, n.id); const st = c?.result || (n.type === 'action' && n.doneDate === day ? 'done' : '');
        let meta = sphereChip(n.id);
        if (n.type === 'habit') { const a = Analytics.adherence(n.id, 28, day); if (a) meta += ` <span class="pill" title="Регулярность за 28 дней">${pct(a.rate)}</span>`; if (a?.streak > 1) meta += ` <span class="pill acc">серия ${a.streak}</span>`;
          if (n.schedule?.mode === 'perWeek') { let k = 0; const ws = addDays(day, -(weekday(day)-1)); for (let i=0;i<7;i++){ const r = D.check(addDays(ws,i), n.id)?.result; if (r==='done') k++; } meta += ` <span class="pill">${k} из ${n.schedule.n} за неделю</span>`; } }
        if (n.type === 'action' && n.due) meta += n.due < day && st !== 'done' ? ` <span class="pill bad">просрочено с ${fmtDate(n.due)}</span>` : ` <span class="pill">срок ${fmtDate(n.due)}</span>`;
        const p = D.parent(n.id); if (p && p.type === 'goal') meta += ` <span class="faint small">→ ${esc(p.title)}</span>`;
        return `<div class="task ${st==='done'?'done':''}">
          <button class="tick ${st}" data-act="check" data-d="${day}" data-id="${n.id}" data-r="${st==='done'?'':'done'}" title="Сделано">${st==='done'?'✓':st==='partial'?'½':st==='skip'?'×':''}</button>
          <div class="t" data-act="sel" data-id="${n.id}"><b>${TYPES[n.type].icon} ${esc(n.title)}</b><div class="row wrap" style="margin-top:2px">${meta}</div></div>
          <button class="btn sm ghost" data-act="check" data-d="${day}" data-id="${n.id}" data-r="${st==='partial'?'':'partial'}" title="Частично">½</button>
          <button class="btn sm ghost" data-act="check" data-d="${day}" data-id="${n.id}" data-r="${st==='skip'?'':'skip'}" title="Пропущено">–</button></div>`;
      };

  return {habits,actions,items,doneCnt,row};
}
function dayPlanHtml(day,plan=dayPlanData(day),cls='card'){
  const {habits,actions,items,row}=plan;
  return `<section class="${cls} day-plan"><h3 data-lg-icon="action">План дня <span class="sub">${habits.length} привыч. · ${actions.length} действ.</span></h3>
          ${items.length ? items.map(row).join('') : '<div class="empty">На этот день ничего не запланировано</div>'}
          <div class="row wrap day-plan-actions" style="margin-top:10px">${dayCreateButton(day)}</div>
        </section>`;
}

// Shared current-day detail: one implementation for the journal and dashboard.
function journalDayCard(d,cls='card'){
  const e=D.s.journal[d];
  return `<section class="${cls} day-detail-card"><h3 data-lg-icon="journal">${fmtDateY(d)} <span class="sub">${['','пн','вт','ср','чт','пт','сб','вс'][weekday(d)]}</span></h3>
          ${RecordComposer.html(d)}
          <div class="record-day-list">${recordDayList(d)}</div>
          ${e?`<details><summary class="small muted">Прежняя запись дня</summary><label class="fld"><span>Текст</span><textarea class="inp" rows="4" data-ch="jText" data-d="${d}">${esc(e.text)}</textarea></label>
          <div class="jmeta"><select class="inp sm" data-ch="jType" data-d="${d}" title="Тип записи">${Object.entries(JOURNAL_TYPES).map(([k, v]) => `<option value="${k}" ${(e?.type || Views.today.pending[d]?.type || 'entry') === k ? 'selected' : ''}>${v}</option>`).join('')}</select>
            <input class="inp sm" style="flex:1;min-width:140px" data-ch="jTags" data-d="${d}" value="${esc((e?.tags || Views.today.pending[d]?.tags || []).join(', '))}" placeholder="теги через запятую: работа, стресс"></div>
          ${journalNodeControls(d)}</details>`:''}
          ${dayPlanHtml(d,dayPlanData(d),'embedded-day-plan')}
  </section>`;
}

const Views = {
  /* ---------------- Сегодня ---------------- */
  today: {
    title: 'Сегодня', pending: {},
    toolbar(){ return `<span class="faint small">Ежедневная отметка — цель не больше 3 минут</span>`; },
    render(){
      const day = App.day; const T = todayISO();
      const plan=dayPlanData(day), {items,doneCnt}=plan;
      const metrics = D.nodes('metric');
      const mrow = m => {
        const v = D.metricVal(m.id, day);
        const inp = m.kind === 'scale' ? `<div class="scale">${[1,2,3,4,5,6,7,8,9,10].map(k => `<button class="${v===k?'on':''}" data-act="metric" data-id="${m.id}" data-v="${v===k?'':k}">${k}</button>`).join('')}</div>`
          : m.kind === 'bool' ? `<div class="seg"><button class="${v===1?'on':''}" data-act="metric" data-id="${m.id}" data-v="${v===1?'':1}">да</button><button class="${v===0?'on':''}" data-act="metric" data-id="${m.id}" data-v="${v===0?'':0}">нет</button></div>`
          : `<input class="inp sm" type="number" step="any" value="${v ?? ''}" data-ch="metric" data-id="${m.id}" placeholder="${esc(m.unit)}">`;
        return `<div class="metric-inp${m.kind==='scale'?' metric-inp-scale':''}"><div class="metric-name"><span data-act="sel" data-id="${m.id}" style="cursor:pointer">${esc(m.title)}</span> <span class="faint small">${esc(m.unit)}</span></div>${inp}</div>`;
      };
      const diags = Analytics.diagnostics().slice(0, 4);
      const risky = D.nodes('goal').filter(g => g.status === 'active').map(g => ({g, f: Analytics.forecast(g.id)})).filter(x => x.f && (x.f.status === 'bad' || x.f.status === 'warn'));
      const j = D.s.journal[day]?.text || '';
      return `<div class="today-head">
        <button class="btn" data-act="day" data-d="-1">‹</button>
        <div><div class="date">${fmtDateY(day)}</div><div class="muted small">${['','Понедельник','Вторник','Среда','Четверг','Пятница','Суббота','Воскресенье'][weekday(day)]}${day===T?' · сегодня':''}</div></div>
        <button class="btn" data-act="day" data-d="1" ${day>=T?'disabled':''}>›</button>
        ${day!==T?'<button class="btn sm" data-act="day" data-d="0">К сегодняшнему дню</button>':''}
        <span style="flex:1"></span>
        <div style="text-align:right"><div class="progress-ring">${doneCnt}<span class="muted" style="font-size:1.142857rem"> / ${items.length}</span></div><div class="muted small">выполнено</div></div>
      </div>
      <div class="grid2">
        ${dayPlanHtml(day,plan)}
        <div class="card day-metrics"><h3 data-lg-icon="metrics">Метрики дня <span class="sub">вводятся за ${fmtDate(day)}</span></h3>
          ${metrics.filter(m => m.daily !== false).map(mrow).join('')}
          <details style="margin-top:8px"><summary class="muted small" style="cursor:pointer">Нерегулярные метрики (${metrics.filter(m => m.daily === false).length})</summary>${metrics.filter(m => m.daily === false).map(mrow).join('')}</details>
        </div>
        <div class="card"><h3 data-lg-icon="journal">Записи дня <span class="sub">${recordsForDay(day).length}</span></h3>
          ${RecordComposer.html(day)}
          <div class="record-day-list">${recordDayList(day)}</div>
        </div>
        <div class="card"><h3 data-lg-icon="barrier">Требует внимания <button class="btn sm" style="margin-left:auto" data-act="review">Обзор недели</button></h3>
          ${risky.map(x => `<div class="task"><div class="t" data-act="sel" data-id="${x.g.id}"><b>${esc(x.g.title)}</b><div class="small muted">${esc(x.f.text)}</div></div>${fcPill(x.f)}</div>`).join('')}
          ${diags.map(d => `<div class="task"><span class="sw" style="background:var(--${d.sev==='bad'?'bad':d.sev==='warn'?'warn':'accent'})"></span><div class="t" data-act="diagShow" data-ids="${d.ids.join(',')}"><b>${esc(d.title)}</b></div></div>`).join('')}
          ${!risky.length && !diags.length ? '<div class="empty">Всё в порядке</div>' : ''}
          <div style="margin-top:8px"><a href="#" data-act="view" data-v="analytics">Вся аналитика →</a></div>
        </div>
        <div class="card" id="suggCard" style="grid-column:1/-1">${AI.suggHtml()}</div>
      </div>`;
    },
    after(){RecordComposer.bind();}
  },

  /* ---------------- Граф ---------------- */
  graph: {
    title: 'Граф',
    toolbar(){
      const f = Graph.filters, spheres = D.nodes('sphere');
      return `<div class="search"><input class="inp" id="graphSearch" placeholder="Найти узел…" autocomplete="off"></div>
        <div class="seg graph-layouts" aria-label="Компоновка графа">
          <button class="${Graph.layoutMode==='map'?'on':''}" data-act="graphLayout" data-v="map">Карта</button>
          <button class="${Graph.layoutMode==='org'?'on':''}" data-act="graphLayout" data-v="org">Оргструктура</button>
          <button class="${Graph.layoutMode==='tree'?'on':''}" data-act="graphLayout" data-v="tree">Дерево</button>
        </div>
        <div class="seg graph-scopes" aria-label="Область графа">
          <button class="${Graph.scopeMode==='sphere'?'on':''}" data-act="graphScope" data-v="sphere">${Graph.scopeMode==='node'?'Назад к сфере':'Сфера'}</button>
          <button class="${Graph.scopeMode==='node'?'on':''}" data-act="graphScope" data-v="node">Внутрь</button>
          <button class="${Graph.scopeMode==='all'?'on':''}" data-act="graphScope" data-v="all">Весь граф</button>
        </div>
        <select class="inp sm graph-sphere" data-ch="graphSphere" title="Выбрать сферу">${spheres.map(s => `<option value="${s.id}" ${Graph.activeSphere===s.id?'selected':''}>${esc(s.title)}</option>`).join('')}</select>
        <label class="chk graph-cross"><input type="checkbox" data-ch="graphCrossLinks" ${Graph.showCrossLinks?'checked':''}> Внешние связи</label>
        <details class="pop"><summary class="btn">Фильтры${(f.types.size < 8 || f.statuses.size < 5 || f.tag || f.archived) ? ' •' : ''}</summary>
          <div class="card" style="position:absolute;z-index:20;margin-top:6px;width:310px;box-shadow:var(--shadow)">
            <div class="small muted">Типы узлов</div><div class="row wrap" style="margin:4px 0 10px">${Object.entries(TYPES).map(([k,t]) => `<label class="chk"><input type="checkbox" data-ch="ftype" value="${k}" ${f.types.has(k)?'checked':''}>${t.icon} ${t.short}</label>`).join('')}</div>
            <div class="small muted">Статусы</div><div class="row wrap" style="margin:4px 0 10px">${[...Object.entries(STATUSES).filter(([k])=>k!=='dropped'), ['', 'без статуса']].map(([k,t]) => `<label class="chk"><input type="checkbox" data-ch="fstatus" value="${k}" ${f.statuses.has(k)?'checked':''}>${t}</label>`).join('')}</div>
            <label class="fld"><span>Тег</span><select class="inp" data-ch="ftag"><option value="">Любой</option>${D.allTags().map(t => `<option ${f.tag===t?'selected':''}>${esc(t)}</option>`).join('')}</select></label>
            <label class="chk"><input type="checkbox" data-ch="farch" ${f.archived?'checked':''}> Показывать архив</label>
            <div style="margin-top:10px"><button class="btn sm" data-act="fReset">Сбросить фильтры</button></div>
          </div></details>
        <span style="flex:1"></span>
        ${Graph.focusId ? '<button class="btn" data-act="focus" title="Снять фокус с узла">◎ Снять фокус</button>' : ''}
        <button class="btn" data-act="fit" title="Вписать в экран">⤢</button>
        <button class="btn" data-act="png" title="Сохранить картинку">PNG</button>
        <button class="btn" data-act="full" title="Полный экран">⛶</button>
        <button class="btn primary" data-act="new">+ Узел</button>`;
    },
    render(){ return ''; },
  },

  /* ---------------- Дерево целей ---------------- */
  tree: {
    title: 'Цели и навыки', collapsed: new Set(), showClosed: false,
    toolbar(){ return `<button class="btn primary" data-act="new" data-type="goal">+ Цель</button><button class="btn" data-act="new" data-type="sphere">+ Сфера</button>
      <label class="chk" style="margin-left:8px"><input type="checkbox" data-ch="treeClosed" ${this.showClosed?'checked':''}> Показывать достигнутые и отменённые</label>
      <span style="flex:1"></span><button class="btn sm" data-act="treeAll" data-v="1">Развернуть всё</button><button class="btn sm" data-act="treeAll" data-v="0">Свернуть всё</button>`; },
    render(){
      const visible = n => this.showClosed || !['done','dropped'].includes(n.status);
      const node = (n, depth) => {
        if (depth > 12 || !visible(n)) return '';
        const kids = D.children(n.id).filter(visible).sort((a,b) => (TYPES[a.type] === TYPES.goal ? 0 : 1) - (TYPES[b.type] === TYPES.goal ? 0 : 1) || (b.importance||0) - (a.importance||0));
        const open = !this.collapsed.has(n.id); const pr = Analytics.progress(n.id); const f = n.type === 'goal' ? Analytics.forecast(n.id) : null;
        const infl = D.inc(n.id, 'influences'); const pos = infl.filter(e => e.weight > 0).length, neg = infl.filter(e => e.weight < 0).length;
        return `<div class="tnode ${App.sel?.id===n.id?'sel':''} ${['done','dropped'].includes(n.status)?'dim':''}" data-act="sel" data-id="${n.id}" draggable="${n.type!=='sphere'}" data-drag="${n.id}">
          <span class="tg" data-act="treeTog" data-id="${n.id}">${kids.length ? (open ? '▾' : '▸') : ''}</span>${icon(n)}
          <span class="tt" title="${esc(n.title)}${n.deadline ? ' · срок ' + fmtDateY(n.deadline) : ''}${pos ? ' · усиливающих связей: ' + pos : ''}${neg ? ' · барьеров: ' + neg : ''}">${n.type === 'sphere' ? '<b>' + esc(n.title) + '</b>' : esc(n.title)}${neg ? ' <span style="color:var(--bad)" class="small">▲' + neg + '</span>' : ''}</span>
          ${n.type==='goal' && n.status!=='active' ? statusPill(n.status) : ''}${f && f.status !== 'nodata' ? fcPill(f) : ''}
          ${pr ? `<div style="width:64px">${progBar(pr.value, D.color(n.id))}</div><span class="small muted" style="width:34px;text-align:right">${pct(pr.value)}</span>` : '<span style="width:102px"></span>'}
          ${['goal','sphere'].includes(n.type) ? `<button class="btn sm ghost" data-act="addChild" data-id="${n.id}" title="Добавить подцель / действие">+</button>` : '<span style="width:26px"></span>'}
        </div>${kids.length && open ? `<div class="tchildren">${kids.map(k => node(k, depth+1)).join('')}</div>` : ''}`;
      };
      const spheres = D.nodes('sphere');
      const orphans = D.nodes().filter(n => ['goal','action','habit','element'].includes(n.type) && !D.parent(n.id) && visible(n));
      const skills = D.nodes('skill'), barriers = D.nodes('barrier'), res = D.nodes('resource');
      return `<div style="display:grid;grid-template-columns:minmax(0,1.7fr) minmax(280px,1fr);gap:16px;align-items:start">
        <div><div class="tree" id="tree">${spheres.map(s => node(s, 0)).join('')}
          ${orphans.length ? `<div class="tnode" style="margin-top:6px"><span class="tg"></span><span class="tt muted">Самостоятельные элементы</span></div><div class="tchildren">${orphans.map(o => node(o, 1)).join('')}</div>` : ''}</div>
          <div class="faint small" style="margin-top:6px">Перетаскивание строки на цель или сферу меняет родителя (связь «часть»). Двойной клик по названию в панели справа — переименование.</div></div>
        <div style="display:flex;flex-direction:column;gap:14px">
          <div class="card"><h3 data-lg-icon="skill">Навыки и качества <button class="btn sm ghost" style="margin-left:auto" data-act="new" data-type="skill">+</button></h3>
            ${skills.map(s => `<div class="lnk"><span class="nm" data-act="sel" data-id="${s.id}">${esc(s.title)} ${s.subtype?`<span class="faint small">${esc(s.subtype)}</span>`:''}</span><span class="small muted">${s.level} → ${s.targetLevel}</span><div style="width:70px">${progBar((s.level-1)/4, D.color(s.id))}</div></div>`).join('') || '<div class="muted small">Пока нет</div>'}</div>
          <div class="card"><h3 data-lg-icon="barrier">Барьеры <button class="btn sm ghost" style="margin-left:auto" data-act="new" data-type="barrier">+</button></h3>
            ${barriers.map(b => `<div class="lnk" style="align-items:flex-start"><span class="nm" data-act="sel" data-id="${b.id}" style="white-space:normal">${esc(b.title)}<br><span class="small ${b.countermeasure?'muted':'' }" style="${b.countermeasure?'':'color:var(--bad)'}">${b.countermeasure ? 'Контрмера: ' + esc(b.countermeasure) : 'Нет контрмеры'}</span></span><span class="pill">${Math.round((b.probability??0.5)*100)}%</span></div>`).join('') || '<div class="muted small">Пока нет</div>'}</div>
          <div class="card"><h3 data-lg-icon="resource">Ресурсы <button class="btn sm ghost" style="margin-left:auto" data-act="new" data-type="resource">+</button></h3>
            ${res.map(r => { const used = D.inc(r.id,'uses').filter(e => !['done','dropped','paused'].includes(D.node(e.source).status)).reduce((a,e)=>a+(e.weight||0),0); const k = r.capacity ? used / r.capacity : 0;
              return `<div class="lnk"><span class="nm" data-act="sel" data-id="${r.id}">${esc(r.title)}</span><span class="small ${k>1?'':'muted'}" style="${k>1?'color:var(--bad)':''}">${fmtNum(used)} / ${fmtNum(r.capacity)} ${esc(r.unit||'')}</span><div style="width:60px">${progBar(Math.min(1,k), k>1?'var(--bad)':k>0.85?'var(--warn)':'var(--good)')}</div></div>`; }).join('') || '<div class="muted small">Пока нет</div>'}</div>
        </div></div>`;
    },
    after(){
      let drag = null;
      $$('#tree [data-drag]').forEach(el => {
        el.addEventListener('dragstart', e => { drag = el.dataset.drag; e.dataTransfer.effectAllowed = 'move'; e.dataTransfer.setData('text/plain', drag); });
        el.addEventListener('dragover', e => { const t = D.node(el.dataset.drag); if (drag && t && ['goal','sphere'].includes(t.type) && drag !== t.id) { e.preventDefault(); el.classList.add('drop'); } });
        el.addEventListener('dragleave', () => el.classList.remove('drop'));
        el.addEventListener('drop', e => { e.preventDefault(); el.classList.remove('drop'); const tgt = el.dataset.drag; if (drag && tgt !== drag) Ops.addEdge(drag, tgt, 'part', 1); drag = null; });
      });
    }
  },

  /* ---------------- Журнал ---------------- */
  journal: {
    title: 'Журнал', colorBy: 'done', q: '', ftype: '',
    toolbar(){ return `<div class="search"><input class="inp" id="jSearch" placeholder="Поиск по записям и тегам…" value="${esc(this.q)}"></div>
      <select class="inp sm" data-ch="jFilter" title="Тип записи"><option value="">Все типы</option>${Object.entries(JOURNAL_TYPES).map(([k, v]) => `<option value="${k}" ${this.ftype === k ? 'selected' : ''}>${v}</option>`).join('')}</select>
      <span class="small muted" style="margin-left:8px">Цвет календаря:</span><div class="seg"><button class="${this.colorBy==='done'?'on':''}" data-act="jColor" data-v="done">выполнение</button><button class="${this.colorBy==='mood'?'on':''}" data-act="jColor" data-v="mood">настроение</button><button class="${this.colorBy==='sleep'?'on':''}" data-act="jColor" data-v="sleep">сон</button></div>`; },
    dayScore(d){
      if (this.colorBy === 'done') { const hs = D.nodes('habit').filter(h => D.isScheduled(h, d) && h.schedule?.mode !== 'perWeek'); if (!hs.length) return null; return hs.filter(h => D.check(d, h.id)?.result === 'done').length / hs.length; }
      const m = D.nodes('metric').find(x => norm(x.title).startsWith(this.colorBy === 'mood' ? 'настро' : 'сон')); if (!m) return null; const v = D.metricVal(m.id, d); if (v == null) return null;
      return this.colorBy === 'mood' ? (v - 1) / 9 : clamp((v - 5) / 4, 0, 1);
    },
    render(){
      const T = todayISO(); const weeks = 18; const start = addDays(T, -(weeks * 7 - 1) - (weekday(T) - 1) + (7 - 7)); const s0 = addDays(addDays(T, -(weekday(T)-1)), -(weeks-1)*7);
      let cells = '';
      for (let i = 0; i < weeks * 7; i++) { const d = addDays(s0, i); if (d > T) { cells += '<i style="visibility:hidden"></i>'; continue; } const sc = this.dayScore(d); const hasJ = !!D.s.journal[d] || generalDiscoveries().some(x=>x.date===d) || recordsForDay(d).length>0;
        const bg = sc == null ? 'var(--surface2)' : `color-mix(in srgb, var(--good) ${Math.round(15 + sc * 85)}%, var(--surface2))`;
        cells += `<i class="${d===App.day?'sel':''}" style="background:${bg};${hasJ?'box-shadow:inset 0 -3px 0 var(--accent)':''}" title="${fmtDate(d)}${sc!=null?': '+pct(sc):''}${hasJ?' · есть запись':''}" data-act="jDay" data-d="${d}"></i>`; }
      const d = App.day;
      const q = norm(this.q);
      const feedHtml=unifiedJournalFeed(q,this.ftype);
      return `<div style="display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:16px;align-items:start">
        <div class="card"><h3 data-lg-icon="journal">Последние ${weeks} недель <span class="sub">полоска снизу — есть запись</span></h3>
          <div style="display:flex;gap:8px"><div class="heat" style="grid-template-rows:repeat(7,14px)">${WD.map(w=>`<span class="faint" style="font-size:0.642857rem;line-height:14px">${w}</span>`).join('')}</div><div class="heat">${cells}</div></div>
          <div class="section-title" data-lg-icon="journal">Все записи</div>
          ${feedHtml}
        </div>
        ${journalDayCard(d)}</div>`;
    },
    after(){ RecordComposer.bind(); const s = $('#jSearch'); if (s) s.addEventListener('input', () => { this.q = s.value; const pos = s.selectionStart; App.renderView(); const s2 = $('#jSearch'); s2.focus(); s2.setSelectionRange(pos, pos); }); }
  },

  /* ---------------- Метрики ---------------- */
  metrics: {
    title: 'Метрики', sel: null, period: 60, cmp: '',
    toolbar(){ return `<button class="btn primary" data-act="new" data-type="metric">+ Метрика</button><span style="flex:1"></span><span class="small muted">Период:</span><div class="seg">${[[30,'30 дн'],[60,'60 дн'],[90,'90 дн'],[0,'всё']].map(([v,l]) => `<button class="${this.period==v?'on':''}" data-act="mPeriod" data-v="${v}">${l}</button>`).join('')}</div>`; },
    render(){
      const ms = D.nodes('metric'); if (!ms.length) return '<div class="empty">Метрик пока нет</div>';
      if (!this.sel || !D.node(this.sel)) this.sel = ms[0].id;
      const T = todayISO();
      const cards = ms.map(m => {
        const s = Analytics.trendSeries(m.id).filter(([d]) => d > addDays(T, -30)); const cur = Analytics.metricCurrent(m.id);
        const prevWin = Analytics.series(m.id).filter(([d]) => d > addDays(T, -14) && d <= addDays(T, -7)).map(x=>x[1]); const lastWin = Analytics.series(m.id).filter(([d]) => d > addDays(T, -7)).map(x=>x[1]);
        const avg = a => a.length ? a.reduce((x,y)=>x+y,0)/a.length : null; const dlt = m.agg === 'avg' && avg(prevWin) != null && avg(lastWin) != null ? avg(lastWin) - avg(prevWin) : null;
        const good = dlt == null ? null : (dlt > 0) === (m.better !== 'down');
        return `<div class="card mcard ${this.sel===m.id?'sel':''}" data-act="mSel" data-id="${m.id}"><div class="row"><b>${esc(m.title)}</b><span class="faint small" style="margin-left:auto">${Analytics.metricAggLabel(m)}</span></div>
          <div class="row" style="justify-content:space-between;margin-top:4px"><div><span class="val">${fmtNum(cur)}</span> <span class="muted small">${esc(m.unit)}</span>
          ${dlt != null && Math.abs(dlt) > 0.01 ? `<div class="small" style="color:var(--${good?'good':'bad'})">${dlt>0?'▲':'▼'} ${fmtNum(Math.abs(dlt))} к прошлой неделе</div>` : `<div class="small faint">${m.target != null ? 'цель ' + fmtNum(m.target) : '&nbsp;'}</div>`}</div>${Charts.spark(s, D.color(m.id))}</div></div>`;
      }).join('');
      const m = D.node(this.sel); const from = this.period ? addDays(T, -this.period) : null;
      const ser = Analytics.trendSeries(m.id).filter(([d]) => !from || d > from);
      const cm = this.cmp ? D.node(this.cmp) : null; const ser2 = cm ? Analytics.trendSeries(cm.id).filter(([d]) => !from || d > from) : null;
      const linked = D.out(m.id).map(e => `${EDGE_TYPES[e.type].label} → ${nodeLink(e.target)}`).join(', ');
      const corr = cm ? [0,1,2].map(l => Analytics.rho(m.id, cm.id, l)).filter(Boolean) : [];
      return `<div class="grid3">${cards}</div>
        <div class="card" style="margin-top:16px"><h3 data-lg-icon="metrics">${esc(m.title)} <span class="faint small">${esc(m.unit)}</span>
          <span class="sub row">Сравнить с: <select class="inp sm" data-ch="mCmp"><option value="">—</option>${D.nodes('metric').filter(x => x.id !== m.id).map(x => `<option value="${x.id}" ${this.cmp===x.id?'selected':''}>${esc(x.title)}</option>`).join('')}</select>
          <button class="btn sm" data-act="sel" data-id="${m.id}">Свойства</button></span></h3>
          ${Charts.line({series: ser, color: D.color(m.id) === '#8a8a90' ? 'var(--accent)' : D.color(m.id), target: m.agg === 'sum' ? null : m.target, second: ser2, unit: m.unit, avg: m.agg !== 'sum' && m.agg !== 'last', from: from ? addDays(from, 1) : null, to: T})}
          <div class="row wrap small muted" style="margin-top:6px;gap:14px"><span><i class="sw" style="background:${D.color(m.id)}"></i> ${m.agg==='avg'?'значения и скользящее среднее 7 дн.':m.agg==='sum'?'накопительный итог за год':'значения'}</span>${cm ? `<span><i class="sw" style="background:#e8823a"></i> ${esc(cm.title)} (ср. 7 дн., шкала справа)</span>` : ''}${m.target!=null && m.agg!=='sum'?'<span><i class="sw" style="background:var(--good)"></i> цель</span>':''}</div>
          ${corr.length ? `<div class="explain">Ранговая корреляция Спирмена «${esc(m.title)}» → «${esc(cm.title)}»: ${corr.map(c => `сдвиг ${c.lag} дн.: <b>${fmtNum(c.rho)}</b> (n=${c.n})`).join(' · ')}. Корреляция не доказывает причину — это повод проверить гипотезу.</div>` : ''}
          ${linked ? `<div class="small muted" style="margin-top:8px">Связи: ${linked}</div>` : '<div class="small muted" style="margin-top:8px">Метрика не связана с целями — привяжите её связью «измеряет», чтобы по ней считался прогресс.</div>'}
        </div>`;
    }
  },

  /* ---------------- Аналитика ---------------- */
  analytics: {
    title: 'Аналитика',
    toolbar(){ return `<span class="small muted">Все расчёты выполняются локально детерминированными алгоритмами. У каждого числа есть «как посчитано» в панели справа.</span>`; },
    render(){
      const goals = D.nodes('goal').filter(g => g.status === 'active' || g.status === 'idea' || g.status === 'paused');
      const diags = Analytics.diagnostics(); const I = Analytics.influence();
      const top = D.nodes().filter(n => !['goal','sphere'].includes(n.type)).map(n => ({n, s: I.score.get(n.id)?.score || 0})).sort((a,b) => b.s - a.s).slice(0, 12);
      const bal = Analytics.sphereBalance(28); const C = Analytics.correlations();
      const habits = D.nodes('habit').map(h => ({h, a: Analytics.adherence(h.id)})).filter(x => x.a).sort((a,b) => a.a.rate - b.a.rate);
      const bestCorr = C.pairs.filter(p => Math.abs(p.rho) >= 0.3 && p.a.id < p.b.id || (Math.abs(p.rho) >= 0.3 && p.lag > 0)).sort((a,b) => Math.abs(b.rho) - Math.abs(a.rho)).filter((p, i, arr) => arr.findIndex(q => (q.a.id===p.a.id && q.b.id===p.b.id) || (q.a.id===p.b.id && q.b.id===p.a.id && q.lag===0 && p.lag===0)) === i).slice(0, 5);
      const cc = r => `background:${r > 0 ? `color-mix(in srgb, var(--good) ${Math.round(Math.abs(r)*90)}%, transparent)` : `color-mix(in srgb, var(--bad) ${Math.round(Math.abs(r)*90)}%, transparent)`}`;
      return `<div class="card"><h3 data-lg-icon="goal">Цели: прогресс и прогноз <span class="sub">прогноз — по темпу за 6 недель (регрессия Тейла–Сена)</span></h3>
        <table class="tbl"><tr><th>Цель</th><th>Сфера</th><th style="width:150px">Прогресс</th><th>Прогноз</th><th>Ожидаемо</th><th>Срок</th><th class="num" title="Сумма |вес| × вероятность барьеров">Давление барьеров</th><th class="num">Влияние</th></tr>
        ${goals.sort((a,b) => (b.importance||0)-(a.importance||0)).map(g => { const p = Analytics.progress(g.id); const f = Analytics.forecast(g.id); const bp = Analytics.barrierPressure(g.id);
          return `<tr class="click" data-act="sel" data-id="${g.id}"><td>${'★'.repeat(g.importance||0)}<span class="faint">${'★'.repeat(5-(g.importance||0))}</span> ${esc(g.title)} ${g.status!=='active'?statusPill(g.status):''}</td><td>${sphereChip(g.id)}</td>
            <td data-help="progress"><div class="row">${progBar(p?.value, D.color(g.id))}<span class="small">${pct(p?.value)}</span></div></td><td data-help="forecast">${fcPill(f)}</td><td class="small" data-help="eta">${f?.eta ? fmtDateY(f.eta) : '—'}</td><td class="small" data-help="deadline">${fmtDateY(g.deadline)}</td>
            <td class="num" data-help="pressure">${bp.value ? `<span style="color:var(--bad)">${fmtNum(bp.value)}</span>` : '—'}</td><td class="num" data-help="influence">${Math.round(Analytics.inf(g.id))}</td></tr>`; }).join('')}</table></div>
      <div class="grid2" style="margin-top:16px">
        <div class="card"><h3 data-lg-icon="barrier">Слабые места <span class="sub">${diags.length} находок · пороги — в настройках</span></h3>
          ${diags.map(d => `<div class="diag"><span class="sev" style="background:var(--${d.sev==='bad'?'bad':d.sev==='warn'?'warn':'accent'})"></span><div class="body"><b>${esc(d.title)}</b><span class="small muted">${esc(d.text)}</span>
            <div class="row" style="margin-top:6px"><button class="btn sm" data-act="diagShow" data-ids="${d.ids.join(',')}">Показать на графе</button>${d.fix ? `<button class="btn sm" data-act="fix" data-fix="${d.fix.act}" data-id="${d.fix.id}">${esc(d.fix.label)}</button>` : ''}</div></div></div>`).join('') || '<div class="empty">Слабых мест не найдено</div>'}</div>
        <div style="display:flex;flex-direction:column;gap:16px">
          <div class="card"><h3 data-lg-icon="development">Что сильнее всего двигает цели <span class="sub">влияние, 0–100</span></h3>
            ${top.map(x => `<div class="hbar" data-act="sel" data-id="${x.n.id}"><span class="lbl">${TYPES[x.n.type].icon} ${esc(x.n.title)}</span><span class="b"><i style="width:${x.s}%;background:${D.color(x.n.id)}"></i></span><span class="num small">${Math.round(x.s)}</span></div>`).join('')}
            <div class="explain">Personalized PageRank: значимость стартует в активных целях (пропорционально важности) и перетекает по связям к действиям, привычкам и навыкам, которые на эти цели работают. Барьеры (вес −) в расчёт не входят и учитываются отдельно как «давление».</div></div>
          <div class="card"><h3 data-lg-icon="balance">Баланс сфер <span class="sub">отметки за 28 дней</span></h3>
            ${bal.map(b => `<div style="margin:6px 0" data-act="sel" data-id="${b.sphere.id}"><div class="row small"><i class="sw" style="background:${displaySphereColor(b.sphere.color)}"></i><b>${esc(b.sphere.title)}</b><span class="muted" style="margin-left:auto">факт ${pct(b.actual)} · желаемо ${pct(b.desired)}</span></div>
              <div style="position:relative;height:12px;background:var(--surface2);border-radius:3px;margin-top:3px"><i style="position:absolute;left:0;top:0;bottom:0;width:${b.actual*100}%;background:${displaySphereColor(b.sphere.color)};border-radius:3px;opacity:.8"></i><i style="position:absolute;top:-3px;bottom:-3px;left:${b.desired*100}%;width:2px;background:var(--text)"></i></div></div>`).join('')}
            <div class="small faint">Чёрная засечка — желаемая доля внимания (задаётся в свойствах сферы).</div></div>
        </div>
      </div>
      <div class="grid2" style="margin-top:16px">
        <div class="card"><h3 data-lg-icon="graph">Связи между метриками <span class="sub">Спирмен, без сдвига; ≥30 пар значений</span></h3>
          ${C.metrics.length < 2 ? '<div class="empty">Нужно хотя бы две ежедневные метрики с 30+ значениями</div>' : `<table class="tbl corr"><tr><th></th>${C.metrics.map(m => `<th style="text-align:center">${esc(m.title).slice(0,8)}</th>`).join('')}</tr>
            ${C.metrics.map(a => `<tr><th>${esc(a.title)}</th>${C.metrics.map(b => { if (a.id === b.id) return '<td class="c faint">—</td>'; const r = Analytics.rho(a.id, b.id, 0)?.rho ?? 0; return `<td class="c" data-help="corr" style="${cc(r)}">${fmtNum(r)}</td>`; }).join('')}</tr>`).join('')}</table>
            <div class="section-title" data-lg-icon="graph">Самые заметные связи (с учётом сдвига)</div>
            ${bestCorr.map(p => `<div class="small" style="margin:4px 0">«${esc(p.a.title)}» → «${esc(p.b.title)}»${p.lag ? ` через ${p.lag} дн.` : ' в тот же день'}: <b>${fmtNum(p.rho)}</b> <span class="faint">(n=${p.n})</span></div>`).join('') || '<div class="muted small">Связей сильнее |0,3| нет</div>'}
            <div class="explain">Корреляция ≠ причина. Это подсказка, какую гипотезу проверить на себе (например, «больше сна → выше продуктивность на следующий день»).</div>`}</div>
        <div class="card"><h3 data-lg-icon="habit">Регулярность привычек <span class="sub">28 дней</span></h3>
          <table class="tbl"><tr><th>Привычка</th><th>Расписание</th><th style="width:130px">Выполнено</th><th class="num">Серия</th></tr>
          ${habits.map(x => `<tr class="click" data-act="sel" data-id="${x.h.id}"><td>${esc(x.h.title)}</td><td class="small muted">${x.h.schedule?.mode==='perWeek' ? x.h.schedule.n + ' раз в нед.' : x.h.schedule.days.length === 7 ? 'ежедневно' : x.h.schedule.days.map(d => WD[d-1]).join(', ')}</td>
            <td><div class="row">${progBar(x.a.rate, x.a.rate < 0.4 ? 'var(--bad)' : x.a.rate < 0.7 ? 'var(--warn)' : 'var(--good)')}<span class="small">${pct(x.a.rate)}</span></div></td><td class="num" data-help="streak">${x.a.streak}</td></tr>`).join('')}</table></div>
      </div>`;
    }
  },

  /* ---------------- Настройки ---------------- */
  settings: {
    title: 'Настройки и данные',
    toolbar(){ return ''; },
    render(){
      const s = D.s.settings; const arch = D.s.nodes.filter(n => n.archived);
      const kb = JSON.stringify(D.s).length / 1024;
      const prompts = s.assistantPrompts || [];
      const thoughtTypes = new Set(Array.isArray(s.thoughtLibraryTypes) ? s.thoughtLibraryTypes : DEFAULT_THOUGHT_LIBRARY_TYPES);
      return `<div class="grid2">
        <div class="card"><h3>Защита доступа</h3><div id="authInfo" class="small muted">Загрузка настроек защиты…</div></div>
        <div class="card"><h3 data-lg-icon="appearance">Внешний вид</h3>
          <div class="section-title" data-lg-icon="info">${I18n.t('settings.language.title','Язык интерфейса')}</div>
          <label class="fld"><span>${I18n.t('settings.language.label','Язык')}</span><select class="inp" id="languageSelect" data-ch="language"><option value="ru" ${s.language==='ru'?'selected':''}>${I18n.t('language.ru','Русский')}</option><option value="en" ${s.language==='en'?'selected':''}>${I18n.t('language.en','English')}</option></select></label>
          <div class="small muted">${I18n.t('settings.language.help','Язык сохраняется в настройках LifeGraph и синхронизируется вместе с ними. Ваши записи, названия целей и пользовательские категории не переписываются.')}</div>
          <div class="row"><span>Тема</span><div class="seg" style="margin-left:auto"><button class="${s.theme==='light'?'on':''}" data-act="theme" data-v="light">Светлая</button><button class="${s.theme==='dark'?'on':''}" data-act="theme" data-v="dark">Тёмная</button></div></div>
          <div class="ui-font-settings">
            <label class="fld"><span>Шрифт интерфейса</span><select class="inp" id="uiFontSelect" data-ch="uiFont">${Object.entries(UI_FONTS).map(([k,f])=>`<option value="${k}" ${uiFontKey(s.uiFont)===k?'selected':''}>${esc(f.label)}</option>`).join('')}</select></label>
            <label class="fld"><span>Базовый размер текста</span><select class="inp" id="uiFontSizeSelect" data-ch="uiFontSize">${[12,13,14,15,16,17,18].map(v=>`<option value="${v}" ${uiFontSize(s.uiFontSize)===v?'selected':''}>${v} px${v===14?' (по умолчанию)':''}</option>`).join('')}</select></label>
            <div class="ui-font-preview"><b>Пример заголовка</b><div>Основной текст интерфейса — LifeGraph, 123.</div><small>Второстепенная подпись</small></div>
            <div class="small muted">Применяется сразу ко всему интерфейсу. Если выбранного шрифта нет на компьютере, используется запасная гарнитура.</div>
            <button class="btn sm" data-act="fontReset">Вернуть стандартный шрифт</button>
          </div>
          <div class="section-title" data-lg-icon="settings">Пороги диагностики</div>
          ${[['wipLimit','Лимит активных целей',1,30],['abandonDays','«Сфера заброшена» через, дней',3,90],['imbalancePp','Дисбаланс сфер, п.п.',5,50],['bottleneckShare','Узкое место: доля влияния, %',10,90]].map(([k,l,a,b]) => `<label class="fld row"><span style="flex:1;margin:0">${l}</span><input class="inp sm" type="number" min="${a}" max="${b}" value="${s[k]}" data-ch="setting" data-k="${k}" style="width:80px"></label>`).join('')}
          <div class="section-title" data-lg-icon="reflection">Состав раздела «Мои мысли»</div>
          <div class="small muted" style="margin-bottom:8px">Выберите категории записей, которые должны отображаться в «Моих мыслях», развитии мыслей и карте связей. Остальные записи останутся в Журнале и не будут удалены.</div>
          <div class="row wrap" style="gap:8px 14px">
            ${Object.entries(JOURNAL_TYPES).map(([key,label]) => `<label class="chk" style="display:inline-flex;padding:3px 0"><input type="checkbox" data-ch="thoughtLibraryType" data-v="${key}" ${thoughtTypes.has(key)?'checked':''}> ${esc(label)}</label>`).join('')}
          </div>
          <div class="row wrap" style="margin-top:8px;justify-content:space-between">
            <span class="small faint" id="thoughtLibraryTypeCount">${thoughtTypes.size} категорий выбрано</span>
            <button type="button" class="btn sm" data-act="thoughtLibraryTypesReset">Восстановить рекомендуемый состав</button>
          </div>
        </div>
        ${Modules.settingsHtml()}
        ${Views.lifeMapSettings?Views.lifeMapSettings():''}
        <div class="card assistant-prompts-card">
          <h3 data-lg-icon="ai">Заготовки запросов помощника <span class="sub">${prompts.length} из 20</span></h3>
          <div class="small muted" style="margin-bottom:10px">Эти кнопки отображаются в чате помощника. Изменение текста сохраняется автоматически.</div>
          ${prompts.length ? prompts.map((p, i) => `<div class="assistant-prompt-row">
            <div class="assistant-prompt-editor"><span class="small faint">${i + 1}.</span><textarea class="inp" rows="2" maxlength="500" aria-label="Текст заготовки ${i + 1}" data-ch="assistantPromptText" data-id="${esc(p.id)}">${esc(p.text)}</textarea></div>
            <div class="assistant-prompt-actions">
              <button class="btn sm ghost" data-act="assistantPromptMove" data-id="${esc(p.id)}" data-dir="-1" title="Переместить выше" aria-label="Переместить выше" ${i === 0 ? 'disabled' : ''}>↑</button>
              <button class="btn sm ghost" data-act="assistantPromptMove" data-id="${esc(p.id)}" data-dir="1" title="Переместить ниже" aria-label="Переместить ниже" ${i === prompts.length - 1 ? 'disabled' : ''}>↓</button>
              <button class="btn sm ghost danger" data-act="assistantPromptDelete" data-id="${esc(p.id)}" title="Удалить заготовку" aria-label="Удалить заготовку">×</button>
            </div>
          </div>`).join('') : '<div class="muted small" style="margin:8px 0">Заготовок пока нет. Добавьте первую ниже.</div>'}
          <div class="row wrap" style="margin-top:12px">
            <input class="inp" id="assistantPromptNew" maxlength="500" placeholder="Текст новой заготовки…" style="flex:1;min-width:180px">
            <button class="btn sm primary" data-act="assistantPromptAdd" ${prompts.length >= 20 ? 'disabled' : ''}>Добавить</button>
          </div>
          <div class="row wrap" style="margin-top:8px;justify-content:space-between">
            <span class="small faint">До 20 заготовок · до 500 символов каждая</span>
            <button class="btn sm" data-act="assistantPromptDefaults">Вернуть стандартные</button>
          </div>
        </div>
        <div class="card"><h3 data-lg-icon="database">Данные <span class="sub">${D.s.nodes.length} узлов · ${D.s.edges.length} связей · ${Math.round(kb)} КБ</span></h3>
          <div class="small muted" style="margin-bottom:10px">${Store.memoryOnly ? 'Режим теста: изменения не сохраняются.' : Store.server ? 'Данные хранятся в базе SQLite на этом компьютере и сохраняются автоматически после каждого изменения.' : Store.persistOk ? 'Данные сохраняются в хранилище этого браузера (localStorage) автоматически. Сделайте экспорт, чтобы перенести их.' : 'Браузер не даёт сохранять данные — работа только в памяти до закрытия вкладки. Используйте экспорт.'}</div>
          <div class="row wrap">
            <button class="btn" data-act="exportJson">${Store.server ? 'Граф, журнал и финансы JSON' : 'Граф и журнал JSON'}</button>
            <label class="btn">Импорт JSON<input type="file" accept=".json,application/json" data-ch="importJson" hidden></label>
            <button class="btn" data-act="exportCsv">Метрики CSV</button>
            <button class="btn" data-act="exportJournal">Журнал CSV</button>
            <button class="btn" data-act="exportGraphml" title="Открывается в Gephi, yEd">GraphML</button>
          </div>
          <div class="row wrap" style="margin-top:10px">
            <label class="btn">Импорт целей из Markdown<input type="file" accept=".md,.txt" data-ch="importMd" hidden></label>
            <button class="btn" data-act="demo">Загрузить демо-данные</button>
            <button class="btn danger" data-act="blank">Начать с чистого листа</button>
          </div>
          <div class="section-title" data-lg-icon="analytics">Проверка производительности</div>
          <div class="small muted" style="margin-bottom:8px">Требование ТЗ — граф до 2000 узлов без критических торможений. Тест подменяет данные синтетическим графом (ваши данные сохраняются и вернутся по кнопке).</div>
          <div class="row wrap"><button class="btn" data-act="stress" data-n="500">500 узлов</button><button class="btn" data-act="stress" data-n="2000">2000 узлов</button>${Store.memoryOnly ? '<button class="btn primary" data-act="stressEnd">Вернуть мои данные</button>' : ''}</div>
        </div>
        ${Store.server ? `<div class="card"><h3 data-lg-icon="server">Сервер и база данных</h3><div id="srvInfo" class="small muted">Загрузка…</div></div>
        <div class="card"><h3 data-lg-icon="ai">ИИ на этом компьютере <button class="btn sm" style="margin-left:auto" data-act="aiRefresh">Проверить</button></h3><div id="aiInfo" class="small muted">Загрузка…</div></div>
        <div class="card"><h3 data-lg-icon="library">Внешние источники</h3>
          <div class="small muted" style="margin-bottom:8px">Книги, статьи и материалы, которые ИИ учитывает как внешние сведения, отдельно от ваших личных записей и мыслей.</div>
          <div class="row wrap" style="margin-bottom:6px"><select class="inp sm" id="kbSourceType" style="min-width:130px"><option value="book">Книга</option><option value="article">Статья</option><option value="website">Сайт</option><option value="document">Документ</option></select><input class="inp sm" id="kbAuthor" placeholder="Автор / организация" style="flex:1;min-width:150px"><input class="inp sm" id="kbYear" placeholder="Год" style="width:80px"></div>
          <div class="row wrap" style="margin-bottom:8px"><input class="inp sm" id="kbUrl" placeholder="Ссылка на источник (необязательно)" style="flex:1;min-width:180px"><input class="inp sm" id="kbNotes" placeholder="Комментарий к источнику (необязательно)" style="flex:1;min-width:180px"></div>
          <label class="btn sm">+ Добавить файл<input type="file" accept=".txt,.md,.docx,.pdf" data-ch="kbUpload" hidden multiple></label><div id="kbInfo" class="small muted" style="margin-top:8px">Загрузка…</div></div>` : ''}
        <div class="card"><h3 data-lg-icon="archive">Архив <span class="sub">${arch.length}</span></h3>
          ${arch.map(n => `<div class="lnk"><span class="nm">${TYPES[n.type].icon} ${esc(n.title)}</span><button class="btn sm" data-act="restore" data-id="${n.id}">Восстановить</button><button class="btn sm danger" data-act="purge" data-id="${n.id}">Удалить</button></div>`).join('') || '<div class="muted small">Архив пуст. Узлы удаляются мягко — сначала в архив.</div>'}
        </div>
        <div class="card"><h3 data-lg-icon="history">Журнал изменений <span class="sub">последние 60 · Ctrl+Z — отмена</span></h3>
          ${D.s.log.slice(0, 60).map(l => `<div class="log-item"><time>${fmtTime(l.t)}</time><span>${l.origin==='ai'?'<span class="pill acc">ИИ</span> ':''}${esc(l.label)}</span></div>`).join('')}
        </div>
        <div class="card"><h3 data-lg-icon="info">О программе</h3><div class="small" style="line-height:1.6">
          ${Store.server ? 'LifeGraph, этап 0: локальный сервер + база SQLite. Сервер доступен только с этого компьютера.' : 'Автономный режим: файл открыт без сервера, данные хранятся в браузере.'}<br>
          <b>ИИ-чат имитируется правилами</b> — разбор фраз по шаблонам с тем же форматом JSON-команд и карточкой подтверждения, что и в будущей версии с локальной LLM.<br>
          Граф — Cytoscape.js + раскладка fCoSE (MIT). Аналитика — personalized PageRank, регрессия Тейла–Сена, корреляция Спирмена, правила диагностики.<br>
          <b>Горячие клавиши:</b> <code>Ctrl+B (И)</code> быстрый ввод · <code>/</code> чат · <code>Ctrl+Z</code>/<code>Ctrl+Y</code> отмена/повтор · <code>F</code> фокус · <code>Del</code> в архив · <code>Esc</code> сброс · <code>1–5</code> основные разделы.</div></div>
      </div>`;
    },
    async after(){
      this.authCard(); this.aiCard(); this.kbCard();
      const el = $('#srvInfo'); if (!el) return;
      try {
        const i = await Server.info(); const c = i.counts; const kb = v => (v / 1024).toFixed(0) + ' КБ';
        el.classList.remove('muted');
        el.innerHTML = `<dl class="kv"><dt>Версия</dt><dd>${esc(i.version)} · схема базы ${i.schema}</dd><dt>Папка данных</dt><dd style="word-break:break-all">${esc(i.dataDir)}</dd>
          <dt>Файл базы</dt><dd>lifegraph.db · ${kb(i.dbSize)}</dd><dt>В базе</dt><dd>${c.nodes} узлов (+${c.archived} в архиве), ${c.edges} связей, ${c.checks} отметок, ${c.metricValues} значений метрик, ${c.journal} записей</dd>
          <dt>Сохранение на локальный сервер</dt><dd>${Server.lastSync ? 'последняя ' + fmtTime(Server.lastSync) : 'изменений в этом сеансе не было'}</dd></dl>
          <div class="section-title" data-lg-icon="backup">Резервные копии <span class="faint" style="text-transform:none">(ежедневно, хранятся последние 14)</span></div>
          ${i.backups.map(b => `<div class="log-item"><time>${esc(b.time.replace('T', ' ').slice(5, 16))}</time><span>${esc(b.name)} · ${kb(b.size)}</span></div>`).join('') || '<div class="muted">Пока нет</div>'}
          <div class="row wrap" style="margin-top:10px">
            <button class="btn sm" data-act="srvBackup">Сделать копию сейчас</button>
            <button class="btn sm" data-act="srvExport">Экспортировать JSON</button>
            <label class="btn sm" style="cursor:pointer">Импортировать JSON
              <input type="file" accept=".json,application/json" data-ch="importJson" hidden>
            </label>
          </div>
          <div class="muted small" style="margin-top:8px">Импорт заменяет переносимые данные. Перед заменой LifeGraph автоматически создаёт резервную копию текущей базы.</div>`;
      } catch(e) { el.textContent = 'Сервер недоступен: ' + e.message; }
    },
    async authCard(){
      const el = $('#authInfo'); if (!el) return;
      if (!Store.server) {
        el.textContent = 'Защита паролем доступна при запуске LifeGraph через локальный сервер.';
        return;
      }
      let status;
      try { status = await AuthGate.status(); }
      catch(e) { el.textContent = 'Не удалось получить состояние защиты: ' + e.message; return; }
      el.classList.remove('muted');
      if (!status.enabled) {
        el.innerHTML = '<p>Защита выключена. При включении пароль будет запрашиваться при каждой новой загрузке страницы и открытии новой вкладки.</p>' +
          '<label class="fld"><span>Новый пароль (не менее 4 символов)</span><input id="authNewPassword" class="inp" type="password" minlength="4" maxlength="1024" autocomplete="new-password"></label>' +
          '<label class="fld"><span>Повторите пароль</span><input id="authNewPasswordConfirm" class="inp" type="password" minlength="4" maxlength="1024" autocomplete="new-password"></label>' +
          '<button class="btn primary" data-act="authEnable">Включить пароль</button>';
      } else {
        el.innerHTML = '<p><span class="pill good">Защита включена</span> Пароль хранится локально на этом компьютере, отдельно от общей базы.</p>' +
          '<div class="row wrap" style="margin-bottom:10px"><button class="btn primary" data-act="authLock">Заблокировать сейчас</button></div>' +
          '<div class="section-title">Отключить защиту</div>' +
          '<label class="fld"><span>Текущий пароль для подтверждения</span><input id="authDisablePassword" class="inp" type="password" autocomplete="current-password"></label>' +
          '<button class="btn danger" data-act="authDisable">Отключить пароль</button>' +
          '<details style="margin-top:12px"><summary class="small muted" style="cursor:pointer">Изменить пароль</summary>' +
          '<label class="fld" style="margin-top:10px"><span>Текущий пароль</span><input id="authChangeCurrent" class="inp" type="password" autocomplete="current-password"></label>' +
          '<label class="fld"><span>Новый пароль (не менее 4 символов)</span><input id="authChangeNew" class="inp" type="password" minlength="4" maxlength="1024" autocomplete="new-password"></label>' +
          '<label class="fld"><span>Повторите новый пароль</span><input id="authChangeConfirm" class="inp" type="password" minlength="4" maxlength="1024" autocomplete="new-password"></label>' +
          '<button class="btn" data-act="authChange">Сохранить новый пароль</button></details>';
      }
      el.insertAdjacentHTML('beforeend', '<div class="section-title">Горячие клавиши</div><div class="small muted"><code>Ctrl+Shift+L</code> — блокировка · <code>Ctrl+Shift+U</code> — фокус на поле пароля при блокировке. Работают, пока активна вкладка LifeGraph.</div>');
    },
    async kbCard(){
      const el = $('#kbInfo'); if (!el) return;
      let docs; try { docs = await (await fetch('api/kb', {cache: 'no-store'})).json(); } catch(e) { el.textContent = 'Нет связи с сервером'; return; }
      el.classList.remove('muted');
      el.innerHTML = `<div class="muted" style="margin-bottom:8px">Все материалы библиотеки помечаются как внешние источники. Дневник и личные мысли пользователя остаются отдельным контекстом.</div>
        ${docs.map(d => `<div class="lnk"><span class="nm" title="${esc(d.file)}">${esc(d.title)} <span class="pill">${({book:'книга',article:'статья',website:'сайт',document:'документ'}[d.sourceType] || 'внешний источник')}</span>${d.author ? ' · '+esc(d.author) : ''}${d.year ? ' · '+esc(d.year) : ''}</span><span class="faint">${Math.round(d.chars / 1000)} тыс. знаков · ${d.indexed < d.chunks ? `<span style="color:var(--warn)">в индексе ${d.indexed} из ${d.chunks}</span>` : d.chunks + ' фрагм.'}</span><button class="btn sm ghost danger" data-act="kbDel" data-id="${d.id}" data-t="${esc(d.title)}">×</button></div>`).join('') || '<div class="faint">Пока пусто. Добавьте первую книгу или статью.</div>'}
        ${docs.some(d => d.indexed < d.chunks) ? '<div class="faint" style="margin-top:6px">Не всё в индексе: он досчитается на компьютере с ИИ (кнопка «Обновить индекс полностью»).</div>' : ''}`;
    },
    async aiCard(){
      const el = $('#aiInfo'); if (!el) return;
      const s = await AI.refresh(); if (!s) { el.textContent = 'Нет связи с сервером'; return; }
      const cfg = await (await fetch('api/ai/config', {cache: 'no-store'})).json();
      const queue = await (await fetch('api/ai/queue', {cache: 'no-store'})).json();
      const gen = s.models.filter(m => !/embed|bge|nomic|minilm|e5/i.test(m)), emb = s.models.filter(m => /embed|bge|nomic|minilm|e5/i.test(m));
      const opt = (list, cur) => [...new Set([cur, ...list])].map(m => `<option ${m === cur || m === cur + ':latest' ? 'selected' : ''}>${esc(m)}</option>`).join('');
      const gb = b => (b / 1e9).toFixed(1) + ' ГБ';
      el.classList.remove('muted');
      el.innerHTML = `<div class="row" style="margin-bottom:10px"><span>Режим</span><div class="seg" style="margin-left:auto">${[['auto', 'Авто'], ['on', 'Включён'], ['off', 'Выключен']].map(([k, l]) => `<button class="${cfg.ai.mode === k ? 'on' : ''}" data-act="aiSetMode" data-v="${k}">${l}</button>`).join('')}</div></div>
        <div style="margin-bottom:10px">${s.enabled ? `<span class="pill good">работает</span> модель ${esc(s.model)}${s.loaded.length ? ' · сейчас в памяти: ' + s.loaded.map(m => `${esc(m.name)} (${gb(m.vram)} в видеопамяти)`).join(', ') : ' · загрузится при первом запросе'}`
          : `<span class="pill">${cfg.ai.mode === 'off' ? 'выключен' : 'недоступен'}</span> <span class="muted">${esc(s.error)}</span>`}</div>
        ${s.reachable ? `<label class="fld"><span>Языковая модель</span><select class="inp" data-ch="aiModel" data-k="model">${opt(gen, cfg.ai.model)}</select></label>
          <label class="fld"><span>Модель поиска по смыслу</span><select class="inp" data-ch="aiModel" data-k="embedModel">${opt(emb, cfg.ai.embedModel)}</select></label>
          <div class="muted" style="margin-bottom:8px">Индекс поиска: ${s.index.journal || 0} записей дневника, ${s.index.node || 0} узлов. Новые записи добавляются в индекс автоматически при обращении к ИИ.</div>
          <div class="row wrap"><button class="btn sm" data-act="aiReindex">Обновить индекс полностью</button><button class="btn sm" data-act="aiClearHist">Очистить историю разговоров</button></div>
          <div class="section-title" data-lg-icon="ai">Фоновая работа ИИ</div>
          <label class="chk" style="display:flex;margin-bottom:6px"><input type="checkbox" data-ch="aiSrc" data-k="autoDaily" ${cfg.ai.autoDaily !== false ? 'checked' : ''}> Ежедневно анализировать новые записи в фоне</label>
          <div class="muted small" style="margin-bottom:8px">После добавления дневниковой записи, отметки привычки или значения метрики ИИ коротко обновляет накопленную картину и при необходимости предлагает следующий шаг. Данные не меняются автоматически.</div>
          <div class="section-title" data-lg-icon="graph">Структурные подсказки</div>
          <label class="chk" style="display:flex;margin-bottom:6px"><input type="checkbox" data-ch="aiSrc" data-k="autoSuggest" ${cfg.ai.autoSuggest ? 'checked' : ''}> Автоматически предлагать улучшения модели при запуске (без интернета)</label>
          <label class="fld"><span>Периодичность структурных подсказок</span><select class="inp" data-ch="aiModel" data-k="autoSuggestIntervalDays">
            ${[[1,'Каждый день'],[3,'Раз в 3 дня'],[7,'Раз в неделю'],[14,'Раз в 2 недели'],[30,'Раз в месяц']].map(([v,l]) => `<option value="${v}" ${Number(cfg.ai.autoSuggestIntervalDays || 1) === v ? 'selected' : ''}>${l}</option>`).join('')}
          </select></label>
          <div class="muted small" style="margin-bottom:8px">ИИ анализирует описания и связи элементов и показывает предложения. Изменения в базе выполняются только после вашего согласия.</div>
          <label class="chk" style="display:flex;margin-bottom:6px"><input type="checkbox" data-ch="aiSrc" data-k="library" ${cfg.ai.library ? 'checked' : ''}> Библиотека знаний (локально)</label>
          <label class="chk" style="display:flex;margin-bottom:6px"><input type="checkbox" data-ch="aiSrc" data-k="web" ${cfg.ai.web ? 'checked' : ''}> Поиск в интернете — только по кнопке и после показа запроса</label>
          ${cfg.ai.web ? `<label class="fld"><span>Где искать</span><select class="inp" data-ch="aiModel" data-k="webProvider"><option value="wikipedia" ${cfg.ai.webProvider === 'wikipedia' ? 'selected' : ''}>Википедия — официальный доступ, надёжно</option><option value="duckduckgo" ${cfg.ai.webProvider === 'duckduckgo' ? 'selected' : ''}>DuckDuckGo — весь интернет, неофициальный способ (может перестать работать)</option></select></label>
          <div class="muted">В интернет уходит только текст поискового запроса; вы видите и можете исправить его перед отправкой.</div>` : ''}`
        : cfg.ai.mode === 'off' ? '<div class="muted">На этом компьютере чат работает по шаблонам. Анализ дневника и обзоры можно ставить в очередь — они выполнятся на компьютере с ИИ.</div>'
        : '<div class="muted">Чтобы включить ИИ: установите Ollama (ollama.com/download), затем в PowerShell: <code>ollama pull qwen3:8b</code> и <code>ollama pull bge-m3</code>, и нажмите «Проверить».</div>'}
        ${queue.length ? `<div class="section-title" data-lg-icon="queue">Очередь «сделать дома»</div>${queue.map(q => `<div class="lnk"><span class="nm" title="${esc(q.result)}">${esc(q.mode === 'assistant' ? q.text : (q.mode === 'journal' ? 'Анализ дневника' : 'Обзор периода') + (q.text ? ': ' + q.text : ''))}</span><span class="pill ${q.status === 'done' ? 'good' : q.status === 'error' ? 'bad' : 'warn'}">${({pending: 'ждёт', done: 'выполнено', error: 'ошибка'})[q.status]}</span><button class="btn sm ghost danger" data-act="aiQueueDel" data-id="${q.id}">×</button></div>`).join('')}` : ''}`;
    }
  },
};

/* ---------------- Автодополнение @упоминаний ---------------- */
const Mention = {
  items: [], idx: 0,
  update(box){
    const pre = box.value.slice(0, box.selectionStart); const m = pre.match(/@([^\s@]{0,30})$/);
    const mb = $('#mentionBox'); if (!m) return this.hide();
    this.items = (m[1] ? D.findByTitle(m[1]).map(x => x.n) : D.nodes().filter(n => n.type !== 'metric')).slice(0, 7); this.idx = 0; this.q = m[1];
    if (!this.items.length) return this.hide();
    mb.innerHTML = this.items.map((n, i) => `<div class="qk-item ${i===this.idx?'on':''}" data-mi="${i}">${TYPES[n.type].icon} ${esc(n.title)}</div>`).join(''); mb.style.display = 'block'; mb.style.top = (box.offsetHeight + 2) + 'px';
    $$('[data-mi]', mb).forEach(el => el.onmousedown = e => { e.preventDefault(); this.pick(box, +el.dataset.mi); });
  },
  key(e, box){ const mb = $('#mentionBox'); if (mb.style.display !== 'block') return;
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') { e.preventDefault(); this.idx = (this.idx + (e.key === 'ArrowDown' ? 1 : -1) + this.items.length) % this.items.length; $$('[data-mi]', mb).forEach((el, i) => el.classList.toggle('on', i === this.idx)); }
    else if (e.key === 'Enter' || e.key === 'Tab') { e.preventDefault(); this.pick(box, this.idx); } else if (e.key === 'Escape') this.hide(); },
  pick(box, i){ const n = this.items[i]; const pos = box.selectionStart; const pre = box.value.slice(0, pos).replace(/@([^\s@]{0,30})$/, '@' + n.title + ' '); box.value = pre + box.value.slice(pos); box.setSelectionRange(pre.length, pre.length); box.focus(); this.hide(); box.dispatchEvent(new Event('input')); },
  hide(){ const mb = $('#mentionBox'); if (mb) mb.style.display = 'none'; }
};
