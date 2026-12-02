/* Главный экран: проекция реальных данных, без новых оценок жизни. */
(function(){
  "use strict";
  const link=(v,label)=>`<a href="#${v}" data-act="view" data-v="${v}" data-lg-icon="${v}">${esc(label)} →</a>`;
  const empty=(text)=>`<div class="ov-empty">${esc(text)}</div>`;
  const sortedInbox=()=>[...(D.s.inbox||[])].sort((a,b)=>b.t-a.t||b.id.localeCompare(a.id));
  const short=(s,n=140)=>String(s||'').length>n?String(s).slice(0,n).trimEnd()+'…':String(s||'');
  const actionDue=n=>n.type==='goal'?n.deadline:n.due;
  const priority=(a,b)=>(actionDue(a)||'9999-12-31').localeCompare(actionDue(b)||'9999-12-31')||(b.importance||0)-(a.importance||0)||a.title.localeCompare(b.title,'ru');
  const itemLink=(n,text=n.title)=>`<button class="ov-text" data-act="sel" data-id="${esc(n.id)}" title="${esc(n.title)}">${esc(text)}</button>`;
  const noteRow=item=>`<div class="ov-note">${recordGlyph(item.type,'lg-glyph lg-glyph-small')}<button class="ov-text" data-act="inboxEdit" data-id="${esc(item.id)}" title="Открыть входящую запись">${esc(short(item.text,125))}</button><time>${esc(fmtTime(item.t))}</time></div>`;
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
    for(const x of D.s.inbox||[])add(recordDate(x),x.text,'record',x.id,x.t);
    for(const n of D.nodes()){
      for(const h of n.semanticHistory||[]) add(h.date,`${n.title}: ${h.after}`,'change',n.id,h.t);
      if(n.type==='action'&&n.doneDate)add(n.doneDate,n.title,'done',n.id,D.check(n.doneDate,n.id)?.t||0);
    }
    return out.sort((a,b)=>b.date.localeCompare(a.date)||b.t-a.t||a.title.localeCompare(b.title,'ru'));
  }
  // Map cards are projections of existing nodes; priority is explicitly chosen by the user.
  const lifeNodeIcon=n=>LGRIcons.node(n,'ov-life-glyph');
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
    const notes=[...Object.entries(D.s.journal||{}).map(([date,x])=>({...x,date,kind:'journal'})),...(D.s.discoveries||[]).map(x=>({...x,kind:'discovery'})),...(D.s.inbox||[]).map(x=>({...x,date:recordDate(x),kind:'record'}))].filter(x=>x.date<=day&&x.text&&(x.nodeIds||[]).some(id=>ids.has(id))).sort((a,b)=>b.date.localeCompare(a.date)||(b.t||0)-(a.t||0));
    const note=notes[0], next=late[0]||today[0]||actions[0];
    const label=late.length?`<span class="ov-due">${late.length} просрочено</span>`:'';
    const progress=completed.length+today.filter(x=>!completed.some(c=>c.id===x.id)).length;
    const signal=note?`<button class="ov-text ov-life-note" data-act="${note.kind==='journal'?'journalOpen':note.kind==='record'?'inboxEdit':'discoveryEdit'}" ${note.kind==='journal'?`data-d="${esc(note.date)}"`:`data-id="${esc(note.id)}"`} title="${esc(note.text)}">${esc(short(note.text,wide?110:55))}</button><small>${note.kind==='discovery'?'Открытие':'Запись'} · ${esc(dateLabel(note.date))}</small>`:'';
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
  Views.lifeMapSettings=()=>`<div class="card"><h3 data-lg-icon="map">Карта жизни</h3><div class="small muted" style="margin-bottom:10px">Выберите элементы главного экрана и текущие приоритеты. Приоритетные карточки шире и показывают больше информации. Скрытие не удаляет данные.</div>${mapCandidates().map(n=>`<label class="fld row ov-life-setting-row"><span class="ov-life-setting-name"><span class="ov-life-icon" aria-hidden="true">${lifeNodeIcon(n)}</span><span>${esc(n.title)} <small class="muted">· ${esc(TYPES[n.type].short)}</small></span></span><select class="inp sm" style="width:145px" data-ch="lifeMapMode" data-id="${esc(n.id)}">${[['hidden','Не показывать'],['compact','Компактно'],['priority','Приоритет']].map(([v,l])=>`<option value="${v}" ${mapMode(n)===v?'selected':''}>${l}</option>`).join('')}</select></label>`).join('')||'<div class="muted small">Создайте сферу, навык или цель на графе.</div>'}</div>`;
  // Fixed daily indicators. Never infer health from a sphere, mood or other measurements.
  const dailyIndicators=[
    {key:'productivity',title:'Продуктивность',icon:'development',names:['продуктивность','уровень продуктивности','оценка продуктивности']},
    {key:'health',title:'Здоровье',icon:'health',names:['здоровье','самочувствие','оценка здоровья','уровень здоровья','состояние здоровья','общее самочувствие']}
  ];
  function dailyIndicator(spec,day){
    const candidates=D.nodes('metric');
    let m=null,ambiguous=false;
    for(const name of spec.names){
      const matches=candidates.filter(n=>norm(n.title||'').trim()===name);
      if(matches.length===1){m=matches[0];break;}
      if(matches.length>1){ambiguous=true;break;}
    }
    const header=`<div class="ov-indicator-head">${LGRIcons.glyph(spec.icon,'lg-glyph lg-glyph-small')}${m?itemLink(m,spec.title):esc(spec.title)}</div>`;
    if(!m)return `<div class="ov-indicator" data-indicator="${spec.key}">${header}<strong>—</strong><small>${ambiguous?'Несколько одноимённых метрик':'Метрика не создана'}</small></div>`;
    const days=Array.from({length:7},(_,i)=>addDays(day,i-6));
    const series=days.map(d=>[d,D.metricVal(m.id,d)]).filter(([,v])=>Number.isFinite(v));
    const value=D.metricVal(m.id,day),hasToday=Number.isFinite(value);
    const latest=Object.entries(D.s.metricValues[m.id]||{}).filter(([d,v])=>d<day&&Number.isFinite(v)).sort((a,b)=>b[0].localeCompare(a[0]))[0];
    const scale=m.kind==='scale'&&series.every(([,v])=>v>=1&&v<=10), bool=m.kind==='bool'&&series.every(([,v])=>v===0||v===1);
    const fixed=scale||bool, low=scale?1:0, high=scale?10:1;
    const values=series.map(x=>x[1]), min=fixed?low:Math.min(...values),max=fixed?high:Math.max(...values);
    const y=v=>max===min?17:29-(v-min)/(max-min)*25;
    const points=series.map(([d,v])=>[6+days.indexOf(d)*14,y(v),d,v]);
    const line=points.map((p,i)=>i&&days.indexOf(p[2])-days.indexOf(points[i-1][2])===1?'L'+p[0]+' '+p[1]:'M'+p[0]+' '+p[1]).join(' ');
    const graph=series.length?`<svg class="ov-indicator-plot" viewBox="0 0 96 34" role="img" aria-label="${esc(spec.title+': '+series.map(([d,v])=>fmtDate(d)+' — '+v).join('; '))}"><path class="ov-indicator-axis" d="M6 4H90M6 29H90"/><path class="ov-indicator-line" d="${line}"/>${points.map(([x,yy,d,v])=>`<circle class="${d===day?'is-today':''}" cx="${x}" cy="${yy}" r="${d===day?2.8:1.9}"><title>${esc(fmtDate(d)+': '+v+(m.unit?' '+m.unit:''))}</title></circle>`).join('')}</svg>`:'';
    const display=hasToday?String(value):'—';
    const unit=hasToday?(scale?'/ 10':bool?'':m.unit||''):'';
    return `<div class="ov-indicator" data-indicator="${spec.key}">${header}<div class="ov-indicator-reading"><strong>${esc(display)}</strong><small>${esc(unit)}</small></div>${graph||'<div class="ov-indicator-no-plot">Нет данных за 7 дней</div>'}<small class="ov-indicator-caption">${hasToday?'Сегодня':latest?'Нет отметки сегодня · '+esc(fmtDate(latest[0]))+': '+esc(latest[1]):'Нет отметки сегодня'}${m.title!==spec.title?' · '+esc(m.title):''}</small></div>`;
  }
  const dailyIndicatorHtml=day=>`<div class="ov-daily-indicators" aria-label="Продуктивность и здоровье">${dailyIndicators.map(spec=>dailyIndicator(spec,day)).join('')}</div>`;
  Views.overview={
    title:'Обзор',draft:'',
    toolbar(){return `<div class="ov-toolbar">${link('today','День подробнее')}${link('tree','Цели и навыки')}${link('metrics','Метрики')}${link('journal','Журнал')}</div>`;},
    render(){
      const day=todayISO(), ts=tasks(day), done=ts.filter(x=>x.done).length;
      const overdue=ts.filter(x=>!x.done&&x.n.type==='action'&&x.n.due&&x.n.due<day);
      const goals=D.nodes('goal').filter(n=>n.status==='active');
      const recent=events(day), inbox=sortedInbox();
      const date=new Intl.DateTimeFormat('ru-RU',{weekday:'long',day:'numeric',month:'long',year:'numeric'}).format(parseISO(day));
      const opening=[...(D.s.discoveries||[]).map(x=>({...x,kind:'discovery'})),...(D.s.inbox||[]).filter(x=>x.type==='discovery').map(x=>({...x,date:recordDate(x),kind:'record'}))].filter(x=>x.date===day&&x.text).sort((a,b)=>(b.t||0)-(a.t||0))[0];
      const summary=overdue.length?`Есть просроченные действия: ${overdue.length}.`:
        ts.length?`Выполнено ${done} из ${ts.length} запланированных отметок и действий.`:
        'На сегодня нет запланированных действий и привычек.';
      const goalLate=goals.filter(g=>g.deadline&&g.deadline<day);
      return `<div class="ov-dashboard">
        <header class="ov-hero"><div><h2 class="ov-date">${esc(date.replace(/^./,c=>c.toUpperCase()).replace(/\s*г\.?$/,''))}</h2><p>Общая картина · главное сейчас. ${esc(summary)}${goalLate.length?` Срок прошёл у ${goalLate.length} активных целей.`:''}</p></div><div class="ov-hero-side"><button class="btn sm" id="overviewQuick">Быстрая запись</button><br>${Store.memoryOnly?'Тестовый режим':Store.server?'Локальная база':'Хранилище браузера'}<br>${link('analytics','Анализ периода')}</div></header>
        <div class="ov-layout"><div class="ov-col ov-left">
        <section class="ov-card ov-today"><div class="ov-head"><h3 data-lg-icon="today">Сегодня</h3>${link('today','Весь день')}</div>
          <div class="ov-today-body"><div class="ov-tasks">${ts.slice(0,5).map(({n,done,check})=>`<div class="ov-task${done?' completed':''}"><button class="ov-check${done?' checked':''}" data-act="overviewCheck" data-id="${esc(n.id)}" data-r="${done?'':'done'}" aria-label="${done?'Снять отметку':'Отметить выполненным'}" aria-pressed="${done}">${done?'✓':check==='partial'?'½':check==='skip'?'×':''}</button>${itemLink(n)}${!done&&n.due&&n.due<day?'<span class="ov-due">срок прошёл</span>':''}</div>`).join('')||empty('План пока пуст.')}<div class="ov-caption">${ts.length>5?`Показано 5 из ${ts.length} · `:''}${done} выполнено</div></div>
          <div class="ov-focus"><span class="ov-eyebrow">Внимание сейчас</span>${overdue.length?`<div class="ov-focus-title">${itemLink(overdue[0].n)}</div><div class="ov-caption">Просрочено с ${esc(fmtDate(overdue[0].n.due))}</div>`:goalLate.length?`<div class="ov-focus-title">${itemLink([...goalLate].sort(priority)[0])}</div><div class="ov-caption">Срок цели прошёл</div>`:ts.some(x=>!x.done)?`<div class="ov-focus-title">${itemLink(ts.find(x=>!x.done).n)}</div><div class="ov-caption">Первое незавершённое дело по сроку и важности</div>`:empty('Нет выбранного приоритета.')}
          </div></div>
          ${dailyIndicatorHtml(day)}
          <div class="ov-footer ov-plan-actions"><div class="row day-plan-actions">${dayCreateButton(day)}<button class="btn sm" data-act="overviewPlan">+ План дня</button></div>${link('metrics','Отметить метрики')}</div></section>
        <section class="ov-card ov-opening"><div class="ov-head"><h3 data-lg-icon="discovery">Открытие дня</h3>${opening?`<button class="ov-link" data-act="${opening.kind==='record'?'inboxEdit':'discoveryEdit'}" data-id="${esc(opening.id)}">Открыть →</button>`:`<button class="ov-link" data-act="recordNewDiscovery" data-d="${esc(day)}">Записать →</button>`}</div>
          ${opening?`<button class="ov-text ov-opening-text" data-act="${opening.kind==='record'?'inboxEdit':'discoveryEdit'}" data-id="${esc(opening.id)}" title="${esc(opening.text)}">${esc(short(opening.text,220))}</button>`:empty('Сегодня ещё нет записанных открытий.')}</section>
        <section class="ov-card ov-inbox"><div class="ov-head"><h3 data-lg-icon="inbox">Быстрая запись</h3><button class="ov-link" data-act="inboxAll">Все записи · ${inbox.length} →</button></div>
          <textarea class="inp ov-input" id="overviewInbox" maxlength="20000" rows="3" placeholder="Что пришло в голову?" aria-label="Новая входящая запись">${esc(this.draft)}</textarea>
          <div class="ov-footer">${link('reflection','К рефлексии')}<button class="btn primary" data-act="inboxAdd">Добавить <small>Ctrl+Enter</small></button></div>
          ${inbox.length?`<div class="ov-last-label">Последняя запись</div>${noteRow(inbox[0])}`:''}</section>
        </div><div class="ov-col ov-right">
        <section class="ov-card ov-events"><div class="ov-head"><h3 data-lg-icon="events">Ключевые события</h3>${link('journal','Журнал')}</div>
          <div class="ov-caption">Последние записи и зафиксированные изменения · 30 дней</div>
          <div class="ov-timeline">${recent.slice(0,4).map(x=>`<div class="ov-event"><time>${esc(dateLabel(x.date))}</time><i></i><div><span class="ov-eyebrow">${({journal:'Журнал',discovery:'Открытие',record:'Запись',change:'Изменение',done:'Выполнено'})[x.kind]}</span><button class="ov-text" data-act="${x.kind==='journal'?'journalOpen':x.kind==='discovery'?'discoveryEdit':x.kind==='record'?'inboxEdit':x.kind==='change'?'overviewHistory':'sel'}" ${x.kind==='journal'?`data-d="${esc(x.id)}"`:`data-id="${esc(x.id)}"`} title="${esc(x.title)}">${esc(short(x.title,110))}</button></div></div>`).join('')||empty('Пока нет записей за этот период.')}</div></section>
        <section class="ov-card ov-map-card"><div class="ov-head"><h3 data-lg-icon="map">Карта жизни</h3><span class="ov-life-links">${link('settings','Настроить')}${link('graph','Открыть граф')}</span></div>${mapHtml(day)}</section>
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
    toolbar(){return `<div class="ov-toolbar"><button class="btn sm ${this.mode==='discoveries'?'on':''}" data-act="knowledgeMode" data-v="discoveries">Открытия</button><button class="btn sm ${this.mode==='inbox'?'on':''}" data-act="knowledgeMode" data-v="inbox" >Записи · ${(D.s.inbox||[]).length}</button>${link('settings','Внешние источники')}</div>`;},
    render(){return `<div class="card knowledge-card"><h3 data-lg-icon="${this.mode==='inbox'?'inbox':'discovery'}">${this.mode==='inbox'?'Все записи':'Все открытия'}</h3><div class="muted small">${this.mode==='inbox'?'Личные записи с необязательной категорией и связями.':'Накопленные открытия за всё время.'}</div><input class="inp" id="knowledgeSearch" placeholder="Поиск по тексту…" value="${esc(this.q)}"><div id="knowledgeItems">${this.items()}</div></div>`;},
    items(){
      const q=norm(this.q);
      if(this.mode==='inbox'){
        const items=sortedInbox().filter(x=>!q||norm(x.text).includes(q));
        return items.map(recordRow).join('')||empty('Записи не найдены.');
      }
      const items=[...(D.s.discoveries||[])].filter(x=>!q||norm([x.text,x.source,x.application,...(x.nodeIds||[]).map(id=>D.node(id)?.title||'')].join(' ')).includes(q)).sort((a,b)=>b.date.localeCompare(a.date)||b.t-a.t);
      return [...items.map(x=>({date:x.date,t:x.t,html:discoveryEntry(x,true)})),...sortedInbox().filter(x=>x.type==='discovery'&&(!q||norm(x.text).includes(q))).map(x=>({date:recordDate(x),t:x.t,html:recordRow(x)}))].sort((a,b)=>b.date.localeCompare(a.date)||b.t-a.t).map(x=>x.html).join('')||empty('Открытия не найдены.');
    },
    after(){const el=$('#knowledgeSearch');if(el)el.addEventListener('input',()=>{this.q=el.value;$('#knowledgeItems').innerHTML=this.items();});}
  };
})();
