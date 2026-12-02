/* Главный экран: проекция реальных данных, без новых оценок жизни. */
(function(){
  "use strict";
  const link=(v,label)=>`<a href="#${v}" data-act="view" data-v="${v}">${esc(label)} →</a>`;
  const empty=(text)=>`<div class="ov-empty">${esc(text)}</div>`;
  const sortedInbox=()=>[...(D.s.inbox||[])].sort((a,b)=>b.t-a.t||b.id.localeCompare(a.id));
  const short=(s,n=140)=>String(s||'').length>n?String(s).slice(0,n).trimEnd()+'…':String(s||'');
  const actionDue=n=>n.type==='goal'?n.deadline:n.due;
  const priority=(a,b)=>(actionDue(a)||'9999-12-31').localeCompare(actionDue(b)||'9999-12-31')||(b.importance||0)-(a.importance||0)||a.title.localeCompare(b.title,'ru');
  const itemLink=(n,text=n.title)=>`<button class="ov-text" data-act="sel" data-id="${esc(n.id)}" title="${esc(n.title)}">${esc(text)}</button>`;
  const noteRow=item=>`<div class="ov-note"><button class="ov-text" data-act="inboxEdit" data-id="${esc(item.id)}" title="Открыть входящую запись">${esc(short(item.text,125))}</button><time>${esc(fmtTime(item.t))}</time></div>`;
  const dateLabel=date=>date===todayISO()?'Сегодня':fmtDate(date);
  function tasks(day){
    return [...D.nodes('action').filter(n=>n.doneDate===day||(n.status==='active'&&(!n.due||n.due<=day))),
      ...D.nodes('habit').filter(n=>D.isScheduled(n,day))]
      .map(n=>({n,done:D.check(day,n.id)?.result==='done'||n.doneDate===day,check:D.check(day,n.id)?.result||''}))
      .sort((a,b)=>Number(a.done)-Number(b.done)||priority(a.n,b.n));
  }
  function events(day){
    const out=[];
    const cutoff=addDays(day,-29);
    const add=(date,title,kind,id,t=0)=>{if(date>=cutoff&&date<=day&&title)out.push({date,title,kind,id,t});};
    for(const [date,j] of Object.entries(D.s.journal||{}))add(date,j.text,'journal',date,j.t);
    for(const x of D.s.discoveries||[])add(x.date,x.text,'discovery',x.id,x.t);
    for(const n of D.nodes()){
      for(const h of n.semanticHistory||[]) add(h.date,`${n.title}: ${h.after}`,'change',n.id,h.t);
      if(n.type==='action'&&n.doneDate)add(n.doneDate,n.title,'done',n.id,D.check(n.doneDate,n.id)?.t||0);
    }
    return out.sort((a,b)=>b.date.localeCompare(a.date)||b.t-a.t||a.title.localeCompare(b.title,'ru'));
  }
  // Map cards are projections of existing nodes; priority is explicitly chosen by the user.
  // Monochrome outline pictograms: semantic title matching, no emoji or external assets.
  const LIFE_ICONS={
    health:'<path d="M20.8 4.6a5.5 5.5 0 0 0-7.8 0L12 5.7l-1.1-1.1a5.5 5.5 0 0 0-7.8 7.8l1.1 1.1L12 21l7.8-7.5 1-1.1a5.5 5.5 0 0 0 0-7.8Z"/><path d="M3 12h5l2-4 3 8 2-4h6"/>',
    work:'<rect x="3" y="7" width="18" height="14" rx="2"/><path d="M8 7V5a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2M3 12a20 20 0 0 0 18 0M12 12v3"/>',
    family:'<path d="m3 10 9-7 9 7v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2Z"/><path d="M9 21v-7h6v7"/>',
    growth:'<path d="M12 7c-3-3-6-3-10-2v14c4-1 7-1 10 2 3-3 6-3 10-2V5c-4-1-7-1-10 2Zm0 0v14"/>',
    finance:'<rect x="3" y="5" width="18" height="15" rx="2"/><path d="M3 9h18M16 13h5v4h-5a2 2 0 0 1 0-4Z"/><path d="M6 5V3h12"/>',
    social:'<circle cx="9" cy="7" r="3"/><path d="M2 21v-3a5 5 0 0 1 5-5h4a5 5 0 0 1 5 5v3M16 4a3 3 0 0 1 0 6M22 21v-3a5 5 0 0 0-4-5"/>',
    rest:'<path d="M20 3C10 3 4 7 4 14a6 6 0 0 0 6 6c7 0 11-6 10-17ZM3 21l11-11"/>',
    sport:'<path d="M6 8v8M3 10v4M18 8v8M21 10v4M6 12h12"/><rect x="5" y="6" width="4" height="12" rx="1"/><rect x="15" y="6" width="4" height="12" rx="1"/>',
    creativity:'<path d="m14 5 5 5M3 21l5-1 13-13a2.1 2.1 0 0 0-5-5L3 15v6Z"/>',
    goal:'<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="5"/><circle cx="12" cy="12" r="1"/>',
    skill:'<path d="m12 3 2.7 5.5 6.1.9-4.4 4.3 1 6.1-5.4-2.9-5.4 2.9 1-6.1-4.4-4.3 6.1-.9Z"/>',
    element:'<path d="m12 3 9 5-9 5-9-5 9-5Zm-9 5v8l9 5 9-5V8M12 13v8"/>',
    sphere:'<circle cx="12" cy="12" r="9"/><ellipse cx="12" cy="12" rx="4" ry="9"/><path d="M3 12h18"/>'
  };
  const SPHERE_ICON_RULES=[
    [/финанс|деньг|бюджет|доход|капитал|инвест|finance|money/i,'finance'],
    [/спорт|фитнес|трениров|fitness|sport/i,'sport'],
    [/здоров|самочув|сон|питан|health/i,'health'],
    [/отношен|друз|общен|социал|friends|social/i,'social'],
    [/семь|семей|дом|быт|родн|family|home/i,'family'],
    [/работ|карьер|професс|бизнес|проект|work|career/i,'work'],
    [/развит|обуч|учеб|учёб|образован|мышлен|навык|learning|growth/i,'growth'],
    [/творчеств|искусств|creative|art/i,'creativity'],
    [/отдых|досуг|хобби|восстанов|путешеств|leisure|rest/i,'rest']
  ];
  function lifeNodeIcon(n){
    const kind=n.type==='sphere'?(SPHERE_ICON_RULES.find(([rule])=>rule.test(n.title||''))?.[1]||'sphere'):n.type;
    return `<svg class="ov-life-glyph" data-icon="${LIFE_ICONS[kind]?kind:'element'}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false">${LIFE_ICONS[kind]||LIFE_ICONS.element}</svg>`;
  }
  const mapCandidates=()=>D.nodes().filter(n=>['sphere','skill','goal','element'].includes(n.type)).sort((a,b)=>a.title.localeCompare(b.title,'ru'));
  const mapMode=n=>{
    const value=(D.s.settings.lifeMapModes||{})[n.id];
    return ['hidden','compact','priority'].includes(value)?value:n.type==='sphere'?'compact':'hidden';
  };
  function mapScope(root){
    const ids=new Set(), queue=[root];
    while(queue.length){const n=queue.pop();if(!n||n.archived||ids.has(n.id))continue;ids.add(n.id);queue.push(...D.children(n.id));}
    return ids;
  }
  function mapMetrics(ids,day){
    return D.nodes('metric').filter(m=>D.out(m.id,'measures').some(e=>ids.has(e.target))).map(m=>{
      const values=Object.entries(D.s.metricValues[m.id]||{}).filter(([date,v])=>date<=day&&Number.isFinite(v)).sort((a,b)=>a[0].localeCompare(b[0]));
      return {m,latest:values.at(-1),series:values.filter(([d])=>d>=addDays(day,-6))};
    }).sort((a,b)=>(b.latest?.[0]||'').localeCompare(a.latest?.[0]||'')||a.m.title.localeCompare(b.m.title,'ru'));
  }
  function spark(series,m,day){
    if(series.length<2)return '';
    const values=series.map(x=>x[1]), target=typeof m.target==='number'&&Number.isFinite(m.target)?m.target:null;
    const min=Math.min(...values,...(target===null?[]:[target])),max=Math.max(...values,...(target===null?[]:[target]));
    const y=v=>25-(v-min)/(max-min||1)*20;
    const days=Array.from({length:7},(_,i)=>addDays(day,i-6));
    const points=series.map(([d,v])=>[3+days.indexOf(d)*14,y(v)]);
    const segments=points.map((p,i)=>i&&days.indexOf(series[i][0])-days.indexOf(series[i-1][0])===1?'L'+p.join(' '):'M'+p.join(' ')).join(' ');
    return `<svg class="ov-life-spark" viewBox="0 0 90 30" role="img" aria-label="Измерения за последние 7 дней">${target===null?'':`<path d="M3 ${y(target)} H87" class="ov-life-target"/>`}<path d="${segments}" class="ov-life-line"/>${points.map(([x,y])=>`<circle cx="${x}" cy="${y}" r="1.7"/>`).join('')}</svg>`;
  }
  function metricTile({m,latest,series},day,wide){
    const target=typeof m.target==='number'&&Number.isFinite(m.target)?m.target:null;
    const off=latest&&target!==null&&(m.better==='down'?latest[1]>target:latest[1]<target);
    return `<div class="ov-life-metric">${itemLink(m)}<strong>${latest?esc(latest[1])+' '+esc(m.unit||''):'—'}</strong>${wide?spark(series,m,day):''}<small>${latest?esc(dateLabel(latest[0])):'Нет измерений'}${target===null?'':` · цель ${esc(target)}`}</small>${off?'<small class="ov-due">Вне заданной цели</small>':''}</div>`;
  }
  function lifeCard(n,day,wide){
    const ids=mapScope(n), nodes=D.nodes().filter(x=>ids.has(x.id));
    const actions=nodes.filter(x=>x.type==='action'&&x.status==='active').sort(priority);
    const late=actions.filter(x=>x.due&&x.due<day);
    const today=actions.filter(x=>!x.due||x.due===day);
    const completed=nodes.filter(x=>x.type==='action'&&(x.doneDate===day||D.check(day,x.id)?.result==='done'));
    const goals=nodes.filter(x=>x.type==='goal'&&x.status==='active');
    const skills=nodes.filter(x=>x.type==='skill'&&x.status==='active');
    const metrics=mapMetrics(ids,day);
    const notes=[...Object.entries(D.s.journal||{}).map(([date,x])=>({...x,date,kind:'journal'})),...(D.s.discoveries||[]).map(x=>({...x,kind:'discovery'}))].filter(x=>x.date<=day&&x.text&&(x.nodeIds||[]).some(id=>ids.has(id))).sort((a,b)=>b.date.localeCompare(a.date)||(b.t||0)-(a.t||0));
    const note=notes[0], next=late[0]||today[0]||actions[0];
    const label=late.length?`<span class="ov-due">${late.length} просрочено</span>`:'';
    const progress=completed.length+today.filter(x=>!completed.some(c=>c.id===x.id)).length;
    const signal=note?`<button class="ov-text ov-life-note" data-act="${note.kind==='journal'?'journalOpen':'discoveryEdit'}" ${note.kind==='journal'?`data-d="${esc(note.date)}"`:`data-id="${esc(note.id)}"`} title="${esc(note.text)}">${esc(short(note.text,wide?110:55))}</button><small>${note.kind==='journal'?'Заметка':'Открытие'} · ${esc(dateLabel(note.date))}</small>`:'';
    return `<article class="ov-life-card${wide?' ov-life-priority':''}"><div class="ov-life-head"><span class="ov-life-icon" aria-hidden="true">${lifeNodeIcon(n)}</span>${itemLink(n)}${wide?'<span class="ov-life-pin" title="Текущий приоритет">◆</span>':''}${label}</div>
      ${metrics.length?`<div class="ov-life-metrics">${metrics.slice(0,wide?3:1).map(x=>metricTile(x,day,wide)).join('')}</div>`:''}
      ${next?`<div class="ov-life-next">${itemLink(next)}<small>${next.due?esc(dateLabel(next.due)):'Без срока'}</small></div>`:''}
      ${wide&&progress?`<div class="ov-life-progress"><span><i style="width:${100*completed.length/progress}%"></i></span><small>${completed.length} из ${progress} дел</small></div>`:''}
      ${goals.length||skills.length?`<small>${[goals.length?goals.length+' активных целей':'',skills.length?skills.length+' навыков':''].filter(Boolean).join(' · ')}</small>`:''}
      ${signal||(!metrics.length&&!next&&!goals.length&&!skills.length?'<small>Нет связанных данных о состоянии</small>':'')}
    </article>`;
  }
  function mapHtml(day){
    const nodes=mapCandidates().filter(n=>mapMode(n)!=='hidden').sort((a,b)=>Number(mapMode(b)==='priority')-Number(mapMode(a)==='priority')||a.title.localeCompare(b.title,'ru'));
    if(!nodes.length)return `<div class="ov-empty">Выберите сферы и навыки для обзора в настройках.</div>`;
    return `<div class="ov-life-grid">${nodes.map(n=>lifeCard(n,day,mapMode(n)==='priority')).join('')}</div>`;
  }
  // Existing settings page hosts the composition controls; nothing is removed from the graph.
  Views.lifeMapSettings=()=>`<div class="card"><h3>Карта жизни</h3><div class="small muted" style="margin-bottom:10px">Выберите элементы главного экрана и текущие приоритеты. Приоритетные карточки шире и показывают больше информации. Скрытие не удаляет данные.</div>${mapCandidates().map(n=>`<label class="fld row ov-life-setting-row"><span class="ov-life-setting-name"><span class="ov-life-icon" aria-hidden="true">${lifeNodeIcon(n)}</span><span>${esc(n.title)} <small class="muted">· ${esc(TYPES[n.type].short)}</small></span></span><select class="inp sm" style="width:145px" data-ch="lifeMapMode" data-id="${esc(n.id)}">${[['hidden','Не показывать'],['compact','Компактно'],['priority','Приоритет']].map(([v,l])=>`<option value="${v}" ${mapMode(n)===v?'selected':''}>${l}</option>`).join('')}</select></label>`).join('')||'<div class="muted small">Создайте сферу, навык или цель на графе.</div>'}</div>`;
  function metricSignals(day){
    return D.nodes('metric').map(m=>{
      const values=Object.entries(D.s.metricValues[m.id]||{}).filter(([date,v])=>date<=day&&date>=addDays(day,-13)&&Number.isFinite(v)).sort((a,b)=>b[0].localeCompare(a[0]));
      return values.length?{m,latest:values[0],previous:values[1]}:null;
    }).filter(Boolean).sort((a,b)=>b.latest[0].localeCompare(a.latest[0])||priority(a.m,b.m)).slice(0,2);
  }
  Views.overview={
    title:'Обзор',draft:'',
    toolbar(){return `<div class="ov-toolbar">${link('today','День подробнее')}${link('tree','Цели и навыки')}${link('metrics','Метрики')}${link('journal','Журнал')}</div>`;},
    render(){
      const day=todayISO(), ts=tasks(day), done=ts.filter(x=>x.done).length;
      const overdue=ts.filter(x=>!x.done&&x.n.type==='action'&&x.n.due&&x.n.due<day);
      const goals=D.nodes('goal').filter(n=>n.status==='active');
      const orientations=[...goals,...D.nodes('action').filter(n=>n.status==='active'&&n.due>day)].sort(priority);
      const recent=events(day), inbox=sortedInbox(), metrics=metricSignals(day);
      const date=new Intl.DateTimeFormat('ru-RU',{weekday:'long',day:'numeric',month:'long',year:'numeric'}).format(parseISO(day));
      const opening=(D.s.discoveries||[]).filter(x=>x.date===day&&x.text).sort((a,b)=>(b.t||0)-(a.t||0))[0];
      const summary=overdue.length?`Есть просроченные действия: ${overdue.length}.`:
        ts.length?`Выполнено ${done} из ${ts.length} запланированных отметок и действий.`:
        'На сегодня нет запланированных действий и привычек.';
      const goalLate=goals.filter(g=>g.deadline&&g.deadline<day);
      return `<div class="ov-dashboard">
        <header class="ov-hero"><div><h2 class="ov-date">${esc(date.replace(/^./,c=>c.toUpperCase()).replace(/\s*г\.?$/,''))}</h2><p>Общая картина · главное сейчас. ${esc(summary)}${goalLate.length?` Срок прошёл у ${goalLate.length} активных целей.`:''}</p></div><div class="ov-hero-side"><button class="btn sm" id="overviewQuick">Быстрая запись</button><br>${Store.memoryOnly?'Тестовый режим':Store.server?'Локальная база':'Хранилище браузера'}<br>${link('analytics','Анализ периода')}</div></header>
        <div class="ov-layout"><div class="ov-col ov-left">
        <section class="ov-card ov-today"><div class="ov-head"><h3>Сегодня</h3>${link('today','Весь день')}</div>
          <div class="ov-today-body"><div class="ov-tasks">${ts.slice(0,5).map(({n,done,check})=>`<div class="ov-task${done?' completed':''}"><button class="ov-check${done?' checked':''}" data-act="overviewCheck" data-id="${esc(n.id)}" data-r="${done?'':'done'}" aria-label="${done?'Снять отметку':'Отметить выполненным'}" aria-pressed="${done}">${done?'✓':check==='partial'?'½':check==='skip'?'×':''}</button>${itemLink(n)}${!done&&n.due&&n.due<day?'<span class="ov-due">срок прошёл</span>':''}</div>`).join('')||empty('План пока пуст.')}<div class="ov-caption">${ts.length>5?`Показано 5 из ${ts.length} · `:''}${done} выполнено</div></div>
          <div class="ov-focus"><span class="ov-eyebrow">Внимание сейчас</span>${overdue.length?`<div class="ov-focus-title">${itemLink(overdue[0].n)}</div><div class="ov-caption">Просрочено с ${esc(fmtDate(overdue[0].n.due))}</div>`:goalLate.length?`<div class="ov-focus-title">${itemLink([...goalLate].sort(priority)[0])}</div><div class="ov-caption">Срок цели прошёл</div>`:ts.some(x=>!x.done)?`<div class="ov-focus-title">${itemLink(ts.find(x=>!x.done).n)}</div><div class="ov-caption">Первое незавершённое дело по сроку и важности</div>`:empty('Нет выбранного приоритета.')}
          ${metrics.map(({m,latest,previous})=>`<div class="ov-metric"><span>${itemLink(m)} <small>${esc(dateLabel(latest[0]))}</small></span><b>${esc(latest[1])} ${esc(m.unit||'')}</b>${previous?`<small>пред. ${esc(previous[1])} · ${esc(fmtDate(previous[0]))}</small>`:''}</div>`).join('')}</div></div>
          <div class="ov-footer"><button class="btn sm" data-act="overviewPlan">+ План дня</button>${link('metrics','Отметить метрики')}</div></section>
        <section class="ov-card ov-opening"><div class="ov-head"><h3>Открытие дня</h3>${opening?`<button class="ov-link" data-act="discoveryEdit" data-id="${esc(opening.id)}">Открыть →</button>`:`<button class="ov-link" data-act="openDay" data-d="${esc(day)}">Записать →</button>`}</div>
          ${opening?`<button class="ov-text ov-opening-text" data-act="discoveryEdit" data-id="${esc(opening.id)}" title="${esc(opening.text)}">${esc(short(opening.text,220))}</button>`:empty('Сегодня ещё нет записанных открытий.')}</section>
        <section class="ov-card ov-inbox"><div class="ov-head"><h3>Inbox <span>Без категорий</span></h3><button class="ov-link" data-act="inboxAll">Все записи · ${inbox.length} →</button></div>
          <textarea class="inp ov-input" id="overviewInbox" maxlength="20000" rows="3" placeholder="Что пришло в голову?" aria-label="Новая входящая запись">${esc(this.draft)}</textarea>
          <div class="ov-footer">${link('reflection','К рефлексии')}<button class="btn primary" data-act="inboxAdd">Добавить <small>Ctrl+Enter</small></button></div>
          ${inbox.length?`<div class="ov-last-label">Последняя запись</div>${noteRow(inbox[0])}`:''}</section>
        </div><div class="ov-col ov-right">
        <section class="ov-card ov-events"><div class="ov-head"><h3>Ключевые события</h3>${link('journal','Журнал')}</div>
          <div class="ov-caption">Последние записи и зафиксированные изменения · 30 дней</div>
          <div class="ov-timeline">${recent.slice(0,4).map(x=>`<div class="ov-event"><time>${esc(dateLabel(x.date))}</time><i></i><div><span class="ov-eyebrow">${({journal:'Журнал',discovery:'Открытие',change:'Изменение',done:'Выполнено'})[x.kind]}</span><button class="ov-text" data-act="${x.kind==='journal'?'journalOpen':x.kind==='discovery'?'discoveryEdit':x.kind==='change'?'overviewHistory':'sel'}" ${x.kind==='journal'?`data-d="${esc(x.id)}"`:`data-id="${esc(x.id)}"`} title="${esc(x.title)}">${esc(short(x.title,110))}</button></div></div>`).join('')||empty('Пока нет записей за этот период.')}</div></section>
        <section class="ov-card ov-map-card"><div class="ov-head"><h3>Карта жизни</h3><span class="ov-life-links">${link('settings','Настроить')}${link('graph','Открыть граф')}</span></div>${mapHtml(day)}</section>
        <section class="ov-card ov-orient"><div class="ov-head"><h3>Ближайшие ориентиры</h3>${link('tree','Все цели')}</div>
          ${orientations.slice(0,4).map(n=>`<div class="ov-orient-row"><span class="ov-mark">${n.type==='goal'?'◇':'○'}</span>${itemLink(n)}<time class="${actionDue(n)&&actionDue(n)<day?'ov-due':''}">${actionDue(n)?esc(fmtDate(actionDue(n))):'без срока'}</time></div>`).join('')||empty('Активные цели и будущие действия появятся здесь.')}</section>
        </div></div></div>`;
    },
    after(){
      const input=$('#overviewInbox');if(!input)return;
      const quick=$('#overviewQuick');if(quick)quick.onclick=()=>input.focus();
      input.addEventListener('input',()=>{this.draft=input.value;});
      input.addEventListener('keydown',e=>{if((e.ctrlKey||e.metaKey)&&e.key==='Enter'){e.preventDefault();Act.inboxAdd();}});
    }
  };
  Views.knowledge={
    title:'Знания',mode:'discoveries',q:'',
    toolbar(){return `<div class="ov-toolbar"><button class="btn sm ${this.mode==='discoveries'?'on':''}" data-act="knowledgeMode" data-v="discoveries">Открытия</button><button class="btn sm ${this.mode==='inbox'?'on':''}" data-act="knowledgeMode" data-v="inbox">Inbox · ${(D.s.inbox||[]).length}</button>${link('settings','Внешние источники')}</div>`;},
    render(){return `<div class="card knowledge-card"><h3>${this.mode==='inbox'?'Входящие записи':'Все открытия'}</h3><div class="muted small">${this.mode==='inbox'?'Свободные мысли, сохранённые без классификации.':'Накопленные открытия за всё время.'}</div><input class="inp" id="knowledgeSearch" placeholder="Поиск по тексту…" value="${esc(this.q)}"><div id="knowledgeItems">${this.items()}</div></div>`;},
    items(){
      const q=norm(this.q);
      if(this.mode==='inbox'){
        const items=sortedInbox().filter(x=>!q||norm(x.text).includes(q));
        return items.map(x=>`<div class="entry knowledge-note"><div class="small muted">${esc(fmtTime(x.t))}</div><div>${esc(x.text)}</div><button class="btn sm ghost" data-act="inboxEdit" data-id="${esc(x.id)}">Открыть / изменить</button></div>`).join('')||empty('Записи не найдены.');
      }
      const items=[...(D.s.discoveries||[])].filter(x=>!q||norm([x.text,x.source,x.application,...(x.nodeIds||[]).map(id=>D.node(id)?.title||'')].join(' ')).includes(q)).sort((a,b)=>b.date.localeCompare(a.date)||b.t-a.t);
      return items.map(x=>discoveryEntry(x,true)).join('')||empty('Открытия не найдены.');
    },
    after(){const el=$('#knowledgeSearch');if(el)el.addEventListener('input',()=>{this.q=el.value;$('#knowledgeItems').innerHTML=this.items();});}
  };
})();
