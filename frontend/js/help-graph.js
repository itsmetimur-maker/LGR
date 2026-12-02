'use strict';
/* Граф справки использует тот же каталог, но не читает и не изменяет Store или рабочий Graph. */
const HelpGraph = {
  cy:null, model:null, scope:null, selected:null, page:0, pageSize:12, hover:null,
  buildModel(){
    const nodes=new Map(),edges=[];
    const root='root';
    nodes.set(root,{id:root,kind:'root',title:'LifeGraph',body:'Карта встроенной справки. Выберите раздел или найдите нужное понятие.'});
    const groups=Object.entries(Help.groups);
    const lookup=new Map();
    const add=(source,target,label,kind='related')=>{
      if(!nodes.has(source)||!nodes.has(target)||source===target)return;
      if(edges.some(e=>e.source===source&&e.target===target&&e.label===label))return;
      edges.push({id:'hge'+edges.length,source,target,label,kind});
    };
    groups.forEach(([group,entries],i)=>{
      const gid='g'+i;
      nodes.set(gid,{id:gid,kind:'group',title:group,group,body:'Раздел справки: '+Object.keys(entries).length+' пояснений.'});
      add(root,gid,'раздел','contains');
      for(const [key,entry] of Object.entries(entries)){
        const id=gid+':'+key;
        nodes.set(id,{id,kind:'entry',title:entry.title,body:entry.body,entry,group,gid,key});
        lookup.set(group+':'+key,id);
        add(gid,id,'содержит','contains');
      }
    });
    const aliases=['Типы элементов','Природа элемента','Типы связей','Параметры карточек и связей','Показатели и диагностика','Разделы LGR','Поля диалогов и настройки ИИ','Действия','Фильтры и ввод','Варианты и клавиши'];
    const link=(from,to,label)=>{
      const resolve=s=>{const [i,k]=s.split(':');return lookup.get(aliases[Number(i)]+':'+k);};
      const a=resolve(from),b=resolve(to);if(!a||!b)throw Error('Неизвестное понятие справки: '+from+' → '+to);
      add(a,b,label);
    };
    const many=(from,targets,label)=>targets.split(' ').forEach(to=>link(from,to,label));
    many('0:goal','3:criterion 3:deadline 3:importance 3:status 3:startValue 3:targetValue','имеет параметр');
    many('0:goal','4:progress 4:forecast 4:influence','расчёт');
    many('0:sphere','3:share 3:color','имеет параметр');
    link('0:sphere','4:balance','расчёт');
    many('0:action','3:due 3:minutes 3:status','имеет параметр');
    many('0:habit','3:schedule 3:minutes','имеет параметр');
    many('0:habit','4:adherence 4:streak','расчёт');
    many('0:skill','3:level 3:targetLevel 3:subtype','имеет параметр');
    many('0:metric','3:unit 3:kind 3:agg 3:better 3:target 3:daily','имеет параметр');
    many('0:metric','5:metrics 4:corr 4:forecast','используется в');
    many('0:barrier','3:probability 3:countermeasure','имеет параметр');
    link('0:barrier','4:pressure','расчёт');
    many('0:resource','3:capacity 3:unit 3:kind','имеет параметр');
    many('0:element','1:entity 1:property 1:state 1:process 1:event 1:intention 1:representation','может иметь природу');
    many('0:element','3:nature 3:desc 3:tags','имеет параметр');
    many('0:element','5:semantic 5:journalEntry 5:discoveries','связан с наблюдениями');
    many('2:part','0:goal 0:sphere','допустимая цель связи');
    many('2:influences','3:eweight 3:ecomment','имеет параметр');
    many('2:influences','4:influence 4:pressure','участвует в расчёте');
    link('2:part','4:progress','участвует в расчёте');
    link('2:measures','0:metric','начинается с');
    link('2:measures','4:progress','может обосновывать');
    link('2:uses','0:resource','направлен к');
    link('2:uses','3:eweight','расход задаётся весом');
    link('2:relates','0:element','пример применения');
    link('2:requires','0:action','пример применения');
    many('5:discoveries','6:discEditText 6:discSource 6:discApplication 7:discoveryAdd 7:discoveryEdit','работа с записью');
    many('5:journalEntry','6:jText 6:jType 6:jTags 7:journalNodes 7:journalUnlink','работа с записью');
    many('5:semantic','6:semanticAfter 6:semanticDate 6:semanticReason 7:semanticChange','фиксация');
    link('1:representation','5:semantic','можно фиксировать изменение');
    link('1:state','0:metric','можно наблюдать показателем');
    link('1:process','0:habit','регулярная деятельность');
    link('1:intention','0:goal','может стать целью');
    link('1:property','0:metric','можно измерять');
    many('5:graph','5:props 5:links 5:calc 5:hist 7:graphLayout 7:graphScope','инструмент');
    many('5:today','5:journalEntry 5:discoveries 7:planDay 7:check','работа за день');
    many('5:journal','5:journalEntry 5:discoveries 7:journalOpen','доступ к наблюдениям');
    many('5:analytics','4:progress 4:forecast 4:influence 4:pressure 4:balance 4:adherence 4:corr 4:diag','показывает');
    many('5:settings','6:model 6:embedModel 6:autoDaily 6:autoSuggest 6:library 6:web 4:wipLimit 4:abandonDays 4:imbalancePp 4:bottleneckShare','настройка');
    many('4:diag','4:goalNoWork 4:goalNoCriterion 4:overdue 4:resourceOver 4:barrierNoCounter 4:habitLow','предупреждение');
    link('4:corr','4:lag','вариант сопоставления');
    link('4:forecast','4:eta','результат расчёта');
    link('7:help','9:alt','контекстная справка');
    return {nodes,edges,root};
  },
  destroy(){
    this.hover=null;
    if(this.observer){this.observer.disconnect();this.observer=null;}
    if(this.cy){this.cy.destroy();this.cy=null;}
    this.model=null;this.scope=null;this.selected=null;
  },
  open(){
    Help.hide();
    UI.open('<div class="hg-head"><h3>Граф справки LifeGraph</h3><button class="btn" data-act="help">Текстовая справка</button><button class="btn" data-close>Закрыть</button></div><div class="small muted">Выберите раздел или понятие. Связи поясняют устройство LGR, а не вашу жизненную модель. Данные не изменяются.</div><div class="hg-toolbar"><button class="btn sm" id="hgHome">Все разделы</button><button class="btn sm" id="hgBack">Назад</button><input class="inp" id="hgSearch" placeholder="Поиск по всей справке…" aria-label="Поиск по графу справки"><button class="btn sm" id="hgFit">Вписать</button></div><div class="hg-content"><div class="hg-map"><div id="helpGraphCanvas" aria-label="Граф справочных понятий"></div><div class="hg-footer"><button class="btn sm" id="hgPrev">‹</button><span id="hgStatus" class="small muted"></span><button class="btn sm" id="hgNext">›</button></div></div><aside class="hg-info" id="hgInfo" aria-label="Статья справки"></aside></div>');
    const modal=$('#modal .dlg');modal.classList.add('help-graph-dialog');
    this.model=this.buildModel();this.history=[];this.page=0;this.scope={kind:'root',id:'root'};this.selected='root';
    const color=k=>cssVar(k);
    const font=uiFontFamily(D.s.settings),scale=uiFontSize(D.s.settings.uiFontSize)/14;
    this.cy=cytoscape({container:$('#helpGraphCanvas'),elements:[],layout:{name:'preset'},minZoom:.15,maxZoom:3,boxSelectionEnabled:false,autoungrabify:true,
      style:[
        {selector:'node',style:{shape:'round-rectangle',width:155*scale,height:58*scale,'background-color':color('--surface'),'border-color':color('--border'),'border-width':1.5,label:'data(title)','font-family':font,'font-size':12*scale,color:color('--text'),'text-valign':'center','text-halign':'center','text-wrap':'wrap','text-max-width':139*scale,'padding':4}},
        {selector:'node[kind = "group"]',style:{'background-color':color('--surface2'),'border-color':color('--accent'),'border-width':1.6,'font-weight':600}},
        {selector:'node[kind = "root"], node.center',style:{'background-color':color('--accent'),'border-color':color('--accent'),color:'#ffffff','font-weight':600,width:174,height:68}},
        {selector:'node.selected',style:{'border-width':4,'border-color':color('--accent'),'overlay-opacity':0}},
        {selector:'edge',style:{width:1.2,'curve-style':'bezier','line-color':color('--muted'),'target-arrow-shape':'triangle','target-arrow-color':color('--muted'),'arrow-scale':.75,opacity:.65}},
        {selector:'edge[kind = "related"]',style:{'line-style':'dashed',width:1.5,opacity:.9,label:'data(label)','font-family':font,'font-size':10*scale,color:color('--text'),'text-background-color':color('--surface'),'text-background-opacity':.95,'text-background-padding':2}},
        {selector:'edge:active, node:active',style:{'overlay-opacity':0}}
      ]});
    this.cy.on('tap','node',ev=>this.choose(ev.target.id()));
    this.cy.on('mouseover mousemove','node',ev=>{this.hover=this.model?.nodes.get(ev.target.id());if(Help.alt)Help.refresh();});
    this.cy.on('mouseout','node',()=>{this.hover=null;Help.hide();});
    const search=$('#hgSearch');
    search.addEventListener('input',()=>{const q=norm(search.value);this.navigate(q?{kind:'search',q}:{kind:'root',id:'root'},false);});
    $('#hgHome').onclick=()=>{search.value='';this.navigate({kind:'root',id:'root'});};
    $('#hgBack').onclick=()=>this.back();
    $('#hgFit').onclick=()=>this.cy?.fit(undefined,28);
    $('#hgPrev').onclick=()=>{if(this.page>0){this.page--;this.render();}};
    $('#hgNext').onclick=()=>{if(this.page+1<this.pageCount){this.page++;this.render();}};
    $('#hgInfo').addEventListener('click',e=>{
      const t=e.target.closest('[data-hg-id],[data-hg-related]');
      if(t?.dataset.hgId)this.choose(t.dataset.hgId,true);
      if(t?.dataset.hgRelated)this.navigate({kind:'concept',id:t.dataset.hgRelated});
    });
    this.render();
    if(typeof ResizeObserver!=='undefined'){this.observer=new ResizeObserver(()=>{if(this.cy){this.cy.resize();}});this.observer.observe($('#helpGraphCanvas'));}
  },
  navigate(scope,remember=true){
    if(remember&&this.scope)this.history.push({scope:this.scope,page:this.page,selected:this.selected});
    this.scope=scope;this.page=0;this.selected=scope.id||null;
    if(remember) $('#hgSearch').value=scope.kind==='search'?scope.q:'';
    this.render();
  },
  back(){
    const h=this.history.pop();if(!h)return;
    this.scope=h.scope;this.page=h.page;this.selected=h.selected;
    $('#hgSearch').value=this.scope.kind==='search'?this.scope.q:'';
    this.render();
  },
  choose(id,fromList=false){
    const n=this.model?.nodes.get(id);if(!n)return;
    if(n.kind==='root'||n.kind==='group'){
      this.navigate({kind:n.kind,id});return;
    }
    if(fromList&&!this.cy.getElementById(id).nonempty()){
      this.navigate({kind:'concept',id});return;
    }
    this.selected=id;
    this.cy.nodes().removeClass('selected');this.cy.getElementById(id).addClass('selected');
    this.renderInfo();
  },
  related(id){
    return this.model.edges.filter(e=>e.kind==='related'&&(e.source===id||e.target===id)).map(e=>({edge:e,node:this.model.nodes.get(e.source===id?e.target:e.source)}));
  },
  scopeItems(){
    const {nodes,edges}=this.model,s=this.scope;
    if(s.kind==='root')return [...nodes.values()].filter(n=>n.kind==='group');
    if(s.kind==='group')return [...nodes.values()].filter(n=>n.gid===s.id);
    if(s.kind==='concept'){
      const ids=new Set(this.related(s.id).map(x=>x.node.id));
      const n=nodes.get(s.id);if(n?.gid)ids.add(n.gid);
      return [...ids].map(id=>nodes.get(id)).filter(Boolean);
    }
    const words=s.q.split(' ').filter(Boolean);
    return [...nodes.values()].filter(n=>n.kind==='entry'&&words.every(w=>norm(n.title+' '+n.body+' '+n.group+' '+(Help.article(n.entry)||[]).join(' ')).includes(w)));
  },
  render(){
    if(!this.cy||!this.model)return;
    const items=this.scopeItems();this.pageCount=Math.max(1,Math.ceil(items.length/this.pageSize));this.page=Math.min(this.page,this.pageCount-1);
    const shown=items.slice(this.page*this.pageSize,(this.page+1)*this.pageSize);
    const center=this.model.nodes.get(this.scope.id)||{id:'search',kind:'root',title:'Результаты поиска',body:''};
    this.visible=shown;this.center=center;
    const positions=new Map([[center.id,{x:0,y:0}]]);
    // Две колонки вокруг центрального понятия. Порядок стабилен, связи не меняют расположение.
    const left=Math.ceil(shown.length/2),right=shown.length-left;
    shown.forEach((n,i)=>{const isLeft=i<left,j=isLeft?i:i-left,len=isLeft?left:right;
      positions.set(n.id,{x:isLeft?-250:250,y:(j-(len-1)/2)*91});});
    const visible=new Set(positions.keys()),elements=[center,...shown].map(n=>({data:{id:n.id,title:n.title,kind:n.kind},position:positions.get(n.id),classes:(n.id===center.id?'center ':'')+(n.id===this.selected?'selected':'')}));
    const links=this.model.edges.filter(e=>visible.has(e.source)&&visible.has(e.target)&& (e.kind==='contains'||this.scope.kind==='concept'||e.source===center.id||e.target===center.id));
    if(this.scope.kind==='search')shown.forEach((n,i)=>links.push({id:'result'+i,source:center.id,target:n.id,label:'',kind:'contains'}));
    elements.push(...links.map(e=>({data:{...e}})));
    this.hover=null;Help.hide();this.cy.elements().remove();this.cy.add(elements);this.cy.layout({name:'preset',fit:false}).run();this.cy.resize();this.cy.fit(undefined,28);
    $('#hgPrev').disabled=this.page===0;$('#hgNext').disabled=this.page+1>=this.pageCount;$('#hgBack').disabled=!this.history.length;
    $('#hgStatus').textContent=items.length?(this.page*this.pageSize+1)+'–'+Math.min((this.page+1)*this.pageSize,items.length)+' из '+items.length:'Нет результатов';
    if(this.selected&&!visible.has(this.selected))this.selected=center.id;
    this.renderInfo();
  },
  renderInfo(){
    const n=this.model.nodes.get(this.selected)||this.center;
    const info=$('#hgInfo');if(!info)return;
    const itemButton=(item,label='')=>'<button class="hg-item" data-hg-id="'+esc(item.id)+'"><b>'+esc(item.title)+'</b>'+(label?'<span class="muted small">'+esc(label)+'</span>':'')+'</button>';
    if(n.kind!=='entry'){
      info.innerHTML='<h3>'+esc(n.title)+'</h3><p class="muted small">'+esc(n.body||'Выберите результат поиска.')+'</p>'+this.visible.map(x=>itemButton(x,x.kind==='entry'?x.group:'')).join('');
      return;
    }
    const related=this.related(n.id),parent=this.model.nodes.get(n.gid);
    info.innerHTML='<div class="small muted">'+esc(n.group)+'</div><h3>'+esc(n.title)+'</h3>'+Help.articleHtml(n.entry,true)+
      '<div class="row wrap" style="margin-top:12px"><button class="btn sm" data-hg-id="'+esc(parent.id)+'">В раздел</button>'+(related.length?'<button class="btn sm" data-hg-related="'+esc(n.id)+'">Связанные понятия на графе</button>':'')+'</div>'+
      (related.length?'<div class="section-title">Смысловые связи справки</div>'+related.map(r=>itemButton(r.node,(r.edge.source===n.id?'→ ':'← ')+r.edge.label)).join(''):'');
    info.scrollTop=0;
  }
};
