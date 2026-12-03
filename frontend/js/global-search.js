'use strict';
const GlobalSearch = {
  seq:0,timer:null,results:[],active:0,
  local(query){
    const terms=norm(query).split(/\s+/).filter(Boolean),out=[];
    if(!terms.length)return out;
    const add=(kind,title,detail,action,fields=[],icon='search')=>{
      const text=norm([kind,title,detail,...fields].join(' '));
      if(!terms.every(q=>text.includes(q)))return;
      out.push({kind,title,detail,action,icon,score:terms.every(q=>norm(title).includes(q))?2:1});
    };
    const titles=ids=>(ids||[]).map(id=>D.node(id)?.title||'').join(' ');
    const day=date=>{App.setView('today');App.day=date;App.renderView();};
    for(const n of D.s.nodes||[]){
      add((TYPES[n.type]?.label||'Элемент')+(n.archived?' · архив':''),n.title,n.desc||'',()=>App.select(n.id),[...(n.tags||[]),n.nature||'',STATUSES[n.status]||''],n.type);
      for(const x of n.semanticHistory||[])add('История изменений',n.title+' · '+x.date,x.after,()=>Act.overviewHistory({id:n.id}),[x.before,x.reason,x.source?.text],'history');
    }
    for(const e of D.s.edges||[])add('Связь',titles([e.source])+' → '+titles([e.target]),(EDGE_TYPES[e.type]?.label||e.type)+' · '+(e.comment||''),()=>App.selectEdge(e.id),[e.weight],'link');
    for(const x of D.s.inbox||[])add('Запись',x.text,recordDate(x)+' · '+JOURNAL_TYPES[recordType(x.type)],()=>UI.inboxEdit(x.id),[titles(x.nodeIds)],RECORD_ICONS[recordType(x.type)]);
    for(const [date,x] of Object.entries(D.s.journal||{}))add('Журнал',x.text,date,()=>Act.journalOpen({d:date}),[...(x.tags||[]),titles(x.nodeIds)],'journal');
    for(const x of D.s.discoveries||[])add(isSkillPractice(x)?'Практика навыка':'Знания',x.text,x.date+' · '+(x.source||''),()=>UI.discoveryEdit(x.id),[x.application,titles(x.nodeIds)],isSkillPractice(x)?'skill':'discovery');
    for(const [id,values] of Object.entries(D.s.metricValues||{})){
      const n=D.node(id);if(!n)continue;
      for(const [date,value] of Object.entries(values))add('Измерение',n.title,date+' · '+value+' '+(n.unit||''),()=>day(date),[],'metrics');
    }
    for(const [key,c] of Object.entries(D.s.checks||{})){
      const [date,id]=key.split('|'),n=D.node(id);if(n)add('Выполнение',n.title,date+' · '+({done:'сделано',partial:'частично',skip:'пропущено'}[c.result]||c.result),()=>day(date),[],'action');
    }
    for(const [date,review] of Object.entries(D.s.reviews||{})){
      const body=Object.values(review||{}).filter(x=>typeof x==='string').join(' · ');
      add('Обзор периода','Обзор · '+date,body,()=>UI.open('<h3>Обзор · '+esc(date)+'</h3><div class="lg-preserve">'+esc(body)+'</div><div class="actions"><button class="btn" data-close>Закрыть</button></div>'),[],'analytics');
    }
    return out.sort((a,b)=>b.score-a.score);
  },
  init(){
    const inp=$('#globalSearch'),wrap=$('#globalSearchWrap'),box=$('#globalSearchResults');
    if(!inp||!box)return;
    inp.oninput=()=>this.search(inp.value);
    inp.onfocus=()=>{if(inp.value.trim())this.search(inp.value);};
    inp.onkeydown=e=>{
      if(e.key==='Escape'){e.preventDefault();e.stopPropagation();this.close();return;}
      if(box.hidden)return;
      if(e.key==='ArrowDown'||e.key==='ArrowUp'){e.preventDefault();this.active=Math.max(0,Math.min(this.results.length-1,this.active+(e.key==='ArrowDown'?1:-1)));this.mark(true);}
      if(e.key==='Enter'){e.preventDefault();e.stopPropagation();this.choose(this.active);}
    };
    box.addEventListener('click',e=>{const b=e.target.closest('[data-search-index]');if(b)this.choose(Number(b.dataset.searchIndex));});
    document.addEventListener('pointerdown',e=>{if(!wrap.contains(e.target))this.close();});
    document.addEventListener('keydown',e=>{if((e.ctrlKey||e.metaKey)&&e.code==='KeyK'&&!e.altKey&&!$('#modal').classList.contains('open')){e.preventDefault();inp.focus();inp.select();}});
  },
  close(){this.seq++;clearTimeout(this.timer);const b=$('#globalSearchResults');if(b)b.hidden=true;$('#globalSearch')?.setAttribute('aria-expanded','false');},
  choose(i){const x=this.results[i];if(!x)return;this.close();$('#globalSearch').blur();x.action();},
  mark(scroll=false){const rows=$$('#globalSearchResults [data-search-index]');rows.forEach((b,i)=>b.classList.toggle('selected',i===this.active));if(scroll)rows[this.active]?.scrollIntoView({block:'nearest'});},
  render(list,notice=''){
    const box=$('#globalSearchResults');this.results=list.slice(0,60);this.active=0;
    const short=(s,n)=>String(s||'').replace(/\s+/g,' ').slice(0,n);
    box.innerHTML='<div class="global-search-caption">'+esc((list.length?'Найдено: '+list.length+(list.length>60?' · показано 60, уточните запрос':''):'Ничего не найдено')+(notice?' · '+notice:''))+'</div>'+this.results.map((x,i)=>'<button type="button" class="global-search-result" data-search-index="'+i+'">'+LGRIcons.glyph(x.icon||'search')+'<span><small>'+esc(x.kind)+'</small><b title="'+esc(x.title)+'">'+esc(short(x.title,160))+'</b>'+(x.detail?'<span class="muted small">'+esc(short(x.detail,180))+'</span>':'')+'</span></button>').join('');
    box.hidden=false;$('#globalSearch').setAttribute('aria-expanded','true');this.mark();
  },
  search(value){
    const query=value.trim();this.seq++;clearTimeout(this.timer);const seq=this.seq;
    if(!query){this.close();return;}
    const local=this.local(query);
    this.render(local,Store.server?'поиск в библиотеке…':'');
    if(!Store.server)return;
    this.timer=setTimeout(async()=>{
      try{
        const r=await fetch('api/kb/search?q='+encodeURIComponent(query.slice(0,200)),{cache:'no-store'});
        if(!r.ok)throw Error('HTTP '+r.status);
        const rows=await r.json();const modular=await Modules.search(query);if(seq!==this.seq)return;
        const library=rows.map(x=>({kind:'Библиотека',title:x.title,detail:x.locator+' · '+x.preview,icon:'resource',action:()=>Act.kbChunk({id:x.id})}));
        const extras=[...modular,...library];this.render([...local.slice(0,extras.length?Math.max(30,60-extras.length):60),...extras],local.length+extras.length>60?'уточните запрос':'');
      }catch(e){const modular=await Modules.search(query);if(seq===this.seq)this.render([...local.slice(0,60-modular.length),...modular],'библиотека недоступна');}
    },250);
  }
};
