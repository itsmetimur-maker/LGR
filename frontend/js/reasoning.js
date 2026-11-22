'use strict';

/* Независимая модель рассуждений. Не использует Store, D, API или основную БД LifeGraph. */
const Reasoning = (() => {
  const KEY = 'lgr.reasoning.prototype.v1';
  const MODES = { goal: 'Целевое', research: 'Исследовательское' };
  const TASK_KINDS = {auto:'Автоматически',decision:'Выбор решения',
    planning:'Планирование',investigation:'Исследование',diagnosis:'Диагностика'};
  const TASK_SCOPES = {auto:'Не определена',actual:'Реальная ситуация',
    task_model:'Условная модель / головоломка'};
  const STATUSES = {
    open:'Открыто', planned:'Запланировано', active:'Выполняется',
    paused:'Приостановлено', awaiting:'Ожидает подтверждения',
    completed:'Завершено', stopped:'Остановлено', archived:'Архивировано'
  };
  const RESULTS = {
    decision:'Решение принято', conclusion:'Вывод сформирован',
    open_question:'Вопрос остался открытым', insufficient:'Данных недостаточно',
    multiple:'Несколько правдоподобных объяснений',
    deferred:'Исследование отложено', terminated:'Исследование прекращено'
  };
  const NODE_TYPES = {
    question:'Вопрос', hypothesis:'Гипотеза', fact:'Факт', observation:'Наблюдение',
    argument:'Аргумент', criterion:'Критерий', evidence:'Доказательство',
    alternative:'Альтернатива', interim:'Промежуточный вывод', conclusion:'Итоговый вывод / решение'
  };
  const EDGE_TYPES = {
    based_on:'Основано на', considers:'Рассматривает', tests:'Проверяет',
    supports:'Обосновывает', leads_to:'Приводит к', contradicts:'Противоречит'
  };
  const uid = p => p + '_' + (globalThis.crypto?.randomUUID ? crypto.randomUUID() : Date.now().toString(36)+'_'+Math.random().toString(36).slice(2,9));
  const clone = x => JSON.parse(JSON.stringify(x));
  const now = () => new Date().toISOString();
  const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  let state = {version:1, items:[], currentId:null, selectedNodeId:null};
  let listeners = [];
  let saveState = 'saved';
  function normalizeNode(n) {
    return {id:String(n.id || uid('node')), type:NODE_TYPES[n.type]?n.type:'fact',
      title:String(n.title || 'Без названия'), body:String(n.body || ''),
      x:Number.isFinite(n.x)?n.x:80, y:Number.isFinite(n.y)?n.y:80};
  }
  function normalizeItem(r) {
    return {id:String(r.id || uid('reasoning')), title:String(r.title || 'Новое рассуждение'),
      question:String(r.question || ''), mode:MODES[r.mode]?r.mode:'goal',
      taskKind:TASK_KINDS[r.taskKind]?r.taskKind:'auto',
      taskScope:TASK_SCOPES[r.taskScope]?r.taskScope:'auto',
      formalPlan:(r.formalPlan && typeof r.formalPlan==='object' &&
        !Array.isArray(r.formalPlan))?clone(r.formalPlan):null,
      formalizationReviews:(r.formalizationReviews &&
        typeof r.formalizationReviews==='object' &&
        !Array.isArray(r.formalizationReviews))?
        Object.fromEntries(Object.entries(r.formalizationReviews).slice(0,100).filter(
          ([text,kind])=>text.length>0&&text.length<=250&&
            ['input_needed','verification_needed','design_variable',
              'analysis_needed','unclear'].includes(kind))):{},
      criterionReviews:(Array.isArray(r.criterionReviews)?
        r.criterionReviews.filter(x=>x&&typeof x==='object'&&
          ['claimed_requirement','preference','process_dependency',
            'reported_parameter','unclear'].includes(x.kind)&&
          ['needs_evidence','user_considers_applicable',
            'user_considers_not_applicable','contested'].includes(x.finding)&&
          ['checkId','conditionText','conditionDetail','reference','excerpt',
            'applicabilityReason','sourceId','sourceTitle','sourceBody'].every(k=>
            typeof x[k]==='string')&&x.applicabilityReason.trim()&&
          x.applicabilityReason.length<=1600&&x.reference.length<=700&&
          x.excerpt.length<=1500).slice(-100).map(x=>({
            checkId:x.checkId,conditionText:x.conditionText,
            conditionDetail:x.conditionDetail,kind:x.kind,
            finding:x.finding,reference:x.reference,excerpt:x.excerpt,
            applicabilityReason:x.applicabilityReason,
            sourceId:x.sourceId,sourceTitle:x.sourceTitle,sourceBody:x.sourceBody
          })):[]),
      decisionAssessments:(Array.isArray(r.decisionAssessments)?
        r.decisionAssessments.filter(x=>x&&typeof x==='object'&&
          typeof x.optionId==='string'&&typeof x.checkId==='string'&&
          typeof x.optionTitle==='string'&&typeof x.optionDescription==='string'&&
          typeof x.conditionText==='string'&&typeof x.conditionDetail==='string'&&
          ['undetermined','appears_met','appears_unmet','not_applicable'].includes(x.finding)&&
          ['user_statement','observation','document','calculation'].includes(x.basisKind)&&
          typeof x.basis==='string'&&typeof x.sourceId==='string'&&
          typeof x.sourceTitle==='string'&&typeof x.sourceBody==='string'&&
          x.basis.length>0&&x.basis.length<=1800&&
          x.sourceTitle.length<=700&&x.sourceBody.length<=5000).slice(-400).map(x=>({
            optionId:x.optionId,checkId:x.checkId,optionTitle:x.optionTitle,
            optionDescription:x.optionDescription,conditionText:x.conditionText,
            conditionDetail:x.conditionDetail,finding:x.finding,
            basisKind:x.basisKind,basis:x.basis,sourceId:x.sourceId,
            sourceTitle:x.sourceTitle,sourceBody:x.sourceBody
          })):[]),
      status:STATUSES[r.status]?r.status:'open', result:RESULTS[r.result]?r.result:'',
      createdAt:r.createdAt || now(), updatedAt:r.updatedAt || now(),
      dialogue:(Array.isArray(r.dialogue)?r.dialogue:[]).filter(x=>x && typeof x.question==='string')
        .slice(-300).map(x=>({id:String(x.id || uid('dialogue')),
          question:String(x.question),answer:String(x.answer || ''),
          outcome:['card','dialogue','rejected'].includes(x.outcome)?x.outcome:'dialogue',
          cardId:String(x.cardId || ''),cardType:String(x.cardType || ''),
          reason:String(x.reason || ''),createdAt:x.createdAt || now()})),
      nodes:(Array.isArray(r.nodes)?r.nodes:[]).map(normalizeNode),
      edges:(Array.isArray(r.edges)?r.edges:[]).filter(e=>e && e.source && e.target)
        .map(e=>({id:String(e.id || uid('edge')),source:String(e.source),target:String(e.target),
          type:EDGE_TYPES[e.type]?e.type:'based_on',context:String(e.context || '')}))
        .filter(e=>r.nodes?.some(n=>String(n.id)===e.source) && r.nodes?.some(n=>String(n.id)===e.target)),
      viewport:r.viewport && Number.isFinite(r.viewport.zoom) ? {zoom:r.viewport.zoom,pan:{x:Number(r.viewport.pan?.x)||0,y:Number(r.viewport.pan?.y)||0}} : {zoom:1,pan:{x:0,y:0}}};
  }
  function persist() {
    try { localStorage.setItem(KEY, JSON.stringify(state)); saveState='saved'; }
    catch(e) { saveState='error'; console.error('Reasoning storage error',e); }
    notify();
  }
  function notify(){ listeners.forEach(fn=>{try{fn()}catch(e){console.error(e)}}); }
  function load() {
    try {
      const raw=localStorage.getItem(KEY);
      if(raw){const parsed=JSON.parse(raw); if(parsed && parsed.version===1 && Array.isArray(parsed.items)){
        state={version:1,items:parsed.items.map(normalizeItem),currentId:parsed.currentId||null,selectedNodeId:parsed.selectedNodeId||null};
      }}
    } catch(e) { console.error('Не удалось загрузить рассуждения',e); saveState='error'; }
    if(!state.items.some(x=>x.id===state.currentId)) state.currentId=state.items[0]?.id||null;
  }
  const current=()=>state.items.find(x=>x.id===state.currentId)||null;
  const selectedNode=()=>current()?.nodes.find(n=>n.id===state.selectedNodeId)||null;
  function changed(){const r=current();if(r)r.updatedAt=now();persist();}
  function create(data={}) {
    const r=normalizeItem({...data,id:uid('reasoning'),createdAt:now(),updatedAt:now(),nodes:[],edges:[]});
    state.items.unshift(r);state.currentId=r.id;state.selectedNodeId=null;persist();return r;
  }
  function select(id){if(!state.items.some(x=>x.id===id))return;state.currentId=id;state.selectedNodeId=null;persist();}
  function showList(){state.currentId=null;state.selectedNodeId=null;persist();}
  function selectNode(id){state.selectedNodeId=current()?.nodes.some(n=>n.id===id)?id:null;notify();}
  function update(patch){const r=current();if(!r)return;Object.assign(r,patch);changed();}
  function remove(id){const i=state.items.findIndex(x=>x.id===id);if(i<0)return;state.items.splice(i,1);if(state.currentId===id){state.currentId=state.items[0]?.id||null;state.selectedNodeId=null;}persist();}
  function addDialogue(question, answer='', outcome='dialogue', cardId='', cardType='', reason='') {
    const r=current();if(!r||!String(question).trim())return null;
    const row={id:uid('dialogue'),question:String(question),answer:String(answer),
      outcome:['card','dialogue','rejected'].includes(outcome)?outcome:'dialogue',
      cardId:String(cardId),cardType:String(cardType),reason:String(reason),createdAt:now()};
    r.dialogue.push(row);
    r.dialogue=r.dialogue.slice(-300);
    changed();return row;
  }
  function addNode(type='fact', title=NODE_TYPES[type], body='') {
    const r=current();if(!r||!NODE_TYPES[type])return null;
    const i=r.nodes.length, n=normalizeNode({id:uid('node'),type,title,body,x:80+(i%4)*210,y:70+Math.floor(i/4)*150});
    r.nodes.push(n);state.selectedNodeId=n.id;changed();return n;
  }
  function updateNode(id,patch){const r=current(),n=r?.nodes.find(x=>x.id===id);if(!n)return;Object.assign(n,patch);changed();}
  function removeNode(id){const r=current();if(!r)return;r.nodes=r.nodes.filter(n=>n.id!==id);r.edges=r.edges.filter(e=>e.source!==id&&e.target!==id);if(state.selectedNodeId===id)state.selectedNodeId=null;changed();}
  function addEdge(source,target,type,context=''){
    const r=current();if(!r||source===target||!r.nodes.some(n=>n.id===source)||!r.nodes.some(n=>n.id===target))return false;
    if(r.edges.some(e=>e.source===source&&e.target===target&&e.type===type))return false;
    r.edges.push({id:uid('edge'),source,target,type:EDGE_TYPES[type]?type:'based_on',context});changed();return true;
  }
  function updateEdge(id,patch){const e=current()?.edges.find(x=>x.id===id);if(!e)return;Object.assign(e,patch);changed();}
  function removeEdge(id){const r=current();if(!r)return;r.edges=r.edges.filter(e=>e.id!==id);changed();}
  function setViewport(v){const r=current();if(!r)return;r.viewport={zoom:v.zoom,pan:{x:v.pan.x,y:v.pan.y}};try{localStorage.setItem(KEY,JSON.stringify(state));saveState='saved';}catch(e){saveState='error';}}
  function exportJSON(){return JSON.stringify({format:'lifegraph-reasoning',version:1,exportedAt:now(),items:state.items},null,2);}
  function importJSON(raw,replace=false){
    const d=typeof raw==='string'?JSON.parse(raw):raw;
    if(!d||d.format!=='lifegraph-reasoning'||d.version!==1||!Array.isArray(d.items))throw new Error('Файл не является экспортом рассуждений LifeGraph версии 1.');
    const imported=d.items.map(normalizeItem);
    if(imported.length>500)throw new Error('Слишком много рассуждений в одном файле (максимум 500).');
    const existing=replace?[]:state.items;
    const ids=new Set(existing.map(item=>item.id));
    for(const item of imported){
      while(ids.has(item.id)) item.id=uid('reasoning');
      ids.add(item.id);
    }
    state.items=[...imported,...existing];state.currentId=state.items[0]?.id||null;state.selectedNodeId=null;persist();
  }
  function subscribe(fn){listeners.push(fn);return()=>listeners=listeners.filter(x=>x!==fn);}
  function snapshot(){return clone(state);}
  return {MODES,TASK_KINDS,TASK_SCOPES,STATUSES,RESULTS,NODE_TYPES,EDGE_TYPES,esc,load,current,selectedNode,items:()=>state.items,
    create,select,showList,selectNode,update,remove,addDialogue,addNode,updateNode,removeNode,addEdge,updateEdge,removeEdge,
    setViewport,exportJSON,importJSON,subscribe,snapshot,get saveState(){return saveState;}};
})();
