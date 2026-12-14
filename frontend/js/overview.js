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
    const validDate=date=>typeof date==='string'&&/^\d{4}-\d{2}-\d{2}$/.test(date)&&iso(parseISO(date))===date;
    const add=(date,title,kind,id,t=0,meta={})=>{
      if(!validDate(date)||date<cutoff||date>day||typeof title!=='string'||!title.trim())return;
      const stamp=Number(t);
      out.push({date,title,kind,id,t:Number.isFinite(stamp)?stamp:0,...meta});
    };
    for(const [date,j] of Object.entries(D.s.journal||{}))
      add(date,j?.text,'journal',date,j?.t,{label:'Запись в журнале',icon:'journal'});
    for(const x of generalDiscoveries())
      add(x.date,x.text,'discovery',x.id,x.t,{label:'Открытие',icon:'discovery'});
    for(const x of D.s.inbox||[]){
      const type=recordType(x.type);
      const label=JOURNAL_TYPES[type]||JOURNAL_TYPES.entry;
      add(recordDate(x),x.text,'record',x.id,x.t,{
        label:label.charAt(0).toLocaleUpperCase('ru-RU')+label.slice(1),
        icon:RECORD_ICONS[type]||'inbox',
        tone:type==='error'?'error':''
      });
    }
    for(const n of D.nodes()){
      for(const h of n.semanticHistory||[])
        add(h.date,`${n.title}: ${h.after}`,'change',n.id,h.t,{label:'Смысловое изменение',icon:'history'});
      for(const h of n.deadlineHistory||[]){
        const date=h.changedOn||(h.changedAt?iso(new Date(h.changedAt)):'');
        const from=h.from?fmtDateY(h.from):'не установлен';
        const to=h.to?fmtDateY(h.to):'снят';
        const label=!h.from?'Срок установлен':!h.to?'Срок снят':'Срок перенесён';
        add(date,`${n.title}: ${from} → ${to}`,'deadline',n.id,h.changedAt||0,{label,icon:'goal'});
      }
      if(n.type==='action'&&n.doneDate)
        add(n.doneDate,n.title,'done',n.id,D.check(n.doneDate,n.id)?.t||0,{label:'Выполнено',icon:'action'});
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
    const notes=[...Object.entries(D.s.journal||{}).map(([date,x])=>({...x,date,kind:'journal'})),...generalDiscoveries().map(x=>({...x,kind:'discovery'})),...(D.s.inbox||[]).map(x=>({...x,date:recordDate(x),kind:'record'}))].filter(x=>x.date<=day&&x.text&&(x.nodeIds||[]).some(id=>ids.has(id))).sort((a,b)=>b.date.localeCompare(a.date)||(b.t||0)-(a.t||0));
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
    const limit=nodes.length>5?4:5;
    const shown=nodes.slice(0,limit);
    return `<div class="ov-life-grid">${shown.map(n=>lifeCard(n,day,mapMode(n)==='priority')).join('')}${nodes.length>limit?`<div class="ov-life-more">Ещё ${nodes.length-limit} элементов · ${link('settings','настроить список')}</div>`:''}</div>`;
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
  function goalDeadlineHtml(goal,day){
    if(!goal.deadline)return '<span class="ov-goal-deadline no-date">Срок не задан</span>';
    if(goal.deadline<day)return `<span class="ov-goal-deadline late">Просрочена на ${diffDays(goal.deadline,day)} дн. · ${esc(fmtDateY(goal.deadline))}</span>`;
    if(goal.deadline===day)return '<span class="ov-goal-deadline today">Срок сегодня</span>';
    return `<span class="ov-goal-deadline future">Срок: ${esc(fmtDateY(goal.deadline))}</span>`;
  }
  function goalsHtml(goals,day){
    if(!goals.length)return empty('Пока нет открытых целей.');
    return `<div class="ov-goal-list">${goals.map(g=>{
      const p=Analytics.progress(g.id);
      const state=g.status==='paused'?'<span class="ov-goal-state paused">На паузе</span>':g.status==='idea'?'<span class="ov-goal-state idea">Идея</span>':'';
      return `<article class="ov-goal-row">
        <div class="ov-goal-head">${itemLink(g)}${state}</div>
        <div class="ov-goal-meta">${goalDeadlineHtml(g,day)}</div>
        <div class="ov-goal-progress">${p?`<span class="bar" title="${pct(p.value)}"><i style="width:${Math.round((p.value||0)*100)}%;background:${D.color(g.id)}"></i></span><span class="small muted">${pct(p.value)}</span>`:'<span class="small muted">Прогресс не рассчитывается</span>'}</div>
      </article>`;
    }).join('')}</div>`;
  }

  // Display-only placement metadata from earlier versions is still respected.
  const overviewMeta=id=>(D.s.settings.overviewItems||{})[id]||{};
  const recordHorizon=(item,day)=>{
    const selected=overviewMeta(item.id).horizon;
    if(['now','soon','long'].includes(selected))return selected;
    // A date alone does not establish relevance or intent: unclassified thoughts stay in Inbox.
    return 'inbox';
  };
  const actionHorizon=(node,day)=>{
    const selected=overviewMeta(node.id).horizon;
    if(['now','soon','long','inbox'].includes(selected))return selected;
    if(node.due&&node.due<=day)return 'now';
    return 'soon';
  };
  const ovHabitRow=(node,day)=>{
    const result=D.check(day,node.id)?.result||'';
    const state=result==='done'?'✓':result==='partial'?'½':result==='skip'?'×':'○';
    const stateClass=result==='done'?'done':result==='partial'?'partial':result==='skip'?'skip':'pending';
    const label=result==='done'?'Отмечено':result==='partial'?'Частично':result==='skip'?'Пропущено':'Пока без отметки';
    const adherence=Analytics.adherence(node.id,28,day);
    const details=[];
    if(adherence)details.push('Регулярность '+pct(adherence.rate));
    if(adherence?.streak>1)details.push('серия '+adherence.streak);
    if(node.schedule?.mode==='perWeek'){
      let count=0;
      const weekStart=addDays(day,-(weekday(day)-1));
      for(let i=0;i<7;i++)if(D.check(addDays(weekStart,i),node.id)?.result==='done')count++;
      details.push(count+' из '+node.schedule.n+' за неделю');
    }
    return '<button type="button" class="ov-habit-readonly" data-act="sel" data-id="'+esc(node.id)+'" title="Открыть свойства">'+
      '<span class="ov-habit-state '+stateClass+'" aria-hidden="true">'+state+'</span>'+
      '<span class="ov-habit-info"><b>'+esc(node.title)+'</b><small>'+esc(details.join(' · ')||label)+'</small></span></button>';
  };
  const ovRecordCard=(item,day)=>{
    const type=recordType(item.type);
    const nodes=(item.nodeIds||[]).map(id=>D.node(id)).filter(Boolean);
    const attr='data-id="'+esc(item.id)+'"';
    const linked=nodes.length
      ? '<span class="ov-record-related"><span class="ov-record-related-label">Связано</span><span class="ov-record-related-names">'+nodes.map(n=>esc(n.title)).join(' · ')+'</span></span>'
      : '';
    return '<article class="ov-intention-card ov-record-card">'+
      '<button type="button" class="ov-record-open" data-act="inboxEdit" '+attr+' title="'+esc(item.text)+'">'+
      '<span class="ov-intention-meta"><span>'+esc(JOURNAL_TYPES[type]||'запись')+'</span><time>'+esc(dateLabel(recordDate(item)))+'</time></span>'+
      '<span class="ov-record-content">'+recordGlyph(type,'lg-glyph ov-record-icon')+'<span class="ov-record-text">'+esc(short(item.text,190))+'</span></span>'+linked+'</button></article>';
  };
  const ovDiscoveryCard=(item,day)=>{
    const nodes=(item.nodeIds||[]).map(id=>D.node(id)).filter(Boolean);
    const attr='data-id="'+esc(item.id)+'"';
    const linked=nodes.length
      ? '<span class="ov-record-related"><span class="ov-record-related-label">Связано</span><span class="ov-record-related-names">'+nodes.map(n=>esc(n.title)).join(' · ')+'</span></span>'
      : '';
    return '<article class="ov-intention-card ov-record-card ov-discovery-card">'+
      '<button type="button" class="ov-record-open" data-act="discoveryEdit" '+attr+' title="'+esc(item.text)+'">'+
      '<span class="ov-intention-meta"><span>Открытие / инсайт</span><time>'+esc(dateLabel(item.date))+'</time></span>'+
      '<span class="ov-record-content">'+recordGlyph('discovery','lg-glyph ov-record-icon')+'<span class="ov-record-text">'+esc(short(item.text,190))+'</span></span>'+
      (item.source?'<span class="ov-record-detail">Источник: '+esc(short(item.source,100))+'</span>':'')+
      (item.application?'<span class="ov-record-detail">Применение: '+esc(short(item.application,120))+'</span>':'')+
      linked+'</button></article>';
  };
  const ovThoughtCard=(entry,day)=>entry.kind==='discovery'?ovDiscoveryCard(entry.item,day):ovRecordCard(entry.item,day);

  const ovActionCard=(node,day)=>{
    const late=node.due&&node.due<day;
    const dueLabel=!node.due?'Без срока':late?'Просрочено · '+fmtDate(node.due):node.due===day?'Сегодня':fmtDate(node.due);
    const result=D.check(day,node.id)?.result||(node.doneDate===day?'done':'');
    const stateLabel=result==='done'?'Выполнено':result==='partial'?'Частично':result==='skip'?'Пропущено':'';
    const state=stateLabel?'<span class="ov-action-state '+esc(result)+'">'+esc(stateLabel)+'</span>':'';
    const parent=D.parent(node.id);
    return '<article class="ov-intention-card ov-action-card">'+
      '<button type="button" class="ov-node-open ov-action-open" data-act="sel" data-id="'+esc(node.id)+'" title="Открыть запись">'+
      '<span class="ov-action-info"><span class="ov-node-title">'+esc(node.title)+'</span>'+
      '<small class="'+(late?'ov-due':'')+'">'+esc(dueLabel)+(parent&&parent.type==='goal'?' · '+esc(parent.title):'')+'</small></span>'+state+
      '</button></article>';
  };
  const ovGoalCard=(goal,day)=>{
    const progress=Analytics.progress(goal.id);
    const state=goal.status==='paused'?'На паузе':goal.status==='idea'?'Идея':'';
    const progressHtml=progress?
      '<span class="bar" title="'+pct(progress.value)+'"><i style="width:'+Math.round((progress.value||0)*100)+'%;background:'+D.color(goal.id)+'"></i></span><span class="small muted">'+pct(progress.value)+'</span>':
      '<span class="small muted">Прогресс не рассчитывается</span>';
    return '<article class="ov-goal-row ov-goal-item">'+
      '<button type="button" class="ov-node-open ov-goal-open" data-act="sel" data-id="'+esc(goal.id)+'" title="Открыть запись">'+
      '<span class="ov-goal-title-row"><span class="ov-node-title">'+esc(goal.title)+'</span>'+
      (state?'<span class="ov-goal-status">'+esc(state)+'</span>':'')+'</span>'+
      '<span class="ov-goal-meta ov-goal-deadline">'+goalDeadlineHtml(goal,day)+'</span>'+
      '<span class="ov-goal-progress">'+progressHtml+'</span></button></article>';
  };
  const overviewSort=(a,b)=>
    (a.due||a.deadline||'9999-12-31').localeCompare(b.due||b.deadline||'9999-12-31')||
    a.title.localeCompare(b.title,'ru');
  const ovEvent=(item)=>{
    const act=item.kind==='journal'?'journalOpen':item.kind==='discovery'?'discoveryEdit':
      item.kind==='record'?'inboxEdit':['change','deadline'].includes(item.kind)?'overviewHistory':'sel';
    const attr=item.kind==='journal'?'data-d="'+esc(item.id)+'"':'data-id="'+esc(item.id)+'"';
    const label=item.label||'Событие';
    const icon=item.icon||'events';
    const time=Number(item.t)>0?fmtTime(item.t):'';
    return '<article class="ov-event ov-event-'+esc(item.kind)+(item.tone?' ov-event-tone-'+esc(item.tone):'')+'">'+
      '<time class="ov-event-date" datetime="'+esc(item.date)+'">'+esc(dateLabel(item.date))+'</time>'+
      '<span class="ov-event-mark">'+LGRIcons.glyph(icon,'ov-event-glyph')+'</span>'+
      '<div class="ov-event-main"><div class="ov-event-meta"><span class="ov-event-kind">'+esc(label)+'</span>'+
      (time?'<time class="ov-event-time">'+esc(time)+'</time>':'')+'</div>'+
      '<button class="ov-event-title" data-act="'+act+'" '+attr+' title="'+esc(item.title)+'">'+esc(short(item.title,116))+'</button></div></article>';
  };

  // Compact 24×12 dashboard grid. The four cards occupy the entire grid:
  // capture 9×4, quick action 5×4, goals 14×8, inbox 10×12.
  const overviewBlockIds=['quick-entry','quick-action','goals','inbox'];
  const overviewBlockSizes={
    'quick-entry':[9,3],
    'quick-action':[5,3],
    goals:[14,9],
    inbox:[10,12]
  };
  const overviewBlockOrder=()=>{
    const saved=Array.isArray(D.s.settings.overviewLayout)?D.s.settings.overviewLayout:[];
    const valid=saved.filter((id,i)=>overviewBlockIds.includes(id)&&saved.indexOf(id)===i);
    return [...valid,...overviewBlockIds.filter(id=>!valid.includes(id))];
  };
  function overviewGridPlacement(order){
    const occupied=Array(12).fill(0), placed={};
    function place(index){
      if(index===order.length)return true;
      const id=order[index], size=overviewBlockSizes[id];
      if(!size)return false;
      const [width,height]=size, baseMask=(1<<width)-1;
      for(let y=0;y<=12-height;y++){
        for(let x=0;x<=24-width;x++){
          const mask=baseMask<<x;
          let free=true;
          for(let row=y;row<y+height;row++){
            if(occupied[row]&mask){free=false;break;}
          }
          if(!free)continue;
          for(let row=y;row<y+height;row++)occupied[row]|=mask;
          placed[id]={x,y,width,height};
          if(place(index+1))return true;
          for(let row=y;row<y+height;row++)occupied[row]&=~mask;
          delete placed[id];
        }
      }
      return false;
    }
    return place(0)?placed:null;
  }
  function applyOverviewGridLayout(container){
    const blocks=[...container.children].filter(el=>el.classList.contains('ov-grid-block'));
    const order=blocks.map(el=>el.dataset.ovBlock);
    const placement=overviewGridPlacement(order);
    if(!placement)return false;
    for(const block of blocks){
      const p=placement[block.dataset.ovBlock];
      block.style.gridColumn=`${p.x+1} / span ${p.width}`;
      block.style.gridRow=`${p.y+1} / span ${p.height}`;
    }
    container.dataset.order=order.join(',');
    return true;
  }
  function animateOverviewGrid(container,mutate){
    const before=new Map([...container.children].filter(el=>el.classList.contains('ov-grid-block'))
      .map(el=>[el,el.getBoundingClientRect()]));
    mutate();
    applyOverviewGridLayout(container);
    const moved=[];
    for(const [el,oldRect] of before){
      if(!el.isConnected)continue;
      const next=el.getBoundingClientRect();
      const dx=oldRect.left-next.left,dy=oldRect.top-next.top;
      if(Math.abs(dx)<1&&Math.abs(dy)<1)continue;
      el.style.transition='none';
      el.style.transform=`translate3d(${dx}px,${dy}px,0)`;
      moved.push(el);
    }
    if(!moved.length)return;
    container.getBoundingClientRect();
    requestAnimationFrame(()=>{
      for(const el of moved){
        el.style.transition='transform 190ms cubic-bezier(.2,.8,.2,1)';
        el.style.transform='translate3d(0,0,0)';
      }
      setTimeout(()=>moved.forEach(el=>{
        el.style.transition='';
        el.style.transform='';
      }),230);
    });
  }
  function bindOverviewGrid(){
    const container=$('#ovBlockGrid');
    if(!container||container.dataset.dragBound==='true')return;
    container.dataset.dragBound='true';
    let dragged=null, originalOrder=null, lastSlot='';
    const blocks=()=>[...container.querySelectorAll(':scope > .ov-grid-block')];
    const clearMarks=()=>{
      for(const block of blocks()){
        block.classList.remove('is-drop-target');
        delete block.dataset.dropSide;
      }
    };
    container.addEventListener('dragstart',event=>{
      const handle=event.target.closest?.('.ov-drag-handle');
      if(!handle)return;
      dragged=handle.closest('.ov-grid-block');
      if(!dragged)return;
      originalOrder=blocks().map(block=>block.dataset.ovBlock);
      lastSlot='';
      dragged.classList.add('is-dragging');
      container.classList.add('is-dragging');
      if(event.dataTransfer){
        event.dataTransfer.effectAllowed='move';
        event.dataTransfer.setData('text/plain',dragged.dataset.ovBlock);
        event.dataTransfer.setDragImage(dragged,Math.min(50,dragged.offsetWidth/2),24);
      }
    });
    container.addEventListener('dragover',event=>{
      if(!dragged)return;
      const target=event.target.closest?.('.ov-grid-block');
      if(!target||target===dragged)return;
      event.preventDefault();
      if(event.dataTransfer)event.dataTransfer.dropEffect='move';
      const rect=target.getBoundingClientRect();
      const cx=rect.left+rect.width/2,cy=rect.top+rect.height/2;
      const dx=Math.abs((event.clientX-cx)/Math.max(1,rect.width));
      const dy=Math.abs((event.clientY-cy)/Math.max(1,rect.height));
      const before=dx>dy?event.clientX<cx:event.clientY<cy;
      const slot=target.dataset.ovBlock+':'+(before?'before':'after');
      clearMarks();
      target.classList.add('is-drop-target');
      target.dataset.dropSide=before?'before':'after';
      if(slot===lastSlot)return;
      lastSlot=slot;
      if(before&&dragged.nextElementSibling===target)return;
      if(!before&&target.nextElementSibling===dragged)return;
      const insertAt=before?target:target.nextElementSibling;
      if(insertAt===dragged)return;
      animateOverviewGrid(container,()=>container.insertBefore(dragged,insertAt));
    });
    container.addEventListener('drop',event=>{
      if(!dragged)return;
      event.preventDefault();
      clearMarks();
      const nextOrder=blocks().map(block=>block.dataset.ovBlock);
      const changed=JSON.stringify(nextOrder)!==JSON.stringify(originalOrder);
      dragged.classList.remove('is-dragging');
      container.classList.remove('is-dragging');
      dragged=null;
      lastSlot='';
      originalOrder=null;
      if(changed){
        Store.change('Расположение блоков Обзора',state=>{
          state.settings.overviewLayout=nextOrder;
        },{kind:'settings'});
        toast('Расположение блоков сохранено');
      }
    });
    container.addEventListener('dragend',()=>{
      if(dragged&&originalOrder){
        const byId=new Map(blocks().map(block=>[block.dataset.ovBlock,block]));
        originalOrder.forEach(id=>{const block=byId.get(id);if(block)container.appendChild(block);});
        applyOverviewGridLayout(container);
      }
      blocks().forEach(block=>block.classList.remove('is-dragging','is-drop-target'));
      container.classList.remove('is-dragging');
      dragged=null;
      originalOrder=null;
      lastSlot='';
    });
    applyOverviewGridLayout(container);
  }
  const overviewBlockHead=(icon,title,count='')=>`<div class="ov-head"><div class="ov-block-heading">
    <button class="ov-drag-handle" type="button" draggable="true" title="Перетащить блок"
      aria-label="Переместить блок «${esc(title)}»"><span aria-hidden="true">⠿</span></button>
    <h3 data-lg-icon="${icon}">${esc(title)}</h3></div>${count?'<span class="ov-count">'+esc(count)+'</span>':''}</div>`;
  Views.overview={
    title:'Обзор',
    toolbar(){return '<div class="ov-toolbar">'+link('today','День подробнее')+link('tree','Цели и навыки')+link('metrics','Метрики')+link('journal','Журнал')+'</div>';},
    render(){
      const day=todayISO();
      const allThoughts=[
        ...(D.s.inbox||[]).map(item=>({kind:'record',item})),
        ...generalDiscoveries().map(item=>({kind:'discovery',item}))
      ].sort((a,b)=>recordDate(b.item).localeCompare(recordDate(a.item))||
        (b.item.t||0)-(a.item.t||0));
      const horizons={long:[],inbox:[]};
      allThoughts.forEach(entry=>{
        const horizon=overviewMeta(entry.item.id).horizon==='long'?'long':'inbox';
        horizons[horizon].push(entry);
      });
      const actions=D.nodes('action').filter(n=>n.status==='active'&&!n.archived);
      const longActions=actions.filter(node=>actionHorizon(node,day)==='long').sort(overviewSort);
      const goals=D.nodes('goal').filter(n=>!['done','dropped'].includes(n.status)).sort(overviewSort);
      const visibleLimit=8;
      const longIdeas=[
        ...longActions.slice(0,2).map(item=>({kind:'action',item})),
        ...horizons.long.slice(0,2).map(entry=>({kind:entry.kind,item:entry.item}))
      ];
      const goalItems=[
        ...longIdeas.map(entry=>entry.kind==='action'?ovActionCard(entry.item,day):ovThoughtCard(entry,day)),
        ...goals.slice(0,Math.max(0,visibleLimit-longIdeas.length)).map(goal=>ovGoalCard(goal,day))
      ];
      const goalHtml=goalItems.join('')||empty('Пока нет долгосрочных целей.');
      const inboxHtml=horizons.inbox.slice(0,visibleLimit)
        .map(entry=>ovThoughtCard(entry,day)).join('')||empty('Входящих мыслей нет.');
      const date=new Intl.DateTimeFormat('ru-RU',{weekday:'long',day:'numeric',month:'long',year:'numeric'})
        .format(parseISO(day));
      const blockHtml={
        'quick-entry':'<section class="ov-card ov-grid-block ov-quick-entry" data-ov-block="quick-entry">'+
          overviewBlockHead('journal',I18n.t('overview.quickEntry','Быстрый ввод записи'))+RecordComposer.html(day)+'</section>',
        'quick-action':'<section class="ov-card ov-grid-block ov-rocket-panel" data-ov-block="quick-action">'+
          overviewBlockHead('action',I18n.t('overview.quickAction','Быстрое действие'))+
          '<div class="ov-rocket-content">'+dayCreateButton(day)+
          '<div><b>Создать действие</b><small>Shift + щелчок мышью — создать список</small></div></div></section>',
        goals:'<section class="ov-card ov-grid-block ov-long-card ov-goals-card" data-ov-block="goals">'+
          overviewBlockHead('goal',I18n.t('overview.goals','Долгосрочные цели'),goals.length+' целей')+
          '<div class="ov-card-list">'+(longIdeas.length?'<div class="ov-subhead">Идеи на перспективу</div>':'')+goalHtml+'</div>'+
          '<div class="ov-card-link">'+link('tree','Все цели')+'</div></section>',
        inbox:'<section class="ov-card ov-grid-block ov-inbox-card" data-ov-block="inbox">'+
          overviewBlockHead('inbox',I18n.t('overview.inbox','Поток мыслей'),horizons.inbox.length+' записей')+
          '<div class="ov-card-list">'+inboxHtml+'</div>'+
          '<div class="ov-card-link">'+link('knowledge','Все записи')+'</div></section>'
      };
      const order=overviewBlockOrder();
      return '<div class="ov-dashboard ov-dashboard-intentions">'+
        '<header class="ov-hero"><div><h2 class="ov-date">'+
        esc(date.replace(/^./,c=>c.toUpperCase()).replace(/\s*г\.?$/,''))+'</h2>'+
        '<p>'+I18n.t('overview.inboxDescription','Долгосрочные ориентиры и мысли, к которым стоит вернуться.')+'</p></div>'+
        '<div class="ov-hero-side">'+(Store.memoryOnly?'Тестовый режим':Store.server?'Локальная база':'Хранилище браузера')+'</div></header>'+
        '<div class="ov-intentions-grid ov-layout" id="ovBlockGrid" style="--ov-grid-rows:12" data-order="'+order.join(',')+'">'+
        order.map(id=>blockHtml[id]).join('')+'</div></div>';
    },
    after(){
      RecordComposer.bind();
      bindOverviewGrid();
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
      const items=generalDiscoveries().filter(x=>!q||norm([x.text,x.source,x.application,...(x.nodeIds||[]).map(id=>D.node(id)?.title||'')].join(' ')).includes(q)).sort((a,b)=>b.date.localeCompare(a.date)||b.t-a.t);
      return [...items.map(x=>({date:x.date,t:x.t,html:discoveryEntry(x,true)})),...sortedInbox().filter(x=>x.type==='discovery'&&(!q||norm(x.text).includes(q))).map(x=>({date:recordDate(x),t:x.t,html:recordRow(x)}))].sort((a,b)=>b.date.localeCompare(a.date)||b.t-a.t).map(x=>x.html).join('')||empty('Открытия не найдены.');
    },
    after(){const el=$('#knowledgeSearch');if(el)el.addEventListener('input',()=>{this.q=el.value;$('#knowledgeItems').innerHTML=this.items();});}
  };
})();
