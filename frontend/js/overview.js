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
  function overviewMap(){
    const nodes=D.nodes(), spheres=nodes.filter(n=>n.type==='sphere').sort((a,b)=>a.title.localeCompare(b.title,'ru'));
    const roots=nodes.filter(n=>!D.parent(n.id)&&!['metric','habit','action','sphere'].includes(n.type)).sort(priority);
    const picked=[], ids=new Set();
    function pick(n){if(n&&!ids.has(n.id)&&picked.length<8){picked.push(n);ids.add(n.id);}}
    for(const n of spheres.slice(0,6))pick(n);
    for(const n of spheres)pick(D.children(n.id).filter(Boolean).filter(x=>!x.archived).sort(priority)[0]);
    for(const n of roots)pick(n);
    for(const n of nodes)pick(n);
    const positions=new Map(picked.map((n,i)=>[n.id,{x: i%2===0?25:75,y:(Math.floor(i/2)+0.5)*100/Math.ceil(picked.length/2)}]));
    const edges=D.edges().filter(e=>ids.has(e.source)&&ids.has(e.target));
    return {picked,positions,edges,total:nodes.length};
  }
  function mapHtml(){
    const m=overviewMap();
    if(!m.picked.length)return empty('Пока нет элементов. Начните с карты жизни.');
    const lines=m.edges.map(e=>{const a=m.positions.get(e.source),b=m.positions.get(e.target);return `<line x1="${a.x}" y1="${a.y}" x2="${b.x}" y2="${b.y}" class="${e.type==='influences'&&e.weight<0?'ov-negative':''}"><title>${esc(EDGE_TYPES[e.type]?.label||e.type)}</title></line>`;}).join('');
    return `<div class="ov-map" style="--map-rows:${Math.ceil(m.picked.length/2)}"><svg viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true">${lines}</svg>${m.picked.map(n=>{const p=m.positions.get(n.id);return `<button class="ov-map-node${n.type==='sphere'?' root':''}" data-act="sel" data-id="${esc(n.id)}" style="left:${p.x}%;top:${p.y}%" title="${esc(n.title)} · ${esc(TYPES[n.type].label)}"><span>${TYPES[n.type].icon}</span>${esc(n.title)}</button>`;}).join('')}</div><div class="ov-caption">${m.picked.length} из ${m.total} элементов · ${m.edges.length} связей в этом фрагменте</div>`;
  }
  function metricSignals(day){
    return D.nodes('metric').map(m=>{
      const values=Object.entries(D.s.metricValues[m.id]||{}).filter(([date,v])=>date<=day&&date>=addDays(day,-13)&&Number.isFinite(v)).sort((a,b)=>b[0].localeCompare(a[0]));
      return values.length?{m,latest:values[0],previous:values[1]}:null;
    }).filter(Boolean).sort((a,b)=>b.latest[0].localeCompare(a.latest[0])||priority(a.m,b.m)).slice(0,2);
  }
  Views.overview={
    title:'Обзор',draft:'',
    toolbar(){return `<div class="ov-toolbar">${link('today','День подробнее')}${link('tree','Цели и навыки')}${link('metrics','Метрики')}</div>`;},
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
          <div class="ov-footer"><span class="ov-caption">Без категорий и обязательных связей</span><button class="btn primary" data-act="inboxAdd">Добавить <small>Ctrl+Enter</small></button></div>
          ${inbox.length?`<div class="ov-last-label">Последняя запись</div>${noteRow(inbox[0])}`:''}</section>
        </div><div class="ov-col ov-right">
        <section class="ov-card ov-events"><div class="ov-head"><h3>Ключевые события</h3>${link('journal','Журнал')}</div>
          <div class="ov-caption">Последние записи и зафиксированные изменения · 30 дней</div>
          <div class="ov-timeline">${recent.slice(0,4).map(x=>`<div class="ov-event"><time>${esc(dateLabel(x.date))}</time><i></i><div><span class="ov-eyebrow">${({journal:'Журнал',discovery:'Открытие',change:'Изменение',done:'Выполнено'})[x.kind]}</span><button class="ov-text" data-act="${x.kind==='journal'?'journalOpen':x.kind==='discovery'?'discoveryEdit':x.kind==='change'?'overviewHistory':'sel'}" ${x.kind==='journal'?`data-d="${esc(x.id)}"`:`data-id="${esc(x.id)}"`} title="${esc(x.title)}">${esc(short(x.title,110))}</button></div></div>`).join('')||empty('Пока нет записей за этот период.')}</div></section>
        <section class="ov-card ov-map-card"><div class="ov-head"><h3>Карта жизни</h3>${link('graph','Открыть граф')}</div>${mapHtml()}</section>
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
