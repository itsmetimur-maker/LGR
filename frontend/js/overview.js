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

  // Display-only placement/priority for Overview. Kept in settings, separate from node.importance.
  const overviewMeta=id=>(D.s.settings.overviewItems||{})[id]||{};
  const overviewPriority=id=>{
    const value=Number(overviewMeta(id).priority||0);
    return Number.isInteger(value)&&value>=1&&value<=3?value:0;
  };
  const setOverviewMeta=(id,field,value)=>{
    if(!id||!['horizon','priority'].includes(field))return;
    Store.change('Изменена организация элемента на обзоре',s=>{
      s.settings=s.settings||{};
      s.settings.overviewItems=s.settings.overviewItems||{};
      const all=s.settings.overviewItems, meta={...(all[id]||{})};
      if(field==='priority'){
        const n=Number(value);
        if(Number.isInteger(n)&&n>=1&&n<=3)meta.priority=n;
        else delete meta.priority;
      }else if(['now','soon','long','inbox'].includes(value))meta.horizon=value;
      else delete meta.horizon;
      if(Object.keys(meta).length)all[id]=meta;else delete all[id];
    },{kind:'overview'});
  };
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
  const actionHorizonSelect=(id,value)=>{
    const selected=overviewMeta(id).horizon||'';
    return '<select class="ov-meta-select" data-ov-field="horizon" data-ov-id="'+esc(id)+'" aria-label="Временной горизонт действия">'+
      '<option value="" '+(!selected?'selected':'')+'>Авто</option>'+
      '<option value="now" '+(selected==='now'?'selected':'')+'>Сейчас</option>'+
      '<option value="soon" '+(selected==='soon'?'selected':'')+'>Ближайшие</option>'+
      '<option value="long" '+(selected==='long'?'selected':'')+'>Перспектива</option></select>';
  };
  const priorityAttr=id=>'data-priority="'+overviewPriority(id)+'"';
  const prioritySelect=(id)=>{
    const value=overviewPriority(id);
    return '<select class="ov-meta-select" data-ov-field="priority" data-ov-id="'+esc(id)+'" aria-label="Личный приоритет">'+
      '<option value="" '+(!value?'selected':'')+'>Обычный</option>'+
      '<option value="1" '+(value===1?'selected':'')+'>Низкий</option>'+
      '<option value="2" '+(value===2?'selected':'')+'>Повышенный</option>'+
      '<option value="3" '+(value===3?'selected':'')+'>Высокий</option></select>';
  };
  const horizonSelect=(id,value)=>{
    const selected=overviewMeta(id).horizon||'';
    return '<select class="ov-meta-select" data-ov-field="horizon" data-ov-id="'+esc(id)+'" aria-label="Временной горизонт">'+
      '<option value="" '+(!selected?'selected':'')+'>Авто</option>'+
      '<option value="now" '+(selected==='now'?'selected':'')+'>Сейчас</option>'+
      '<option value="soon" '+(selected==='soon'?'selected':'')+'>Ближайшие</option>'+
      '<option value="long" '+(selected==='long'?'selected':'')+'>Перспектива</option>'+
      '<option value="inbox" '+(selected==='inbox'?'selected':'')+'>Входящие</option></select>';
  };
  const ovRecordCard=(item,day)=>{
    const type=recordType(item.type), horizon=recordHorizon(item,day);
    const nodes=(item.nodeIds||[]).map(id=>D.node(id)).filter(Boolean);
    const attr='data-id="'+esc(item.id)+'"';
    const linked=typeof compactRecordLinks==='function'?compactRecordLinks(item,'inboxEdit',attr,'recordUnlink'):'';
    return '<article class="ov-intention-card ov-record-card" '+priorityAttr(item.id)+' >'+
      '<div class="ov-intention-meta"><span>'+esc(JOURNAL_TYPES[type]||'запись')+'</span><time>'+esc(dateLabel(recordDate(item)))+'</time></div>'+
      '<button class="ov-intention-title" data-act="inboxEdit" '+attr+' title="'+esc(item.text)+'">'+esc(short(item.text,190))+'</button>'+
      '<div class="ov-intention-footer">'+linked+
      '<span class="ov-linked-count">'+(nodes.length?nodes.length+' связей':'')+'</span>'+
      '<div class="ov-item-controls">'+horizonSelect(item.id,horizon)+prioritySelect(item.id)+'</div></div></article>';
  };
  const ovDiscoveryCard=(item,day)=>{
    const nodes=(item.nodeIds||[]).map(id=>D.node(id)).filter(Boolean);
    const attr='data-id="'+esc(item.id)+'"', horizon=recordHorizon(item,day);
    return '<article class="ov-intention-card ov-record-card ov-discovery-card" '+priorityAttr(item.id)+' >'+
      '<div class="ov-intention-meta"><span>Открытие / инсайт</span><time>'+esc(dateLabel(item.date))+'</time></div>'+
      '<button class="ov-intention-title" data-act="discoveryEdit" '+attr+' title="'+esc(item.text)+'">'+esc(short(item.text,190))+'</button>'+
      (item.source?'<small class="ov-discovery-source">Источник: '+esc(short(item.source,100))+'</small>':'')+
      (item.application?'<small class="ov-discovery-application">Применение: '+esc(short(item.application,120))+'</small>':'')+
      '<div class="ov-intention-footer"><span class="ov-discovery-links">'+nodes.map(n=>'<button class="btn sm ghost" data-act="sel" data-id="'+esc(n.id)+'">'+esc(n.title)+'</button>').join('')+
      '<button class="btn sm ghost" data-act="discoveryEdit" '+attr+'>Изменить / связать</button></span>'+
      '<div class="ov-item-controls">'+horizonSelect(item.id,horizon)+prioritySelect(item.id)+'</div></div></article>';
  };
  const ovThoughtCard=(entry,day)=>entry.kind==='discovery'?ovDiscoveryCard(entry.item,day):ovRecordCard(entry.item,day);

  const ovActionCard=(node,day)=>{
    const late=node.due&&node.due<day;
    const dueLabel=!node.due?'Без срока':late?'Просрочено · '+fmtDate(node.due):node.due===day?'Сегодня':fmtDate(node.due);
    const result=D.check(day,node.id)?.result||(node.doneDate===day?'done':'');
    const checked=result==='done';
    const parent=D.parent(node.id);
    return '<article class="ov-intention-card ov-action-card" '+priorityAttr(node.id)+' >'+
      '<div class="ov-action-main"><button class="tick '+esc(result)+'" data-act="check" data-d="'+esc(day)+'" data-id="'+esc(node.id)+'" data-r="'+(checked?'':'done')+'" title="Отметить выполненным">'+(checked?'✓':result==='partial'?'½':result==='skip'?'×':'')+'</button>'+
      '<div class="ov-action-info">'+itemLink(node)+'<small class="'+(late?'ov-due':'')+'">'+esc(dueLabel)+(parent&&parent.type==='goal'?' · '+esc(parent.title):'')+'</small></div></div>'+
      '<div class="ov-action-checks"><button class="btn sm ghost" data-act="check" data-d="'+esc(day)+'" data-id="'+esc(node.id)+'" data-r="'+(result==='partial'?'':'partial')+'" title="Частично">½</button>'+
      '<button class="btn sm ghost" data-act="check" data-d="'+esc(day)+'" data-id="'+esc(node.id)+'" data-r="'+(result==='skip'?'':'skip')+'" title="Пропущено">–</button></div>'+
      '<div class="ov-item-controls">'+actionHorizonSelect(node.id,actionHorizon(node,day))+prioritySelect(node.id)+'</div></article>';
  };
  const ovGoalCard=(goal,day)=>{
    const progress=Analytics.progress(goal.id);
    const state=goal.status==='paused'?' · на паузе':goal.status==='idea'?' · идея':'';
    return '<article class="ov-goal-row ov-goal-item" '+priorityAttr(goal.id)+' ><div class="ov-goal-head ov-goal-title-row">'+itemLink(goal)+
      '<span class="ov-goal-status">'+esc(state)+'</span></div>'+
      '<div class="ov-goal-meta ov-goal-deadline">'+goalDeadlineHtml(goal,day)+'</div>'+
      '<div class="ov-goal-progress">'+(progress?
        '<span class="bar" title="'+pct(progress.value)+'"><i style="width:'+Math.round((progress.value||0)*100)+'%;background:'+D.color(goal.id)+'"></i></span><span class="small muted">'+pct(progress.value)+'</span>':
        '<span class="small muted">Прогресс не рассчитывается</span>')+
      prioritySelect(goal.id)+'</div></article>';
  };
  const overviewSort=(a,b)=>
    overviewPriority(b.id)-overviewPriority(a.id)||
    (a.due||a.deadline||'9999-12-31').localeCompare(b.due||b.deadline||'9999-12-31')||
    a.title.localeCompare(b.title,'ru');
  const ovRecordSort=(a,b)=>overviewPriority(b.id)-overviewPriority(a.id)||
    recordDate(b).localeCompare(recordDate(a))||(b.t||0)-(a.t||0);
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
  Views.overview={
    title:'Обзор',
    toolbar(){return '<div class="ov-toolbar">'+link('today','День подробнее')+link('tree','Цели и навыки')+link('metrics','Метрики')+link('journal','Журнал')+'</div>';},
    render(){
      const day=todayISO(), plan=dayPlanData(day), ts=tasks(day), done=ts.filter(x=>x.done).length;
      const allThoughts=[
        ...(D.s.inbox||[]).map(item=>({kind:'record',item})),
        ...generalDiscoveries().map(item=>({kind:'discovery',item}))
      ].sort((a,b)=>overviewPriority(b.item.id)-overviewPriority(a.item.id)||
        recordDate(b.item).localeCompare(recordDate(a.item))||(b.item.t||0)-(a.item.t||0));
      const horizons={now:[],soon:[],long:[],inbox:[]};
      allThoughts.forEach(entry=>horizons[recordHorizon(entry.item,day)].push(entry));
      const actions=D.nodes('action').filter(n=>n.status==='active'&&!n.archived);
      const actionGroups={now:[],soon:[],long:[],inbox:[]};
      actions.forEach(node=>actionGroups[actionHorizon(node,day)].push(node));
      Object.values(actionGroups).forEach(items=>items.sort(overviewSort));
      const goals=D.nodes('goal').filter(n=>!['done','dropped'].includes(n.status)).sort(overviewSort);
      const recent=events(day);
      const date=new Intl.DateTimeFormat('ru-RU',{weekday:'long',day:'numeric',month:'long',year:'numeric'}).format(parseISO(day));
      const currentItems=[...horizons.now.map(entry=>({kind:entry.kind,item:entry.item})),...actionGroups.now.map(item=>({kind:'action',item}))];
      currentItems.sort((a,b)=>{
        const byPriority=overviewPriority(b.item.id)-overviewPriority(a.item.id);
        if(byPriority)return byPriority;
        const aDate=a.kind==='record'?recordDate(a.item):(a.item.due||day);
        const bDate=b.kind==='record'?recordDate(b.item):(b.item.due||day);
        return bDate.localeCompare(aDate)||(a.kind===b.kind?0:a.kind==='record'?-1:1);
      });
      const currentHtml=currentItems.slice(0,6).map(x=>x.kind==='action'?ovActionCard(x.item,day):ovThoughtCard(x,day)).join('')||empty('Сейчас нет элементов с высокой актуальностью. Запишите мысль или переместите сюда важный элемент.');
      const upcomingHtml=[...actionGroups.soon.slice(0,5).map(n=>ovActionCard(n,day)),
        ...horizons.soon.slice(0,3).map(x=>ovThoughtCard(x,day))].join('')||empty('Ближайших планов пока нет.');
      const longIdeas=[...actionGroups.long.slice(0,2).map(n=>ovActionCard(n,day)),
        ...horizons.long.slice(0,2).map(x=>ovThoughtCard(x,day))].join('');
      const goalHtml=goals.slice(0,4).map(g=>ovGoalCard(g,day)).join('')||empty('Пока нет открытых целей.');
      const inboxHtml=horizons.inbox.slice(0,5).map(x=>ovThoughtCard(x,day)).join('')||empty('Входящих мыслей нет.');
      const habitRows=plan.habits.slice(0,3).map(n=>plan.row(n)).join('');
      const activitySummary=ts.length?'Выполнено '+done+' из '+ts.length+' запланированных отметок и действий.':'На сегодня нет запланированных отметок и действий.';
      return '<div class="ov-dashboard ov-dashboard-intentions">'+
        '<header class="ov-hero"><div><h2 class="ov-date">'+esc(date.replace(/^./,c=>c.toUpperCase()).replace(/\s*г\.?$/,''))+'</h2>'+
        '<p>Мысли, планы и цели — в одном месте. '+esc(activitySummary)+'</p></div>'+
        '<div class="ov-hero-side">'+(Store.memoryOnly?'Тестовый режим':Store.server?'Локальная база':'Хранилище браузера')+'<br>'+link('analytics','Анализ периода')+'</div></header>'+
        '<div class="ov-capture-row">'+
          '<section class="ov-card ov-quick-entry"><div class="ov-head"><h3 data-lg-icon="journal">Быстрый ввод записи</h3></div>'+RecordComposer.html(day)+'</section>'+
          '<section class="ov-card ov-rocket-panel"><div class="ov-head"><h3 data-lg-icon="action">Быстрое действие</h3></div>'+
            '<div class="ov-rocket-content">'+dayCreateButton(day)+'<div><b>Создать действие</b><small>Shift + щелчок мышью — создать список действий</small></div></div></section>'+
        '</div>'+
        '<div class="ov-intentions-grid ov-layout">'+
          '<section class="ov-card ov-now-card"><div class="ov-head"><h3 data-lg-icon="quick">Сейчас</h3><span class="ov-count">'+currentItems.length+' элементов</span></div>'+
            '<div class="ov-card-list">'+currentHtml+'</div></section>'+
          '<section class="ov-card ov-upcoming-card"><div class="ov-head"><h3 data-lg-icon="today">Ближайшие планы</h3><span class="ov-count">'+(actionGroups.soon.length+horizons.soon.length)+' элементов</span></div>'+
            '<div class="ov-card-list">'+upcomingHtml+'</div>'+
            (habitRows?'<div class="ov-habit-block"><div class="ov-subhead">Привычки сегодня · '+plan.habits.length+'</div>'+habitRows+'</div>':'')+
            '<div class="ov-card-link">'+link('today','Подробный план дня')+'</div></section>'+
          '<section class="ov-card ov-long-card ov-goals-card"><div class="ov-head"><h3 data-lg-icon="goal">Долгосрочные цели</h3><span class="ov-count">'+goals.length+' целей</span></div>'+
            '<div class="ov-card-list">'+(longIdeas?'<div class="ov-subhead">Идеи на перспективу</div>'+longIdeas:'')+goalHtml+'</div>'+
            '<div class="ov-card-link">'+link('tree','Все цели')+'</div></section>'+
          '<section class="ov-card ov-inbox-card"><div class="ov-head"><h3 data-lg-icon="inbox">Входящие мысли</h3><span class="ov-count">'+horizons.inbox.length+' записей</span></div>'+
            '<div class="ov-card-list">'+inboxHtml+'</div><div class="ov-card-link">'+link('knowledge','Все записи')+'</div></section>'+
          '<section class="ov-card ov-events ov-events-card"><div class="ov-head"><h3 data-lg-icon="events">Последние события</h3><span class="ov-count">30 дней</span></div>'+
            '<div class="ov-card-list ov-event-list">'+(recent.slice(0,3).map(ovEvent).join('')||empty('Пока нет событий.'))+'</div>'+
            '<div class="ov-card-link">'+link('journal','Журнал')+'</div></section>'+
          '<section class="ov-card ov-state-card ov-map-card"><div class="ov-head"><h3 data-lg-icon="map">Состояние сфер</h3><span class="ov-life-links">'+link('settings','Настроить')+link('graph','Граф')+'</span></div>'+
            '<div class="ov-card-list ov-state-list">'+dailyIndicatorHtml(day)+mapHtml(day)+'</div></section>'+
        '</div></div>';
    },
    after(){
      RecordComposer.bind();
      $$('#view [data-ov-field]').forEach(el=>{
        el.onchange=()=>setOverviewMeta(el.dataset.ovId,el.dataset.ovField,el.value);
      });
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
