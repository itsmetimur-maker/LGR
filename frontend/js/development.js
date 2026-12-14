/* Reflection and development are views of existing personal records and graph nodes. */
(function(){
  'use strict';
  const empty=t=>'<div class="muted small">'+esc(t)+'</div>';
  const link=(v,label)=>'<a class="ov-link" href="#'+v+'" data-act="view" data-v="'+v+'" data-lg-icon="'+v+'">'+esc(label)+' →</a>';
  const byRecent=(a,b)=>(b.t||0)-(a.t||0);
  const mark=id=>'Рефлексия · Inbox '+id;
  const clip=(s,n)=>String(s||'').length>n?String(s).slice(0,n)+'…':String(s||'');
  const responseHtml=state=>state.busy?empty('ИИ анализирует запрос…'):state.error?'<div role="alert" class="muted">'+esc(state.error)+'</div>':state.reply? (state.replyProvider?'<div class="small muted">Внешний ИИ · '+esc(state.replyProvider)+'</div>':'')+'<div class="lg-ai-reply">'+AI.md(state.reply)+'</div>'+((state.sources||[]).length?'<div class="small muted">Источники: '+state.sources.map(s=>'<div>['+esc(s.key)+'] '+AI.srcLink(s)+'</div>').join('')+'</div>':''):empty('Ответ появится здесь после запроса. Он не станет вашим выводом автоматически.');
  const resultState=()=>({busy:false,reply:'',sources:[],error:'',conclusion:'',application:'',input:'',mode:'auto',replyProvider:''});
  function stateFor(view,id){if(!view.states.has(id))view.states.set(id,resultState());return view.states.get(id);}
  function refresh(view){if(Views[App.view]===view)App.renderView();}
  async function ask(view,state,prompt,focus,withWeb=false){
    if(state.busy)return;
    if(!AI.on){state.error='Локальный ИИ недоступен. Можно продолжить самостоятельно или включить ИИ в настройках.';refresh(view);return;}
    state.busy=true;state.error='';refresh(view);
    try{
      const queries=withWeb&&AI.status?.web?await AI.confirmWeb(prompt):null;
      if(withWeb&&!queries){state.error='Поиск отменён или интернет-источник недоступен.';return;}
      const r=await AI.ask('assistant',prompt,queries,focus);
      state.reply=String(r.reply||'');state.replyProvider='';state.sources=Array.isArray(r.sources)?r.sources:[]; // Never apply returned graph commands.
      if(!state.reply)state.error='ИИ не вернул содержательный ответ.';
    }catch(e){state.error='Не удалось получить ответ: '+e.message;}
    finally{state.busy=false;refresh(view);}
  }
  function bindInput(id,state,key){const el=$('#'+id);if(el)el.addEventListener('input',()=>{state[key]=el.value;});}
  function historyContext(items,limit=6){
    return [...items].sort(byRecent).slice(0,limit).map(x=>{
      const label=ExternalAI.isSource(x.source)?'Материал внешнего ИИ ('+x.source+')':'Запись / вывод пользователя';
      return '['+(x.date||recordDate(x))+'] '+label+': '+clip(x.text,1000)+(x.application?' | Применение: '+clip(x.application,300):'');
    }).join('\n')||'Нет сохранённых материалов.';
  }
  function linkedHistory(ids,excludeId){
    const matches=x=>(x.nodeIds||[]).some(id=>ids.includes(id))&&x.id!==excludeId;
    return [...(D.s.inbox||[]).filter(matches),...(D.s.discoveries||[]).filter(matches)];
  }
  function reflectionHistory(item){
    return (D.s.discoveries||[]).filter(x=>x.source===mark(item.id)||ExternalAI.isSource(x.source,mark(item.id)));
  }
  function request(view,state,prompt,focus,scope,nodeIds,withWeb=false){
    if(state.busy)return;
    if(!withWeb&&ExternalAI.shouldUse(state)){
      ExternalAI.open({prompt,scope,accept:({reply,provider,source,save})=>{
        if(save&&!Ops.saveDiscovery({date:todayISO(),text:reply,source,nodeIds}))return false;
        state.reply=reply;state.replyProvider=provider;state.sources=[];state.error='';refresh(view);
        return true;
      }});
      return;
    }
    ask(view,state,prompt,focus,withWeb);
  }
  function conclusions(items){
    return items.map(x=>'<div class="lg-result"><div class="small muted">'+esc(fmtDateY(x.date))+(ExternalAI.isSource(x.source)?' · '+esc(x.source):'')+'</div><div class="lg-preserve">'+esc(x.text)+'</div>'+(x.application?'<div class="small muted">Применение: '+esc(x.application)+'</div>':'')+'<button class="btn sm ghost" data-act="discoveryEdit" data-id="'+esc(x.id)+'">Открыть / изменить</button></div>').join('')||empty('Пока нет сохранённых выводов.');
  }
  Views.reflection={
    title:'Рефлексия',selected:null,states:new Map(),draft:'',search:'',
    toolbar(){return '<div class="ov-toolbar">'+link('journal','Рабочие и личные заметки')+link('knowledge','Накопленные знания')+link('analytics','Анализ периода')+'</div>';},
    render(){
      const all=[...(D.s.inbox||[])].sort(byRecent);
      if(!all.some(x=>x.id===this.selected))this.selected=all[0]?.id||null;
      const item=all.find(x=>x.id===this.selected), state=item?stateFor(this,item.id):null;
      const items=all.filter(x=>!this.search||norm(x.text).includes(norm(this.search)));
      return '<div class="lg-workspace lg-reflection-workspace"><section class="card lg-library"><h3 data-lg-icon="reflection">Поток мыслей</h3><div class="muted small">Наблюдения, вопросы, идеи. Волшебная палочка превращает мысль в элемент графа.</div><textarea class="inp" id="reflectionNew" rows="3" maxlength="20000" placeholder="Что я заметил или понял?">'+esc(this.draft)+'</textarea><button class="btn primary" id="reflectionAdd">Записать мысль</button><input class="inp" id="reflectionSearch" placeholder="Поиск по мыслям" value="'+esc(this.search)+'"><div id="reflectionItems">'+this.list(items)+'</div></section><section class="lg-main">'+(item?'<div class="card"><div class="row"><h3 style="flex:1;margin:0" data-lg-icon="reflection">Осмысление</h3><button class="btn sm" data-act="inboxEdit" data-id="'+esc(item.id)+'">Изменить мысль</button></div><div class="small muted">'+esc(fmtTime(item.t))+'</div><div class="lg-preserve lg-thought">'+esc(item.text)+'</div><label class="fld"><span>Что хотелось бы понять? (необязательно)</span><textarea id="reflectionQuestion" class="inp" rows="2" maxlength="4000">'+esc(state.input)+'</textarea></label>'+ExternalAI.modeHtml(state)+'<div class="row wrap"><button class="btn primary" id="reflectionAsk" '+(state.busy?'disabled':'')+'>Обсудить с ИИ</button><button class="btn" id="reflectionWeb" '+(state.busy||!AI.status?.web?'disabled':'')+'>С внешним поиском</button></div></div><div class="card"><h3 data-lg-icon="ai">Взгляд ИИ</h3><div class="small muted">Гипотезы и вопросы для проверки, не установленные факты.</div>'+responseHtml(state)+'</div><div class="card"><h3 data-lg-icon="discovery">Мой вывод</h3><textarea class="inp" rows="4" id="reflectionConclusion" maxlength="20000" placeholder="Что я сам понял?">'+esc(state.conclusion)+'</textarea><label class="fld"><span>Как применить в жизни? (необязательно)</span><textarea id="reflectionApplication" rows="2" class="inp" maxlength="4000">'+esc(state.application)+'</textarea></label><button class="btn primary" id="reflectionSave">Сохранить вывод в знания</button></div><div class="card"><h3 data-lg-icon="journal">Выводы по этой мысли</h3>'+conclusions(reflectionHistory(item).sort(byRecent))+'</div>':'<div class="card"><h3 data-lg-icon="reflection">Начните с мысли</h3>'+empty('Запишите наблюдение или выберите существующую запись.')+'</div>')+'</section></div>';
    },
    list(items){return items.map(x=>{
      const node=Ops.thoughtElement(x.id);
      const label=node?(node.archived?'Открыть архивный элемент':'Открыть элемент на графе'):'Преобразовать мысль в элемент графа';
      const type=recordType(x.type), category=JOURNAL_TYPES[type]||JOURNAL_TYPES.entry;
      return '<div class="lg-thought-row"><button type="button" class="lg-list-item '+(x.id===this.selected?'selected':'')+'" data-act="reflectNote" data-id="'+esc(x.id)+'" title="'+esc(x.text)+'"><small>'+esc(fmtTime(x.t))+'</small><span class="lg-thought-content"><span class="lg-thought-type-icon" title="'+esc(category)+'" aria-label="Тип записи: '+esc(category)+'">'+recordGlyph(type,'lg-glyph')+'</span><span class="lg-thought-preview">'+esc(clip(x.text,240))+'</span></span></button>'+
        '<button type="button" class="btn ghost lg-thought-wand'+(node?' converted':'')+'" data-act="convertThought" data-id="'+esc(x.id)+'" title="'+esc(label)+'" aria-label="'+esc(label)+'">'+LGRIcons.glyph('wand')+(node?'<span class="lg-thought-converted" aria-hidden="true">✓</span>':'')+'</button></div>';
    }).join('')||empty('Мысли не найдены.');},
    after(){
      const input=$('#reflectionNew'),search=$('#reflectionSearch');
      input.oninput=()=>{this.draft=input.value;};
      $('#reflectionAdd').onclick=()=>{const text=this.draft;if(!text.trim())return input.focus();this.draft='';const item=Ops.saveInbox(text,null,{type:'thought'});if(!item){this.draft=text;toast('Не удалось сохранить мысль','bad');return;}this.selected=item.id;refresh(this);};
      search.oninput=()=>{this.search=search.value;$('#reflectionItems').innerHTML=this.list([...(D.s.inbox||[])].sort(byRecent).filter(x=>!this.search||norm(x.text).includes(norm(this.search))));};
      const item=(D.s.inbox||[]).find(x=>x.id===this.selected);if(!item)return;
      const state=stateFor(this,item.id);
      ExternalAI.bindMode(state);bindInput('reflectionQuestion',state,'input');bindInput('reflectionConclusion',state,'conclusion');bindInput('reflectionApplication',state,'application');
      const run=web=>{
        const related=[...new Map([...reflectionHistory(item),...linkedHistory(item.nodeIds||[],item.id)].map(x=>[x.id,x])).values()];
        const prompt='Помоги осмыслить мою мысль, не изменяя граф и не выдавая гипотезы за факты. Отдели наблюдение от интерпретации. Предложи одну полезную альтернативную точку зрения и один вопрос для углубления, не подменяй мой вывод. Используй только предоставленный контекст; материалы ИИ не являются подтверждёнными фактами.\nМоя мысль: '+item.text+'\nМой вопрос: '+state.input+'\nСвязанный контекст (до 6 записей):\n'+historyContext(related)+'\nПредыдущий ответ ИИ в этом сеансе: '+clip(state.reply,4000);
        request(this,state,prompt,null,mark(item.id),item.nodeIds||[],web);
      };
      $('#reflectionAsk').onclick=()=>run(false);$('#reflectionWeb').onclick=()=>run(true);
      $('#reflectionSave').onclick=()=>{if(!state.conclusion.trim())return $('#reflectionConclusion').focus();const text=state.conclusion,application=state.application;state.conclusion='';state.application='';if(!Ops.saveDiscovery({date:todayISO(),text,source:mark(item.id),application})){state.conclusion=text;state.application=application;toast('Не удалось сохранить вывод','bad');refresh(this);}else toast('Ваш вывод сохранён в знаниях',null,true);};
    }
  };
  Views.development={
    title:'Развитие',selected:null,states:new Map(),
    toolbar(){return '<div class="ov-toolbar"><button class="btn sm primary" data-act="newSkill">+ Навык</button>'+link('tree','Цели и навыки')+link('settings','Библиотека и источники')+'</div>';},
    render(){
      const skills=D.nodes('skill').sort((a,b)=>a.title.localeCompare(b.title,'ru'));if(!skills.some(n=>n.id===this.selected))this.selected=skills[0]?.id||null;
      const n=skills.find(x=>x.id===this.selected), state=n?stateFor(this,n.id):null;
      const sources=n?D.out(n.id,'uses').map(e=>D.node(e.target)).filter(x=>x&&!x.archived):[];
      return '<div class="lg-workspace"><section class="card lg-library"><h3 data-lg-icon="skill">Мои навыки</h3><div class="muted small">Развивайте то, что важно именно вам.</div>'+skills.map(x=>'<button class="lg-list-item '+(x.id===this.selected?'selected':'')+'" data-act="developSkill" data-id="'+esc(x.id)+'">'+esc(x.title)+'</button>').join('')+'<button class="btn sm" data-act="newSkill">+ Создать навык</button></section><section class="lg-main">'+(n?'<div class="card"><div class="row"><h3 style="flex:1;margin:0" data-lg-icon="skill">'+esc(n.title)+'</h3><button class="btn sm" data-act="sel" data-id="'+esc(n.id)+'">Свойства навыка</button></div><div class="lg-preserve">'+esc(n.desc||'Цель развития пока не описана.')+'</div><div class="small muted">Ранее заданный уровень: '+esc(n.level??'—')+' → '+esc(n.targetLevel??'—')+' (самооценка, не результат диагностики)</div><h4 data-lg-icon="resource">Связанные ресурсы</h4>'+ (sources.map(s=>'<button class="ov-link" data-act="sel" data-id="'+esc(s.id)+'">'+esc(s.title)+'</button>').join(' · ')||empty('Пока нет связанных ресурсов.'))+'<div class="small muted">ИИ может использовать включённую библиотеку. Индивидуальный выбор загруженных документов для навыка пока не реализован.</div></div><div class="card"><h3 data-lg-icon="action">Практика с ИИ</h3><label class="fld"><span>Что хочу отработать / мой ответ на задание</span><textarea class="inp" id="skillPractice" rows="5" maxlength="20000" placeholder="Например: хочу потренировать письменную речь…">'+esc(state.input)+'</textarea></label>'+ExternalAI.modeHtml(state)+'<div class="row wrap"><button class="btn primary" id="skillTask" '+(state.busy?'disabled':'')+'>Получить задание</button><button class="btn" id="skillFeedback" '+(state.busy?'disabled':'')+'>Разобрать мой ответ</button></div></div><div class="card"><h3 data-lg-icon="ai">Обратная связь наставника</h3>'+responseHtml(state)+'</div><div class="card"><h3 data-lg-icon="orient">Что я понял и что тренировать дальше</h3><textarea class="inp" rows="4" id="skillConclusion" maxlength="20000">'+esc(state.conclusion)+'</textarea><button class="btn primary" id="skillSave">Сохранить результат практики</button></div><div class="card"><h3 data-lg-icon="journal">История практики и знаний по навыку</h3>'+conclusions((D.s.discoveries||[]).filter(x=>(x.nodeIds||[]).includes(n.id)).sort(byRecent))+'</div>':'<div class="card"><h3 data-lg-icon="skill">Создайте первый навык</h3>'+empty('Например: английский язык, письменная речь или системное мышление.')+'</div>')+'</section></div>';
    },
    after(){
      const n=D.node(this.selected);if(!n||n.type!=='skill')return;const state=stateFor(this,n.id);
      ExternalAI.bindMode(state);bindInput('skillPractice',state,'input');bindInput('skillConclusion',state,'conclusion');
      const run=feedback=>{
        if(feedback&&!state.input.trim())return $('#skillPractice').focus();
        const resources=D.out(n.id,'uses').map(e=>D.node(e.target)).filter(x=>x&&!x.archived).map(x=>x.title+': '+(x.desc||'')).join('\n');
        const prompt='Ты наставник по навыку '+n.title+'. Цель пользователя: '+(n.desc||'не указана')+'\nСамооценка уровня: '+(n.level??'не указана')+'; желаемый уровень: '+(n.targetLevel??'не указан')+'\nСвязанные ресурсы: '+resources+'\nИстория навыка (до 6 последних связанных записей и материалов):\n'+historyContext(linkedHistory([n.id]))+'\n'+(feedback?'Разбери ответ, отдельно объясни конкретные удачные места и ошибки, предложи проверяемое следующее упражнение. Не присваивай числовой уровень без достаточных оснований.':'Предложи одно короткое практическое задание с критериями успеха, либо одно диагностическое задание, если уровень неизвестен. Не придумывай достижения.')+'\nКонтекст/ответ пользователя: '+state.input+'\nПредыдущее задание или обратная связь ИИ (если есть): '+clip(state.reply,4000)+'\nИспользуй только предоставленные сведения об истории пользователя; материалы ИИ не являются подтверждёнными достижениями. Не изменяй граф.';
        request(this,state,prompt,n.id,'Практика навыка',[n.id]);
      };
      $('#skillTask').onclick=()=>run(false);$('#skillFeedback').onclick=()=>run(true);
      $('#skillSave').onclick=()=>{if(!state.conclusion.trim())return $('#skillConclusion').focus();const text=state.conclusion;state.conclusion='';if(!Ops.saveDiscovery({date:todayISO(),text,source:'Практика навыка',nodeIds:[n.id]})){state.conclusion=text;toast('Не удалось сохранить результат','bad');refresh(this);}else toast('Результат сохранён',null,true);};
    }
  };
})();