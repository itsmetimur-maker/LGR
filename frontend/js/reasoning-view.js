'use strict';

/* Экран рассуждений. Все операции работают только с автономной моделью Reasoning. */
const ReasoningView = {
  title:'Задачи и решения',
  expertMode:false,
  toggleExpertMode(){this.expertMode=!this.expertMode;App.renderView();},
  toolbar(){
    const r=Reasoning.current();
    if(!r)return '<button class="btn primary" data-act="reasoningNew">+ Новая задача</button><label class="btn">Импорт JSON<input type="file" accept=".json,application/json" data-ch="reasoningImport" hidden></label>';
    const types=Object.entries(Reasoning.NODE_TYPES).map(x=>'<option value="'+x[0]+'">'+x[1]+'</option>').join('');
    return '<button class="btn" data-act="reasoningBack">← Все задачи</button>'+
      '<button class="btn sm" data-act="reasoningToggleExpert">'+
      (this.expertMode?'Скрыть экспертные инструменты':'Экспертные инструменты')+'</button>'+
      (this.expertMode?'<select class="inp sm" id="reasoningNewType" title="Тип новой карточки">'+types+'</select>'+
        '<button class="btn" data-act="reasoningNewNode">+ Карточка</button>'+
        '<button class="btn" data-act="reasoningAddEdge">+ Связь</button>'+
        '<button class="btn" data-act="reasoningAnalyze">Разобрать карту</button>'+
        '<button class="btn" data-act="reasoningWebChat">Разобрать в чате</button>'+
        '<button class="btn" data-act="reasoningChatSettings">Настройки чата</button>'+
        '<button class="btn" data-act="reasoningCopyPrompt">Скопировать промпт</button>'+
        '<button class="btn" data-act="reasoningExport">Экспорт</button>'+
        '<label class="btn">Импорт<input type="file" accept=".json,application/json" '+
        'data-ch="reasoningImport" hidden></label>'+
        '<button class="btn danger" data-act="reasoningDelete">Удалить</button>':'');
  },
  render(){
    const items=Reasoning.items(),r=Reasoning.current();
    if(!r){
      this.workspaceHtml='';
      const cards=items.map(x=>'<button class="reasoning-item" data-act="reasoningOpen" data-id="'+Reasoning.esc(x.id)+'"><h3>'+Reasoning.esc(x.title)+'</h3><p>'+Reasoning.esc(x.question||'Исходный вопрос не задан')+'</p><div class="row wrap"><span class="pill">'+Reasoning.MODES[x.mode]+'</span><span class="pill">'+Reasoning.STATUSES[x.status]+'</span><span class="pill">'+x.nodes.length+' карточек · '+x.edges.length+' связей</span></div></button>').join('');
      return '<div class="reasoning-list"><div class="row" style="margin-bottom:14px"><div><h2 style="margin:0 0 4px">Задачи и решения</h2><div class="muted small">Самостоятельные исследования и решения, отдельно от основного графа LifeGraph</div></div><span style="flex:1"></span><button class="btn primary" data-act="reasoningNew">+ Новая задача</button></div>'+(cards?'<div class="reasoning-list-grid">'+cards+'</div>':'<div class="reasoning-empty"><div><div style="font-size:34px;margin-bottom:8px">⌘</div><b>Пока нет задач</b><p>Создайте первое пространство для исследования вопроса или проработки решения.</p><button class="btn primary" data-act="reasoningNew">Создать задачу</button></div></div>')+'</div>';
    }
    const n=Reasoning.selectedNode();
    const edges=n?r.edges.filter(e=>e.source===n.id||e.target===n.id):[];
    let inspector='';
    if(n){
      inspector='<h3>Рабочая область</h3><div class="section-title">Карточка</div><label class="fld"><span>Тип</span><select class="inp" data-rnch="type">'+Object.entries(Reasoning.NODE_TYPES).map(x=>'<option value="'+x[0]+'" '+(n.type===x[0]?'selected':'')+'>'+x[1]+'</option>').join('')+'</select></label><label class="fld"><span>Название</span><input class="inp" data-rnch="title" value="'+Reasoning.esc(n.title)+'"></label><label class="fld"><span>Содержание</span><textarea class="inp" rows="7" data-rnch="body">'+Reasoning.esc(n.body)+'</textarea></label><div class="section-title">Связи карточки ('+edges.length+')</div>';
      inspector+=edges.map(e=>{const other=r.nodes.find(x=>x.id===(e.source===n.id?e.target:e.source));return '<div class="lnk"><span class="nm" style="white-space:normal">'+(e.source===n.id?'→':'←')+' '+Reasoning.esc(Reasoning.EDGE_TYPES[e.type])+' · '+Reasoning.esc(other?.title||'карточка удалена')+'</span><button class="btn sm ghost danger" data-act="reasoningDeleteEdge" data-id="'+Reasoning.esc(e.id)+'">×</button></div><label class="fld"><span>Тип связи</span><select class="inp" data-rech="type" data-id="'+Reasoning.esc(e.id)+'">'+Object.entries(Reasoning.EDGE_TYPES).map(x=>'<option value="'+x[0]+'" '+(e.type===x[0]?'selected':'')+'>'+x[1]+'</option>').join('')+'</select></label><label class="fld"><span>Контекст связи</span><textarea class="inp" rows="2" data-rech="context" data-id="'+Reasoning.esc(e.id)+'">'+Reasoning.esc(e.context)+'</textarea></label>';}).join('')||'<div class="small muted">Связей пока нет</div>';
      inspector+='<button class="btn sm danger" style="margin-top:14px" data-act="reasoningDeleteNode" data-id="'+Reasoning.esc(n.id)+'">Удалить карточку</button>';
    }else{
      const colors=['#5278d8','#9a6bd3','#398b72','#4a9ba8','#b17b3e','#78869a','#3d8c9c','#b46c83','#718b50','#2f9e6b'];
      inspector='<h3>Рабочая область</h3><p class="muted small">Выберите карточку, чтобы изменить её содержание и просмотреть связи.</p><div class="section-title">Типы карточек</div>'+Object.entries(Reasoning.NODE_TYPES).map((x,i)=>'<div class="small" style="margin:5px 0"><span class="reasoning-type-dot" style="background:'+colors[i]+'"></span>'+x[1]+'</div>').join('')+'<p class="faint small" style="margin-top:16px">Перетаскивайте карточки мышью. Колесо — масштаб, Ctrl + колесо — быстрый масштаб под курсором, перетаскивание пустого поля — перемещение пространства.</p>';
    }
    this.workspaceHtml=inspector;
    const options=(obj,val)=>Object.entries(obj).map(x=>'<option value="'+x[0]+'" '+(val===x[0]?'selected':'')+'>'+x[1]+'</option>').join('');
    return '<div class="reasoning-shell"><div class="reasoning-head"><div class="row wrap"><input class="inp" style="font-size:17px;font-weight:650;max-width:440px" data-rch="title" value="'+Reasoning.esc(r.title)+'" aria-label="Название рассуждения"><span class="pill">'+Reasoning.MODES[r.mode]+'</span><span class="small muted">'+r.nodes.length+' карточек · '+r.edges.length+' связей</span></div><label class="fld" style="margin-top:8px"><span>Исходный вопрос</span><textarea class="inp" rows="2" data-rch="question" placeholder="Какой вопрос исследуем?">'+Reasoning.esc(r.question)+'</textarea></label>'+(this.expertMode?'<div class="reasoning-meta">':'<div class="reasoning-meta" style="display:none">')+'<label><span>Режим</span><select class="inp" data-rch="mode">'+options(Reasoning.MODES,r.mode)+'</select></label><label><span>Метод решения</span><select class="inp" data-rch="taskKind">'+options(Reasoning.TASK_KINDS,r.taskKind||'auto')+'</select></label><label><span>Область задачи</span><select class="inp" data-rch="taskScope">'+options(Reasoning.TASK_SCOPES,r.taskScope||'auto')+'</select></label><label><span>Статус процесса</span><select class="inp" data-rch="status">'+options(Reasoning.STATUSES,r.status)+'</select></label><label><span>Результат</span><select class="inp" data-rch="result"><option value="">Пока не определён</option>'+options(Reasoning.RESULTS,r.result)+'</select></label><label><span>Сохранение</span><div class="inp" style="background:var(--surface2)">'+(Reasoning.saveState==='error'?'Ошибка сохранения':'Автоматически')+'</div></label></div></div><div class="reasoning-work"><div class="reasoning-canvas-wrap"><div id="reasoningCy"></div>'+(this.expertMode?'<div class="reasoning-canvas-tools">':'<div class="reasoning-canvas-tools" style="display:none">')+'<button class="btn sm" id="reasoningPickEdge" aria-pressed="false">Связать мышью</button> <span id="reasoningPickHint" role="status"></span> <button class="btn sm" data-act="reasoningArrange"'+(r.nodes.length?'':' disabled')+'>Перестроить схему</button> <button class="btn sm" data-act="reasoningFit">Вписать граф</button></div></div><aside class="reasoning-inspector"><section class="reasoning-guidance" aria-label="Помощник принятия решений"><div class="reasoning-guidance-title">Помощник принятия решений</div>'+this.methodPanel(r)+(this.expertMode?'<button class="btn primary reasoning-guidance-action" data-act="reasoningNextStep">Продолжить рассуждение</button><div id="reasoningNextStepPanel" aria-live="polite">'+this.nextStepPanel(r)+'</div><div id="reasoningVariantsPanel" aria-live="polite">'+this.variantsPanel(r)+'</div><div id="reasoningComparisonPanel" aria-live="polite">'+this.comparisonPanel(r)+'</div><details class="reasoning-dialogue"><summary>История уточнений ('+(r.dialogue||[]).length+')</summary>'+this.dialoguePanel(r)+'</details>':'')+'</section>'+(this.expertMode?'<div id="reasoningAnalysis" aria-live="polite">'+this.analysisPanel(r)+'</div>':'')+'</aside></div><div class="reasoning-foot"><span>'+r.nodes.length+' карточек</span><span>·</span><span>'+r.edges.length+' связей</span><span class="spacer"></span>'+(this.expertMode?'<button class="btn sm" data-act="reasoningFinish">Завершить</button>':'')+'<span>Расположение сохраняется автоматически</span></div></div>';
  },
  after(){
    const navItems=document.getElementById('navItems');
    let workspace=document.getElementById('reasoningWorkspaceSidebar');
    if(!workspace){
      workspace=document.createElement('section');
      workspace.id='reasoningWorkspaceSidebar';
      workspace.setAttribute('aria-label','Рабочая область');
      navItems.insertAdjacentElement('afterend',workspace);
    }
    workspace.innerHTML=this.workspaceHtml||'<h3>Рабочая область</h3><p class="small muted">Откройте задачу, чтобы увидеть её карточки.</p>';
    if(!Reasoning.current())return;
    ReasoningGraph.mount('reasoningCy');
    document.querySelectorAll('#view [data-rch]').forEach(el=>el.addEventListener('change',()=>{Reasoning.update({[el.dataset.rch]:el.value});App.renderView();}));
    document.querySelectorAll('#view [data-rnch], #reasoningWorkspaceSidebar [data-rnch]').forEach(el=>el.addEventListener('change',()=>{const n=Reasoning.selectedNode();if(!n)return;Reasoning.updateNode(n.id,{[el.dataset.rnch]:el.value});App.renderView();}));
    document.querySelectorAll('#view [data-rech], #reasoningWorkspaceSidebar [data-rech]').forEach(el=>el.addEventListener('change',()=>{Reasoning.updateEdge(el.dataset.id,{[el.dataset.rech]:el.value});App.renderView();}));
  },
  createDialog(){
    UI.open('<h3>Новая задача</h3><label class="fld"><span>Название</span><input class="inp" id="rTitle" autofocus placeholder="Например: Как организовать мастерскую?"></label><label class="fld"><span>Исходный вопрос</span><textarea class="inp" id="rQuestion" rows="3" placeholder="Что предстоит понять или решить?"></textarea></label><label class="fld"><span>Режим</span><select class="inp" id="rMode"><option value="goal">Целевое</option><option value="research">Исследовательское</option></select></label><div class="actions"><button class="btn" data-close>Отмена</button><button class="btn primary" id="rCreate">Создать</button></div>');
    document.getElementById('rCreate').onclick=()=>{const title=document.getElementById('rTitle').value.trim();if(!title)return document.getElementById('rTitle').focus();Reasoning.create({title,question:document.getElementById('rQuestion').value,mode:document.getElementById('rMode').value});UI.close();App.renderView();};
  },
  addSemanticCandidate(type) {
    if (!['alternative','hypothesis'].includes(type)) return;
    const label=type==='alternative'?'вариант':'гипотезу';
    UI.open('<h3>Добавить '+label+'</h3><label class="fld"><span>Название</span>'+
      '<input class="inp" id="reasoningCandidateTitle" placeholder="Кратко назовите '+label+'"></label>'+
      '<label class="fld"><span>Описание и основания</span>'+
      '<textarea class="inp" id="reasoningCandidateBody" rows="4" '+
      'placeholder="Что именно предлагается и что ещё требуется проверить?"></textarea></label>'+
      '<div class="actions"><button class="btn" data-close>Отмена</button>'+
      '<button class="btn primary" id="reasoningCandidateSave">Добавить в карту</button></div>');
    document.getElementById('reasoningCandidateSave').onclick=()=>{
      const title=document.getElementById('reasoningCandidateTitle').value.trim();
      const body=document.getElementById('reasoningCandidateBody').value.trim();
      if (!title) return toast('Укажите название.', 'bad');
      const n=Reasoning.addNode(type,title,body);
      if (!n) return toast('Не удалось создать карточку.', 'bad');
      UI.close();App.renderView();
    };
  },
  addEdgeDialog(sourceId, targetId){
    const r=Reasoning.current();if(!r||r.nodes.length<2)return toast('Добавьте минимум две карточки','bad');
    const opts=r.nodes.map(n=>'<option value="'+Reasoning.esc(n.id)+'">'+Reasoning.esc(n.title)+'</option>').join('');
    UI.open('<h3>Новая связь</h3><label class="fld"><span>От карточки</span><select class="inp" id="reSource">'+opts+'</select></label><label class="fld"><span>К карточке</span><select class="inp" id="reTarget">'+opts+'</select></label><label class="fld"><span>Тип связи</span><select class="inp" id="reType">'+Object.entries(Reasoning.EDGE_TYPES).map(x=>'<option value="'+x[0]+'">'+x[1]+'</option>').join('')+'</select></label><label class="fld"><span>Контекст / пояснение</span><textarea class="inp" id="reContext" rows="2"></textarea></label><div class="actions"><button class="btn" data-close>Отмена</button><button class="btn primary" id="reCreate">Создать связь</button></div>');
    if(sourceId && targetId){
      document.getElementById('reSource').value=sourceId;
      document.getElementById('reTarget').value=targetId;
    }
    document.getElementById('reCreate').onclick=()=>{const ok=Reasoning.addEdge(document.getElementById('reSource').value,document.getElementById('reTarget').value,document.getElementById('reType').value,document.getElementById('reContext').value);if(!ok)return toast('Нельзя создать такую связь: проверьте направление и карточки','bad');UI.close();App.renderView();};
  },
  inspectionHtml(r, s, key) {
    const info=s.inspections?.[key];
    if (!info) return '';
    if (info.pending) return '<p class="small muted">Проверяются выдержки источников…</p>';
    if (info.error) return '<p class="small" role="alert">'+Reasoning.esc(info.error)+'</p>';
    const d=info.data;
    if (!d) return '';
    const names={supports:'Предположительно поддерживает',contradicts:'Предположительно противоречит',
      irrelevant:'Не относится',unclear:'Недостаточно оснований'};
    return '<div class="reasoning-claim-inspection" style="border-top:1px solid var(--border);margin-top:8px;padding-top:8px">'+
      '<b class="small">Проверка фрагментов источников</b>'+
      d.assessments.map(a=>'<div class="small" style="margin:8px 0">'+
        '<b>'+Reasoning.esc(a.sourceTitle)+'</b>: '+Reasoning.esc(names[a.relation])+
        (a.quote ? '<p class="small">«'+Reasoning.esc(a.quote)+'»</p>' : '')+
        '<p class="small">'+Reasoning.esc(a.explanation)+'</p>'+
        '<p class="small muted">'+Reasoning.esc(a.auditNote)+'</p>'+
        (a.quoteFound && ['supports','contradicts'].includes(a.relation) &&
          a.sourceType!=='Ответ пользователя' ?
          '<button class="btn sm" data-act="reasoningRecordClaimLink" data-key="'+Reasoning.esc(key)+
          '" data-source="'+Reasoning.esc(a.sourceId)+'">'+
          'Записать как рабочую связь</button>' : '')+
        '</div>').join('')+
      '<p class="small muted">'+Reasoning.esc(d.warning)+'</p></div>';
  },
  async inspectClaim(kind, criterionId, optionId='') {
    const r=Reasoning.current(),s=this.comparison.get(r?.id);
    if(!r||!s?.data||s.snapshot!==this.analysisSnapshot(r)) return;
    const criterion=s.data.criteria.find(x=>x.id===criterionId);
    if(!criterion)return;
    let claim,refs;
    let key='criterion:'+criterionId;
    if(kind==='criterion'){
      claim='Критерий: '+criterion.name+'. Обоснование: '+criterion.reason;
      refs=criterion.sourceIds;
    }else if(kind==='cell'){
      const row=s.data.rows.find(x=>x.optionId===optionId);
      const cell=row?.assessments.find(x=>x.criterionId===criterionId);
      const option=s.data.options.find(x=>x.id===optionId);
      if(!cell||!option)return;
      claim='Вариант: '+option.title+'. Критерий: '+criterion.name+
        '. Предварительная оценка: '+cell.modelStatus+'. Основание: '+cell.basis;
      refs=cell.sourceIds;
      key='cell:'+optionId+':'+criterionId;
    }else return;
    if(!refs?.length)return toast('У оценки нет ссылок на источники. Проверять нечего.','bad');
    s.inspections=s.inspections||{};
    if(s.inspections[key]?.pending)return;
    s.inspections[key]={pending:true,claim};
    const refresh=()=>{
      const panel=document.getElementById('reasoningComparisonPanel');
      if(panel && Reasoning.current()?.id===r.id) panel.innerHTML=this.comparisonPanel(r);
    };
    refresh();
    try {
      const response=await fetch('api/ai/reasoning/inspect-claim',{
        method:'POST',headers:{'Content-Type':'application/json'},
        body:JSON.stringify({claim,sourceIds:refs,
          ...JSON.parse(s.snapshot),dialogue:r.dialogue||[]})
      });
      const data=await response.json();
      if(!response.ok)throw new Error(data.error||'Не удалось проверить источники.');
      if(!data||!Array.isArray(data.assessments)||data.verified!==false)
        throw new Error('Некорректный результат проверки источников.');
      s.inspections[key]={claim,data};
    }catch(e){s.inspections[key]={claim,error:e.message||'Ошибка проверки.'};}
    refresh();
  },
  recordClaimLink(key, sourceRef) {
    const r=Reasoning.current(),s=this.comparison.get(r?.id);
    if(!r||!s||s.snapshot!==this.analysisSnapshot(r))return toast('Матрица устарела. Повторите сравнение.','bad');
    const inspection=s.inspections?.[key],entry=inspection?.data?.assessments?.find(x=>x.sourceId===sourceRef);
    if(!entry||!entry.quoteFound||!['supports','contradicts'].includes(entry.relation)||
       entry.sourceType==='Ответ пользователя')
      return toast('Нельзя записать неподтверждённую цитатой связь.','bad');
    const refs=JSON.parse(s.snapshot).nodes;
    const index=refs.findIndex(n=>n.id===sourceRef);
    const source=r.nodes[index];
    if(!source||source.id!==r.nodes[index]?.id)return toast('Исходная карточка не найдена.','bad');
    const title='Утверждение для проверки: '+inspection.claim.slice(0,80);
    const body='Утверждение: '+inspection.claim+'\n\n'+
      'Статус: рабочая связь, смысловая достоверность не подтверждена.\n'+
      'Источник: '+entry.sourceTitle+'\nЦитата: '+entry.quote+'\n'+
      'Объяснение ИИ: '+entry.explanation;
    const node=Reasoning.addNode('argument',title,body);
    if(!node)return toast('Не удалось создать карточку утверждения.','bad');
    const relation=entry.relation==='supports'?'supports':'contradicts';
    Reasoning.addEdge(source.id,node.id,relation,
      'Предложенная ИИ связь, принята пользователем как рабочая; не доказана.');
    App.renderView();
    toast('Рабочее утверждение и связь добавлены. Достоверность не подтверждена.');
  },
  formalizations: new Map(),
  formalizationPanel(r) {
    const s=this.formalizations.get(r.id);
    if(!s)return '';
    if(s.snapshot!==this.analysisSnapshot(r))
      return '<p class="small muted">Карта изменилась. Запросите новый черновик.</p>';
    if(s.pending)return '<p class="small muted">ИИ составляет черновик по источникам…</p>';
    if(s.error)return '<p class="small" role="alert">'+Reasoning.esc(s.error)+'</p>';
    const d=s.data;if(!d)return '';
    const roles={reported:'Сообщённое сведение',task_rule:'Правило условной модели',
      inference:'Предполагаемый вывод',assumption:'Допущение'};
    const scopes={actual:'Реальная ситуация',task_model:'Условная модель',
      unknown:'Не установлена'};
    const constraintKinds={
      claimed_requirement:'Предполагаемое обязательное требование',
      process_dependency:'Зависимость проектных действий',
      preference:'Критерий предпочтения',
      reported_parameter:'Сообщённый параметр',
      unclear:'Назначение не определено',
      not_constraint:'Описание варианта — не требование'
    };
    const workKinds={
      input_needed:'Недостающие исходные сведения',
      verification_needed:'Что необходимо проверить',
      design_variable:'Что предстоит определить при проектировании',
      analysis_needed:'Что необходимо рассчитать или оценить',
      unclear:'Не классифицировано'
    };
    const cite=ids=>ids.map(id=>Reasoning.esc(d.sources?.[id]?.title||id)).join('; ')||'Нет ссылки';
    const items=(heading,entries)=>'<h5 style="margin:10px 0 6px">'+heading+' ('+entries.length+')</h5>'+
      (entries.length?entries.map(x=>'<div class="small" style="margin:8px 0;border-left:2px solid var(--border);padding-left:8px">'+
        '<b>'+Reasoning.esc(x.text)+'</b>'+
        '<div class="muted">'+Reasoning.esc(roles[x.role]||x.role)+
        ', область: '+Reasoning.esc(scopes[x.scope]||x.scope)+'</div>'+
        (x.kind?'<div class="muted">Назначение: '+
          Reasoning.esc(constraintKinds[x.kind]||x.kind)+
          ' (предположение ИИ)</div>':'')+
        '<div>Источник: '+cite(x.sourceIds)+'</div>'+
        (x.quoteSourceIds?.length?'<div class="muted">Цитата найдена в: '+
          cite(x.quoteSourceIds)+'</div>':'')+
        (x.quote?'<div>Цитата: «'+Reasoning.esc(x.quote)+'»</div>':'')+
        '<div class="muted">'+Reasoning.esc(x.reviewNote)+'</div></div>').join(''):
        '<p class="small muted">Предложений нет.</p>');
    return '<section class="card" style="margin-top:10px;padding:10px">'+
      '<h4>Черновик модели задачи</h4><p class="small">'+Reasoning.esc(d.summary)+'</p>'+
      '<p class="small"><b>Предложенный метод:</b> '+
      Reasoning.esc(Reasoning.TASK_KINDS[d.method]||(d.method==='undetermined'?'Не определён':d.method))+'</p>'+
      '<div class="small muted"><b>Исходная цель:</b> '+
      Reasoning.esc(r.question)+'</div>'+
      (d.taskPrompts?.length?'<p class="small muted">'+d.taskPrompts.length+
        ' повторных формулировок вопроса исключено из утверждений.</p>':'')+
      items('Утверждения',d.claims)+items('Ограничения и правила',d.constraints)+
      (d.candidateNotes?.length?
        items('Описания вариантов (не требования)',d.candidateNotes):'')+
      (d.auditWarnings?.length?'<h5>Замечания проверки структуры</h5><ul class="small">'+
        d.auditWarnings.map(x=>'<li>'+Reasoning.esc(x)+'</li>').join('')+'</ul>':'')+
      '<h5>Неопределённости и дальнейшая работа</h5>'+
      ((d.workItems?.length||0)?
        Object.entries(workKinds).map(([kind,label])=>{
          const group=d.workItems.filter(x=>x.kind===kind);
          return group.length?'<div class="small" style="margin-top:10px"><b>'+
            Reasoning.esc(label)+'</b><ul>'+
            group.map(x=>'<li>'+Reasoning.esc(x.text)+
              (x.modelKind?'<div class="muted">Предложенный ИИ тип: '+
                Reasoning.esc(workKinds[x.modelKind]||x.modelKind)+'</div>':'')+
              (x.status==='user_classified'?'<div class="muted">Категория выбрана пользователем</div>':'')+
              (x.reviewNote?'<div class="muted">'+Reasoning.esc(x.reviewNote)+
                '</div>':'')+
              '<button class="btn sm" data-act="reasoningClassifyWork" data-index="'+
                d.workItems.indexOf(x)+'">Изменить категорию</button></li>').join('')+
            '</ul></div>':'';
        }).join(''):
        (d.missing.length?
          '<div class="small muted">Тип дальнейшей работы не определён; '+
          'проверьте, какие пункты являются проектными переменными.</div>'+
          '<ul class="small">'+d.missing.map(x=>'<li>'+Reasoning.esc(x)+'</li>').join('')+'</ul>':
          '<p class="small muted">Не указаны. Это не гарантирует полноту условий.</p>'))+
      (d.repeatedMissing?.length?'<details class="small"><summary>Повторы и сомнительные пробелы ('+
        d.repeatedMissing.length+')</summary>'+
        d.repeatedMissing.map(x=>'<p><b>'+Reasoning.esc(x.text)+'</b>'+
          '<span class="muted"> — похоже на: '+Reasoning.esc(x.similarTo)+
          '. '+Reasoning.esc(x.note)+'</span></p>').join('')+'</details>':'')+
      (d.method==='planning'?'<p class="small"><b>Модель действий:</b> '+
        (d.formalPlanValid?'Формат поддерживается, но содержание не проверено':
          d.formalPlanError||'Полная модель пока не сформирована')+'</p>'+
        (d.formalPlanValid&&r.taskKind==='planning'?
          '<button class="btn sm primary" data-act="reasoningReviewDraftPlan">Проверить и принять правила</button>':
          (d.formalPlanValid?'<p class="small muted">Выберите метод «Планирование» и сформируйте черновик заново.</p>':'')):'')+
      '<p class="small muted">Пункты без найденной цитаты: '+d.untracedCount+
      '. '+Reasoning.esc(d.warning)+'</p></section>';
  },
  async proposeFormalization() {
    const r=Reasoning.current();if(!r||this.formalizations.get(r.id)?.pending)return;
    const snapshot=this.analysisSnapshot(r),s={snapshot,pending:true};
    this.formalizations.set(r.id,s);
    const refresh=()=>{
      const panel=document.getElementById('reasoningFormalizationReport');
      if(panel&&Reasoning.current()?.id===r.id)panel.innerHTML=this.formalizationPanel(r);
    };
    refresh();
    try {
      const response=await fetch('api/ai/reasoning/formalize',{
        method:'POST',headers:{'Content-Type':'application/json'},body:snapshot});
      const data=await response.json();
      if(!response.ok)throw new Error(data.error||'Не удалось получить черновик.');
      if(!data||!Array.isArray(data.claims)||!Array.isArray(data.constraints)||
         !Array.isArray(data.missing)||data.verified!==false||
         (!Reasoning.TASK_KINDS[data.method]&&data.method!=='undetermined'))
        throw new Error('Неверный формат черновика.');
      s.data=data;
    }catch(e){s.error=e.message||'Ошибка формализации.';}
    finally{s.pending=false;refresh();}
  },
  classifyWorkItem(index) {
    const r=Reasoning.current(),s=this.formalizations.get(r?.id);
    if(!r||!s?.data||s.snapshot!==this.analysisSnapshot(r))return toast(
      'Черновик устарел. Сформируйте модель заново.','bad');
    const idx=Number(index),items=s.data.workItems||[];
    if(!Number.isInteger(idx)||idx<0||idx>=items.length)return;
    const item=items[idx],kinds={
      input_needed:'Недостающие исходные сведения',
      verification_needed:'Что необходимо проверить',
      design_variable:'Что предстоит определить при проектировании',
      analysis_needed:'Что необходимо рассчитать или оценить',
      unclear:'Не классифицировано'
    };
    const opts=Object.entries(kinds).map(([value,label])=>
      '<option value="'+value+'"'+(value===item.kind?' selected':'')+'>'+
        Reasoning.esc(label)+'</option>').join('');
    const snapshot=s.snapshot;
    UI.open('<h3>Уточнить назначение пункта</h3>'+
      '<p>'+Reasoning.esc(item.text)+'</p>'+
      '<p class="small muted">Исправляется только тип следующего действия, '+
      'не его истинность и не безопасность решения.</p>'+
      '<select class="inp" id="reasoningWorkKind">'+opts+'</select>'+
      '<div class="actions"><button class="btn" data-close>Отмена</button>'+
      '<button class="btn primary" id="reasoningConfirmWorkKind">Сохранить категорию</button></div>');
    document.getElementById('reasoningConfirmWorkKind').onclick=()=>{
      if(Reasoning.current()?.id!==r.id||this.analysisSnapshot(r)!==snapshot)
        return toast('Карта изменилась; проверьте черновик заново.','bad');
      const kind=document.getElementById('reasoningWorkKind').value;
      if(!Object.hasOwn(kinds,kind))return toast('Неизвестная категория.','bad');
      const updated=Object.fromEntries([
        ...Object.entries(r.formalizationReviews||{}).filter(([text])=>text!==item.text),
        [item.text,kind]
      ].slice(-100));
      Reasoning.update({formalizationReviews:updated});
      for(const entry of items)if(entry.text===item.text){
        entry.modelKind=entry.modelKind||entry.kind;
        entry.kind=kind;entry.status='user_classified';
        entry.reviewNote='Категория выбрана пользователем. Содержание не подтверждено.';
      }
      s.snapshot=this.analysisSnapshot(Reasoning.current());
      UI.close();App.renderView();
      toast('Классификация сохранена в карте как пользовательская поправка.');
    };
  },
  reviewDraftPlan() {
    const r=Reasoning.current(),s=this.formalizations.get(r?.id);
    if(!r||!s?.data||s.snapshot!==this.analysisSnapshot(r)||
       r.taskKind!=='planning'||!s.data.formalPlanValid)
      return toast('Модель устарела или не прошла проверку формата.','bad');
    this.editPlan(s.data.formalPlanJson,true);
  },
  decisionReports: new Map(),
  decisionChainPanel(r) {
    const s=this.decisionReports.get(r.id);
    if(!s)return '';
    if(s.snapshot!==this.analysisSnapshot(r))
      return '<p class="small muted">Карта изменилась. Постройте цепочку заново.</p>';
    if(s.pending)return '<p class="small muted">Проверяется последовательность принятия решения…</p>';
    if(s.error)return '<p class="small" role="alert">'+Reasoning.esc(s.error)+'</p>';
    const d=s.data;if(!d)return '';
    const esc=Reasoning.esc;
    const statusLabels={
      reported:'Цель задана',proposed:'Предложено',missing:'Не определено',
      unverified:'Не подтверждено',not_started:'Не проверено',
      partly_reviewed:'Есть пользовательские оценки',blocked:'Заблокировано'
    };
    const workLabels={
      input_needed:'Получить исходные сведения',verification_needed:'Проверить',
      design_variable:'Определить в проекте',analysis_needed:'Рассчитать / оценить',
      unclear:'Уточнить вид работы'
    };
    const stages='<ol class="small">'+d.stages.map(stage=>'<li><b>'+
      esc(stage.title)+'</b> — '+esc(statusLabels[stage.status]||stage.status)+
      '<div class="muted">'+esc(stage.note)+'</div></li>').join('')+'</ol>';
    const options=d.options.length?'<ol class="small">'+d.options.map(x=>
      '<li>'+esc(x.title)+'</li>').join('')+'</ol>':
      '<p class="small muted">Варианты отсутствуют.</p>';
    const requirementFindings={
      needs_evidence:'Требуются основания',
      user_considers_applicable:'Пользователь считает применимым',
      user_considers_not_applicable:'Пользователь считает неприменимым',
      contested:'Имеются сомнения или противоречия'
    };
    const conditions=d.conditions.length?'<ol class="small">'+d.conditions.map(x=>{
      const cr=x.criterionReview;
      return '<li><b>'+esc(x.text)+'</b> — '+
        (cr?'есть пользовательская проверка источника':'источник требования не проверен')+
        '<div class="muted">Происхождение: '+esc(x.origin==='criterion_card'?
          'карточка «Критерий»':'черновик ИИ')+
        '. Нормативная обязательность и независимое подтверждение: не установлены.</div>'+
        (cr?'<div class="small">Применимость: '+
          esc(requirementFindings[cr.finding]||cr.finding)+
          '. Обоснование: '+esc(cr.applicabilityReason)+
          (cr.reference?'<div class="muted">Ссылка на источник: '+
            esc(cr.reference)+'</div>':'')+
          (cr.sourceId?'<div class="muted">Источник-карточка: '+
            esc(cr.sourceTitle)+
            '; цитата '+(cr.sourceQuoted?'найдена':'не найдена')+
            ' (совпадение текста не доказывает применимость)</div>':'')+
          '</div>':'')+
        (x.origin==='criterion_card'?
          '<button class="btn sm" data-act="reasoningReviewCriterion" '+
            'data-check="'+esc(x.id)+'">'+
            (cr?'Изменить проверку требования':'Проверить источник требования')+
          '</button>':
          '<div class="muted">Для записи проверки создайте отдельную '+
            'карточку «Критерий».</div>')+
        '</li>';
    }).join('')+'</ol>':
      '<p class="small muted">Применимые условия пока не выделены.</p>';
    const findings={
      undetermined:'Не определено',appears_met:'По сообщению: вероятно соблюдается',
      appears_unmet:'По сообщению: вероятно не соблюдается',
      not_applicable:'По сообщению: не применимо'
    };
    const evaluations=d.options.map(option=>{
      const rows=d.evaluations.filter(row=>row.optionId===option.id);
      const reviewed=rows.filter(row=>row.review).length;
      return '<div class="small" style="margin-top:8px"><b>'+esc(option.title)+
        '</b><div class="muted">'+reviewed+' пользовательских оценок из '+
        rows.length+' условий; независимых подтверждений нет</div>'+
        (rows.length?'<ul>'+rows.map(row=>{
          const criterion=d.conditions.find(x=>x.id===row.checkId);
          const review=row.review;
          const label=review?
            (findings[review.finding]||review.finding):'Не оценено';
          return '<li>'+esc(criterion?.text||row.checkId)+
            ': '+esc(label)+
            (row.linkedInMap?' (есть связь в карте, это не доказательство)':'')+
            (review?'<div class="muted">Основание, сообщённое пользователем: '+
              esc(review.basis)+
              (review.sourceId?'; ссылка: '+esc(review.sourceTitle||review.sourceId):'')+
              (review.sourceReliability==='candidate_not_independent'?
                ' (описание альтернативы не является независимым основанием)':'')+
              '. Не подтверждено независимо.</div>':'')+
            (criterion?.origin==='criterion_card'?
              '<button class="btn sm" data-act="reasoningRecordDecisionAssessment" '+
              'data-option="'+esc(option.id)+'" data-condition="'+esc(row.checkId)+'">'+
              (review?'Изменить оценку':'Записать оценку')+'</button>':
              '<div class="muted">Для сохранения оценки сначала закрепите '+
              'условие отдельной карточкой «Критерий».</div>')+'</li>';
        }).join('')+'</ul>':'')+'</div>';
    }).join('');
    const work=d.workItems.length?'<ul class="small">'+d.workItems.map(x=>
      '<li><b>'+esc(workLabels[x.kind]||x.kind)+'</b>: '+esc(x.text)+
      '<span class="muted"> ('+(x.classification==='user_classified'?
        'категория выбрана пользователем':'классификация предложена ИИ')+
      ')</span></li>').join('')+'</ul>':
      '<p class="small muted">Дополнительные действия ещё не выделены. '+
      'Для них можно сначала сформировать ИИ-черновик.</p>';
    const proposals=d.proposedConditions||[];
    const proposedBlock=proposals.length?
      '<details class="small"><summary>Предложения ИИ, требующие уточнения смысла ('+
      proposals.length+')</summary>'+
      '<p class="small muted">Это ещё не условия выбора. Здесь могут '+
      'находиться сообщения о фактах, параметры, зависимости и '+
      'действительные требования-кандидаты. Нужна проверка назначения '+
      'и источника каждого пункта.</p><ul>'+
      proposals.map(x=>'<li>'+esc(x.text)+
        '<div class="muted">'+esc(x.reason||'Классификация не проверена.')+
        '</div></li>').join('')+'</ul></details>':'';
    const extra=(d.otherConsiderations.process_dependency.length+
      d.otherConsiderations.preference.length+
      d.otherConsiderations.reported_parameter.length);
    return '<section class="card" style="margin-top:10px;padding:10px">'+
      '<h4>Предварительная цепочка решения</h4>'+
      '<p class="small"><b>Цель:</b> '+esc(d.task.goal)+'</p>'+
      '<h5>Этапы</h5>'+stages+
      '<h5>Альтернативы ('+d.options.length+')</h5>'+options+
      '<h5>Условия-кандидаты ('+d.conditions.length+')</h5>'+conditions+
      proposedBlock+
      '<button class="btn sm" data-act="reasoningAddCandidateCondition">'+
      'Добавить условие-кандидат</button>'+
      '<h5>Проверки вариантов</h5>'+evaluations+
      '<h5>Дальнейшая работа</h5>'+work+
      (extra?'<p class="small muted">Отдельно от жёстких требований: '+
        d.otherConsiderations.process_dependency.length+' зависимостей действий, '+
        d.otherConsiderations.preference.length+' предпочтений, '+
        d.otherConsiderations.reported_parameter.length+' сообщённых параметров.</p>':'')+
      (d.suppressedCandidateRequirements?'<p class="small muted">Исключено '+
        d.suppressedCandidateRequirements+
        ' попыток использовать описание варианта как требование.</p>':'')+

      (d.reviewSummary?.stale?'<p class="small muted">'+d.reviewSummary.stale+
        ' оценок устарели после изменений карточек и не использованы.</p>':'')+
      (d.reviewSummary?.criteriaStale?'<p class="small muted">'+
        d.reviewSummary.criteriaStale+
        ' протоколов проверки критериев устарели после правки источников '+
        'или текста условия.</p>':'')+
      (d.unresolvedChecks?.length?'<h5>Что мешает подтвердить решение</h5>'+
        '<ul class="small">'+d.unresolvedChecks.map(item=>
          '<li><b>'+esc(item.text)+'</b>: '+esc(item.action)+'</li>').join('')+
        '</ul>':'')+
      '<p class="small muted">Проверок соответствия без независимого '+
        'подтверждения: '+(d.unresolvedEvaluationCount||0)+'</p>'+
      '<p class="small"><b>Итог:</b> '+esc(d.resolution.reason)+'</p>'+
      '<p class="small muted">Это план проверок, а не выбор места или подтверждение безопасности. '+
      'Пользовательские записи не равны независимой проверке требований.</p></section>';
  },
  async decisionChain() {
    const r=Reasoning.current();if(!r||this.decisionReports.get(r.id)?.pending)return;
    const snapshot=this.analysisSnapshot(r);
    const payload=JSON.parse(snapshot);
    const ids=new Map(r.nodes.map((node,i)=>[node.id,'n'+(i+1)]));
    payload.decisionAssessments=(r.decisionAssessments||[]).map(x=>({
      ...x,optionId:ids.get(x.optionId)||x.optionId,
      checkId:ids.get(x.checkId)||x.checkId,
      sourceId:ids.get(x.sourceId)||x.sourceId
    }));
    payload.criterionReviews=(r.criterionReviews||[]).map(x=>({
      ...x,checkId:ids.get(x.checkId)||x.checkId,
      sourceId:ids.get(x.sourceId)||x.sourceId
    }));
    const draft=this.formalizations.get(r.id);
    if(draft?.snapshot===snapshot && draft.data?.method==='decision')
      payload.draft=draft.data;
    const s={snapshot,pending:true};
    this.decisionReports.set(r.id,s);
    const refresh=()=>{
      const panel=document.getElementById('reasoningDecisionChainReport');
      if(panel&&Reasoning.current()?.id===r.id)
        panel.innerHTML=this.decisionChainPanel(r);
    };
    refresh();
    try{
      const response=await fetch('api/reasoning/decision-chain',{
        method:'POST',headers:{'Content-Type':'application/json'},
        body:JSON.stringify(payload)});
      const data=await response.json();
      if(!response.ok)throw new Error(data.error||'Не удалось построить цепочку решения.');
      if(!data||!Array.isArray(data.stages)||!Array.isArray(data.evaluations)||
         !Array.isArray(data.options)||data.resolution?.canConclude!==false||
         data.verified!==false)
        throw new Error('Неверный формат цепочки решения.');
      s.data=data;
    }catch(e){s.error=e.message||'Ошибка проверки цепочки решения.';}
    finally{s.pending=false;refresh();}
  },
  reviewCriterion(checkCanonical) {
    const r=Reasoning.current(),s=this.decisionReports.get(r?.id);
    if(!r||!s?.data||s.snapshot!==this.analysisSnapshot(r))
      return toast('Цепочка устарела. Постройте её заново.','bad');
    const check=s.data.conditions.find(x=>x.id===checkCanonical);
    if(!check||check.origin!=='criterion_card')
      return toast('Сохранение возможно только для карточки-критерия.','bad');
    const canonicalToRaw=new Map(r.nodes.map((node,i)=>['n'+(i+1),node]));
    const node=canonicalToRaw.get(check.id);
    if(!node)return toast('Карточка критерия недоступна.','bad');
    const previous=(r.criterionReviews||[]).find(x=>x.checkId===node.id);
    const modelKinds={
      unclear:'Пока неизвестно',
      claimed_requirement:'Предполагаемое обязательное требование',
      preference:'Предпочтение',
      process_dependency:'Зависимость действий',
      reported_parameter:'Сообщённый параметр'
    };
    const reviewFindings={
      needs_evidence:'Не хватает подтверждающего источника',
      user_considers_applicable:'По мнению пользователя, применимо',
      user_considers_not_applicable:'По мнению пользователя, не применимо',
      contested:'Есть сомнения или противоречия'
    };
    const sourceOptions=[{id:'',label:'Без карточки — указать документ текстом'}];
    for(const n of r.nodes){
      if(['evidence','fact','observation'].includes(n.type))
        sourceOptions.push({id:n.id,label:'Карточка: '+n.title});
    }
    for(const d of r.dialogue||[])if(d.id&&d.answer)
      sourceOptions.push({id:d.id,label:'Ответ пользователя: '+d.question});
    const pick=(dict,chosen)=>Object.entries(dict).map(([value,title])=>
      '<option value="'+Reasoning.esc(value)+'"'+
      (value===chosen?' selected':'')+'>'+Reasoning.esc(title)+'</option>').join('');
    const sourceHtml=sourceOptions.map(x=>
      '<option value="'+Reasoning.esc(x.id)+'"'+
      (previous?.sourceId===x.id?' selected':'')+'>'+
        Reasoning.esc(x.label)+'</option>').join('');
    const snapshot=s.snapshot;
    UI.open('<h3>Протокол проверки критерия</h3>'+
      '<p class="small"><b>'+Reasoning.esc(node.title)+'</b></p>'+
      '<p class="small muted">Не подтверждает норматив автоматически. '+
      'Оцените назначение условия, источник и применимость, '+
      'не указывая произвольные нормы как установленные.</p>'+
      '<label class="fld">Тип условия<select id="reasoningCriterionKind" class="inp">'+
      pick(modelKinds,previous?.kind||'unclear')+'</select></label>'+
      '<label class="fld">Результат просмотра<select id="reasoningCriterionFinding" class="inp">'+
      pick(reviewFindings,previous?.finding||'needs_evidence')+'</select></label>'+
      '<label class="fld">Документ / раздел / идентификатор источника'+
      '<input class="inp" id="reasoningCriterionReference" maxlength="700" '+
      'placeholder="Название, версия, пункт, ссылка" value="'+
      Reasoning.esc(previous?.reference||'')+'"></label>'+
      '<label class="fld">Карточка или ответ, содержащие основание'+
      '<select class="inp" id="reasoningCriterionSource">'+sourceHtml+'</select></label>'+
      '<label class="fld">Цитата или выдержка (необязательно)'+
      '<textarea class="inp" id="reasoningCriterionExcerpt" maxlength="1500" rows="3">'+
      Reasoning.esc(previous?.excerpt||'')+'</textarea></label>'+
      '<label class="fld">Почему условие применимо или требует проверки?'+
      '<textarea class="inp" id="reasoningCriterionReason" maxlength="1600" rows="4">'+
      Reasoning.esc(previous?.applicabilityReason||'')+'</textarea></label>'+
      '<div class="actions"><button class="btn" data-close>Отмена</button>'+
      (previous?'<button class="btn" id="reasoningCriterionDelete">Удалить запись</button>':'')+
      '<button class="btn primary" id="reasoningCriterionSave">Сохранить протокол</button></div>');
    const save=(record)=>{
      if(Reasoning.current()?.id!==r.id||this.analysisSnapshot(r)!==snapshot)
        return toast('Карта изменилась; проверьте критерий заново.','bad');
      const next=(r.criterionReviews||[]).filter(x=>x.checkId!==node.id);
      if(record)next.push(record);
      if(next.length>100)return toast('Достигнут лимит протоколов.','bad');
      Reasoning.update({criterionReviews:next});
      UI.close();App.renderView();this.decisionChain();
    };
    document.getElementById('reasoningCriterionSave').onclick=()=>{
      const kind=document.getElementById('reasoningCriterionKind').value;
      const finding=document.getElementById('reasoningCriterionFinding').value;
      const reference=document.getElementById('reasoningCriterionReference').value.trim();
      const excerpt=document.getElementById('reasoningCriterionExcerpt').value.trim();
      const applicabilityReason=document.getElementById('reasoningCriterionReason').value.trim();
      const sourceId=document.getElementById('reasoningCriterionSource').value;
      if(!Object.hasOwn(modelKinds,kind)||!Object.hasOwn(reviewFindings,finding))
        return toast('Укажите допустимые категории.','bad');
      if(!applicabilityReason)return toast('Опишите, почему нужна эта проверка.','bad');
      if(finding==='user_considers_applicable'&&!reference&&!sourceId)
        return toast('Для заявления о применимости укажите источник.','bad');
      const sourceNode=r.nodes.find(n=>n.id===sourceId);
      const sourceDialogue=(r.dialogue||[]).find(d=>d.id===sourceId);
      if(sourceId&&!sourceNode&&!sourceDialogue)
        return toast('Связанный источник недоступен.','bad');
      save({
        checkId:node.id,conditionText:node.title,
        conditionDetail:node.body||'',kind,finding,reference,excerpt,
        applicabilityReason,sourceId,
        sourceTitle:sourceNode?.title||sourceDialogue?.question||'',
        sourceBody:sourceNode?.body||sourceDialogue?.answer||''
      });
    };
    if(previous)document.getElementById('reasoningCriterionDelete').onclick=()=>save(null);
  },
  addCandidateCondition() {
    const r=Reasoning.current();
    if(!r)return;
    const snapshot=this.analysisSnapshot(r);
    UI.open('<h3>Новое условие-кандидат</h3>'+
      '<p class="small muted">Это запись для последующей проверки, а не норма. '+
      'Не записывайте неподтверждённое требование как достоверный факт.</p>'+
      '<label class="fld">Название<input id="reasoningCandidateTitle" class="inp" '+
      'maxlength="250" placeholder="Что проверить перед выбором?"></label>'+
      '<label class="fld">Описание<textarea id="reasoningCandidateBody" '+
      'class="inp" maxlength="1500" rows="3" '+
      'placeholder="Предполагаемое условие и необходимые источники"></textarea></label>'+
      '<div class="actions"><button class="btn" data-close>Отмена</button>'+
      '<button class="btn primary" id="reasoningCandidateSave">Добавить в карту</button></div>');
    document.getElementById('reasoningCandidateSave').onclick=()=>{
      if(Reasoning.current()?.id!==r.id||this.analysisSnapshot(r)!==snapshot)
        return toast('Карта изменилась. Откройте форму заново.','bad');
      const title=document.getElementById('reasoningCandidateTitle').value.trim();
      const description=document.getElementById('reasoningCandidateBody').value.trim();
      if(!title)return toast('Укажите название условия.','bad');
      Reasoning.addNode('criterion',title,description);
      UI.close();App.renderView();
      toast('Создана карточка-кандидат. Её обязательность не подтверждена.');
    };
  },
  recordDecisionAssessment(optionCanonical,checkCanonical) {
    const r=Reasoning.current(),s=this.decisionReports.get(r?.id);
    if(!r||!s?.data||s.snapshot!==this.analysisSnapshot(r))
      return toast('Цепочка устарела. Постройте её заново.','bad');
    const opt=s.data.options.find(x=>x.id===optionCanonical);
    const cond=s.data.conditions.find(x=>x.id===checkCanonical);
    if(!opt||!cond||cond.origin!=='criterion_card')
      return toast('Сохранение возможно только для карточки-критерия.','bad');
    const canonicalToRaw=new Map(r.nodes.map((node,i)=>['n'+(i+1),node]));
    const optNode=canonicalToRaw.get(opt.id),checkNode=canonicalToRaw.get(cond.id);
    if(!optNode||!checkNode)return toast('Карточка не найдена.','bad');
    const previous=(r.decisionAssessments||[]).find(x=>
      x.optionId===optNode.id&&x.checkId===checkNode.id);
    const current=s.data.evaluations.find(x=>
      x.optionId===opt.id&&x.checkId===cond.id);
    const old=current?.review;
    const findings={
      undetermined:'Не определено',
      appears_met:'По имеющимся сведениям, возможно соблюдается',
      appears_unmet:'По имеющимся сведениям, возможно не соблюдается',
      not_applicable:'По мнению пользователя, не применимо'
    };
    const basisKinds={
      user_statement:'Сообщение пользователя',observation:'Наблюдение',
      document:'Документ',calculation:'Расчёт'
    };
    const sourceOptions=[{id:'',name:'Нет отдельного источника — только моя запись'}];
    for(const n of r.nodes){
      if(['fact','observation','evidence'].includes(n.type))
        sourceOptions.push({id:n.id,name:'Карточка: '+n.title});
    }
    for(const d of r.dialogue||[]){
      if(d.id&&d.answer)sourceOptions.push({
        id:d.id,name:'Ответ: '+d.question
      });
    }
    const buildOptions=(obj,selected)=>Object.entries(obj).map(([value,label])=>
      '<option value="'+Reasoning.esc(value)+'"'+
      (value===selected?' selected':'')+'>'+Reasoning.esc(label)+'</option>').join('');
    const chosenSource=(old?.sourceId&&canonicalToRaw.get(old.sourceId)?.id)||
      (previous?.sourceId||old?.sourceId||'');
    const sourceSelect=sourceOptions.map(x=>
      '<option value="'+Reasoning.esc(x.id)+'"'+
      (x.id===chosenSource?' selected':'')+'>'+
      Reasoning.esc(x.name)+'</option>').join('');
    const snapshot=s.snapshot;
    UI.open('<h3>Предварительная оценка варианта</h3>'+
      '<p class="small"><b>Вариант:</b> '+Reasoning.esc(opt.title)+
      '</p><p class="small"><b>Условие:</b> '+Reasoning.esc(cond.text)+'</p>'+
      '<p class="small muted">Вы фиксируете мнение и его основание, '+
      'не подтверждая нормативную силу условия и безопасность решения.</p>'+
      '<label class="fld">Вывод<select id="reasoningAssessFinding" class="inp">'+
      buildOptions(findings,old?.finding||previous?.finding||'undetermined')+
      '</select></label>'+
      '<label class="fld">Вид основания<select id="reasoningAssessBasisKind" class="inp">'+
      buildOptions(basisKinds,old?.basisKind||previous?.basisKind||'user_statement')+
      '</select></label>'+
      '<label class="fld">Связанный источник (необязательно)'+
      '<select id="reasoningAssessSource" class="inp">'+sourceSelect+
      '</select></label>'+
      '<label class="fld">Что именно известно и на каком основании?'+
      '<textarea id="reasoningAssessBasis" class="inp" rows="4" maxlength="1800">'+
      Reasoning.esc(old?.basis||previous?.basis||'')+'</textarea></label>'+
      '<div class="actions"><button class="btn" data-close>Отмена</button>'+
      (previous?'<button class="btn" id="reasoningAssessDelete">Удалить оценку</button>':'')+
      '<button class="btn primary" id="reasoningAssessSave">Сохранить запись</button></div>');
    const saveRecord=(next)=>{
      if(Reasoning.current()?.id!==r.id||this.analysisSnapshot(r)!==snapshot)
        return toast('Карточки изменились. Постройте цепочку заново.','bad');
      const rows=(r.decisionAssessments||[]).filter(x=>
        !(x.optionId===optNode.id&&x.checkId===checkNode.id));
      if(next)rows.push(next);
      if(rows.length>400)return toast('Достигнут лимит оценок.','bad');
      Reasoning.update({decisionAssessments:rows});
      UI.close();App.renderView();
      this.decisionChain();
    };
    document.getElementById('reasoningAssessSave').onclick=()=>{
      const finding=document.getElementById('reasoningAssessFinding').value;
      const basisKind=document.getElementById('reasoningAssessBasisKind').value;
      const sourceId=document.getElementById('reasoningAssessSource').value;
      const basis=document.getElementById('reasoningAssessBasis').value.trim();
      if(!Object.hasOwn(findings,finding)||!Object.hasOwn(basisKinds,basisKind))
        return toast('Выберите допустимую оценку и основание.','bad');
      if(!basis)return toast('Опишите конкретное основание оценки.','bad');
      const sourceNode=r.nodes.find(n=>n.id===sourceId);
      const sourceDialogue=(r.dialogue||[]).find(d=>d.id===sourceId);
      const sourceTitle=sourceNode?.title||sourceDialogue?.question||'';
      const sourceBody=sourceNode?.body||sourceDialogue?.answer||'';
      if(sourceId&&!sourceNode&&!sourceDialogue)
        return toast('Указанный источник уже недоступен.','bad');
      saveRecord({
        optionId:optNode.id,checkId:checkNode.id,
        optionTitle:optNode.title,optionDescription:optNode.body||'',
        conditionText:checkNode.title,conditionDetail:checkNode.body||'',
        finding,basis,basisKind,sourceId,sourceTitle,sourceBody
      });
    };
    if(previous)document.getElementById('reasoningAssessDelete').onclick=()=>saveRecord(null);
  },
  caseReports: new Map(),
  planReports: new Map(),
  orchestrationReports:new Map(),
  orchestrationPanel(r) {
    const s=this.orchestrationReports.get(r.id);
    if(!s)return '<p class="small muted">Нажмите кнопку, чтобы LGR самостоятельно '+
      'определил доступные этапы анализа.</p>';
    if(s.snapshot!==this.analysisSnapshot(r))
      return '<p class="small muted">Данные изменились. Запустите исследование заново.</p>';
    if(s.pending)return '<p class="small muted" role="status">'+
      'LGR проверяет структуру, формирует черновик (если доступна локальная модель) '+
      'и строит необходимые проверки…</p>';
    if(s.error)return '<p class="small" role="alert">'+Reasoning.esc(s.error)+'</p>';
    const d=s.data;if(!d)return '';
    const esc=Reasoning.esc;
    const methodLabels={decision:'Выбор решения',planning:'Планирование',
      investigation:'Исследование',diagnosis:'Диагностика',
      undetermined:'Не определён'};
    const stages=d.stages.map(x=>'<li><b>'+esc(x.name)+'</b> — '+
      esc(({done:'Готово',proposed:'Черновик',unavailable:'Недоступно',
        skipped:'Пропущено',organized:'Сгруппировано',
        pending_verification:'Нужны проверки',
        blocked:'Заблокировано',not_ready:'Нужны правила',
        awaiting_approval:'Нужно принять правила',not_verified:'Не подтверждено',
        needs_review:'Нужно уточнение',not_implemented:'Пока не реализовано'})[x.status]||
        x.status)+'</li>').join('');
    const chain=d.chain;
    const aiSummary=d.draft?.summary?
      '<p class="small">'+esc(d.draft.summary)+'</p>':'';
    const summary=chain?'<p class="small">Вариантов: <b>'+chain.options.length+
      '</b>; условий-кандидатов: <b>'+chain.conditions.length+
      '</b>; проверок соответствия без независимого подтверждения: <b>'+
      chain.unresolvedEvaluationCount+'</b>.</p>'+
      (chain.proposedConditions?.length?
        '<p class="small muted">Отдельно показаны предложения ИИ: '+
        chain.proposedConditions.length+
        '. Они пока не включены в матрицу проверок.</p>':'')+
      (chain.options.length?'<p class="small"><b>Рассматриваемые варианты:</b> '+
        chain.options.slice(0,5).map(x=>esc(x.title)).join('; ')+
        (chain.options.length>5?' и другие':'')+'</p>':'')+
      '<p class="small muted">Полнота условий выбора не подтверждена; '+
        'карточки-критерии пока не означают обязательных требований.</p>':'';
    const plan=d.plan?'<p class="small"><b>Результат внутри формальной модели:</b> '+
      (d.plan.solved?'найден план из '+d.plan.stepCount+' действий.':
        'допустимый план не найден.')+'</p>'+
      (d.plan.solved?'<ol class="small">'+d.plan.steps.map(x=>
        '<li>'+esc(x.action)+'</li>').join('')+'</ol>':''):'';
    const agenda=d.agenda;
    const workKinds={
      input_needed:'Получить сведения',
      verification_needed:'Проверить',
      design_variable:'Определить в проекте',
      analysis_needed:'Рассчитать или оценить',
      unclear:'Тип работы неизвестен'
    };
    const phaseHeadings={
      foundation:'1. Установить исходные предпосылки',
      designPhase:'2. Проработать варианты',
      evaluationPhase:'3. Оценить и сравнить варианты',
      undeterminedPhase:'Очередность ещё не установлена'
    };
    const hasPhases=agenda&&(
      agenda.foundation?.length||agenda.designPhase?.length||
      agenda.evaluationPhase?.length);
    const phaseOrder=agenda?Object.entries(phaseHeadings).map(([key,heading])=>{
      const group=agenda[key]||[];
      return group.length?'<div style="margin-top:8px"><b>'+esc(heading)+'</b><ul>'+
        group.map(x=>'<li>'+esc(x.text)+' '+
          '<span class="muted">('+esc(workKinds[x.kind]||x.kind)+
          (x.classification==='user_classified'?'; тип работы выбрал пользователь':'')+
          ')</span></li>').join('')+'</ul></div>':'';
    }).join(''):'';
    const oldGroups={
      external:'Нужны сведения и проверки источников',
      design:'Предстоит определить в проекте',
      analysis:'Нужно рассчитать или оценить',
      unclassified:'Назначение работы пока неизвестно'
    };
    const grouped=agenda?Object.entries(oldGroups).map(([type,title])=>{
      const group=agenda[type]||[];
      return group.length?'<div style="margin-top:7px"><b>'+esc(title)+'</b><ul>'+
        group.map(x=>'<li>'+esc(x.text)+'</li>').join('')+'</ul></div>':'';
    }).join(''):'';
    const additionalConditions=chain?.proposedConditions?.length?
      '<details class="small"><summary>Неоднозначные предложения ИИ ('+
        chain.proposedConditions.length+')</summary>'+
        '<p class="muted">Здесь не только возможные требования, но и '+
        'описания текущего состояния или последовательности действий. '+
        'Поэтому они не включены в число проверок вариантов.</p>'+
        chain.proposedConditions.map(x=>
          '<p class="small" style="margin:6px 0">'+esc(x.text)+'</p>').join('')+
      '</details>':'';
    const remainingCriteria=agenda?.criterionChecks?.length?
      '<details class="small"><summary>Непроверенные критерии-кандидаты ('+
      agenda.criterionChecks.length+')</summary><ul>'+
      agenda.criterionChecks.map(x=>'<li>'+esc(x.text)+
        ' — '+esc(x.action)+'</li>').join('')+'</ul></details>':'';
    const workSummary=agenda&&(grouped||remainingCriteria||additionalConditions)?
      '<details class="small"><summary>План дальнейшей работы</summary>'+
        (hasPhases?phaseOrder:
          '<p class="muted">ИИ не установила порядок зависимостей. '+
          'Ниже показаны только виды работ.</p>'+grouped)+
        (hasPhases?'<p class="muted">Очередность предложена ИИ; '+
          'истинность предпосылок и необходимость зависимостей не доказаны.</p>':'')+
        remainingCriteria+additionalConditions+
        '</details>':'';
    const phaseWarning=agenda?.phaseConflicts?.length?
      '<p class="small"><b>Спорная очередность ('+
        agenda.phaseConflicts.length+')</b>: модель отнесла некоторые '+
        'проектные решения или проверки к исходным предпосылкам. '+
        'Они не считаются обязательными входными данными.</p>'+
      '<details class="small"><summary>Почему очередность требует уточнения</summary>'+
        agenda.phaseConflicts.map((x,i)=>
          '<div class="small" style="margin:8px 0;padding-left:8px">'+
          '<b>'+esc(String(i+1))+'. '+esc(x.text||'Неизвестный пункт')+'</b>'+
          '<p class="muted" style="margin:4px 0">'+
            esc(x.reason||'Причина не указана моделью.')+'</p></div>').join('')+
      '</details>':'';
    const dependencyData=agenda?.dependencies;
    const dependencySummary=dependencyData?.edges?.length||dependencyData?.warnings?.length?
      '<details class="small"><summary>Предполагаемые зависимости работ ('+
        (dependencyData?.edges?.length||0)+')</summary>'+
        (dependencyData.edges||[]).map((edge,i)=>
          '<div class="small" style="margin:8px 0;padding-left:8px">'+
            '<b>'+esc(String(i+1))+'. '+esc(edge.before)+' → '+esc(edge.after)+'</b>'+
            '<p class="muted" style="margin:4px 0">'+
              esc(edge.reason)+'</p></div>').join('')+
        (dependencyData.cycle?
          '<p class="small">Найден цикл: предлагаемый порядок не используется.</p>':'')+
        (!dependencyData.cycle&&dependencyData.layers?.length?
          '<p class="small"><b>Предполагаемая последовательность по связям:</b></p>'+
          dependencyData.layers.map((layer,i)=>
            '<p class="small muted" style="margin:5px 0">'+
              esc(String(i+1))+'. '+layer.map(x=>esc(x)).join('; ')+
            '</p>').join(''):'')+
        (dependencyData.warnings||[]).map(w=>
          '<p class="small muted">'+esc(w)+'</p>').join('')+
        '<p class="small muted">Это гипотезы ИИ, а не проверенные зависимости. '+
          'На карту связи не добавлены.</p></details>':'';

    return '<div class="small" style="margin-top:10px">'+
      '<b>'+esc(d.headline)+'</b>'+
      '<p class="small muted">Метод: '+esc(methodLabels[d.task.method]||d.task.method)+
      ' ('+esc(d.task.methodStatus)+').</p>'+
      aiSummary+summary+plan+phaseWarning+
      '<p class="small"><b>Следующий шаг:</b> '+esc(d.nextAction)+'</p>'+
      (d.messages.length?'<div class="small muted">'+
        d.messages.map(x=>'<p>'+esc(x)+'</p>').join('')+'</div>':'')+
      workSummary+dependencySummary+
      (d.status==='needs_plan_approval'&&r.taskKind==='planning'?
        '<button class="btn sm" data-act="reasoningReviewDraftPlan">'+
        'Проверить предложенные правила</button>':'')+
      (d.status==='needs_method'?
        '<button class="btn sm" data-act="reasoningToggleExpert">'+
        'Выбрать метод задачи</button>':'')+
      '<details class="small"><summary>Как LGR выполнил анализ</summary>'+
        '<ol>'+stages+'</ol></details>'+
      '<p class="small muted">Это предварительный результат. '+
      'Проверка реального мира не завершена; карта не изменена.</p></div>';
  },
  async runOrchestrator() {
    const r=Reasoning.current();if(!r||this.orchestrationReports.get(r.id)?.pending)return;
    const snapshot=this.analysisSnapshot(r);
    const payload=JSON.parse(snapshot);
    const ids=new Map(r.nodes.map((node,i)=>[node.id,'n'+(i+1)]));
    payload.decisionAssessments=(r.decisionAssessments||[]).map(x=>({
      ...x,optionId:ids.get(x.optionId)||x.optionId,
      checkId:ids.get(x.checkId)||x.checkId,
      sourceId:ids.get(x.sourceId)||x.sourceId
    }));
    payload.criterionReviews=(r.criterionReviews||[]).map(x=>({
      ...x,checkId:ids.get(x.checkId)||x.checkId,
      sourceId:ids.get(x.sourceId)||x.sourceId
    }));
    const s={snapshot,pending:true};
    this.orchestrationReports.set(r.id,s);
    const refresh=()=>{
      if(Reasoning.current()?.id!==r.id)return;
      const panel=document.getElementById('reasoningOrchestrationReport');
      if(panel)panel.innerHTML=this.orchestrationPanel(r);
      const extra=[
        ['reasoningCaseReport',this.casePanel(r)],
        ['reasoningFormalizationReport',this.formalizationPanel(r)],
        ['reasoningDecisionChainReport',this.decisionChainPanel(r)],
        ['reasoningPlanReport',this.planPanel(r)]
      ];
      for(const [id,html] of extra){const el=document.getElementById(id);if(el)el.innerHTML=html;}
    };
    refresh();
    try{
      const response=await fetch('api/reasoning/orchestrate',{
        method:'POST',headers:{'Content-Type':'application/json'},
        body:JSON.stringify(payload)});
      const data=await response.json();
      if(!response.ok)throw new Error(data.error||'Не удалось исследовать задачу.');
      if(!data?.task||!Array.isArray(data.stages)||
         typeof data.nextAction!=='string'||
         data.mapChanged!==false||data.canConcludeInWorld!==false||
         data.worldVerified!==false)
        throw new Error('Некорректный результат оркестратора.');
      if(snapshot!==this.analysisSnapshot(r))
        throw new Error('Карта изменилась во время анализа. Повторите исследование.');
      s.data=data;
      this.caseReports.set(r.id,{snapshot,data:data.case});
      if(data.draft)this.formalizations.set(r.id,{snapshot,data:data.draft});
      if(data.chain)this.decisionReports.set(r.id,{snapshot,data:data.chain});
      if(data.plan)this.planReports.set(r.id,{snapshot,data:data.plan});
    }catch(e){s.error=e.message||'Ошибка автоматического анализа.';}
    finally{s.pending=false;refresh();}
  },
  methodPanel(r) {
    const selection=Reasoning.TASK_KINDS[r.taskKind]||'Автоматически';
    return '<div class="card" style="margin:10px 0;padding:10px">'+
      '<button class="btn primary reasoning-guidance-action" data-act="reasoningRunOrchestrator">'+
        'Исследовать и найти решение</button>'+
      '<p class="small muted">LGR последовательно выполнит доступные проверки. '+
        'Неподтверждённые сведения не станут доказательствами.</p>'+
      '<div id="reasoningOrchestrationReport" aria-live="polite">'+
        this.orchestrationPanel(r)+'</div>'+
      (this.expertMode?
        '<div style="margin-top:12px;border-top:1px solid var(--border);padding-top:10px">'+
        '<b>Экспертная диагностика</b>'+
        '<p class="small muted">Способ рассуждения: '+Reasoning.esc(selection)+'</p>'+
        '<div class="row wrap"><button class="btn sm" data-act="reasoningInspectCase">Проверить структуру</button>'+
        '<button class="btn sm" data-act="reasoningProposeFormalization">ИИ: предложить модель</button>'+
        (r.taskKind==='decision'||
          (r.taskKind==='auto'&&r.nodes.filter(n=>n.type==='alternative').length>=2)?
          '<button class="btn sm" data-act="reasoningDecisionChain">Цепочка решения</button>':'')+
        (r.taskKind==='planning'?
          '<button class="btn sm" data-act="reasoningEditPlan">Задать правила</button>'+
          (r.formalPlan?'<button class="btn sm" data-act="reasoningSolvePlan">Найти план</button>':''):'')+
        '</div><div id="reasoningCaseReport">'+this.casePanel(r)+'</div>'+
        '<div id="reasoningFormalizationReport">'+this.formalizationPanel(r)+'</div>'+
        '<div id="reasoningDecisionChainReport">'+this.decisionChainPanel(r)+'</div>'+
        '<div id="reasoningPlanReport">'+this.planPanel(r)+'</div></div>':'')+
      '</div>';
  },
  casePanel(r) {
    const s=this.caseReports.get(r.id);
    if(!s)return '';
    if(s.snapshot!==this.analysisSnapshot(r))return '<p class="small muted">Карта изменилась. Повторите проверку структуры.</p>';
    if(s.pending)return '<p class="small muted">Проверяется структура задачи…</p>';
    if(s.error)return '<p class="small" role="alert">'+Reasoning.esc(s.error)+'</p>';
    const d=s.data;
    if(!d)return '';
    const names={decision:'Выбор',planning:'Планирование',
      investigation:'Исследование',diagnosis:'Диагностика',undetermined:'Не определён'};
    return '<p class="small"><b>Способ:</b> '+Reasoning.esc(names[d.task.method]||d.task.method)+
      ' ('+Reasoning.esc(d.task.methodStatus)+')</p>'+
      '<p class="small">'+Reasoning.esc(d.task.methodReason)+'</p>'+
      '<p class="small muted">Область задачи: '+
      Reasoning.esc(Reasoning.TASK_SCOPES[d.task.scope]||'Не определена')+'</p>'+
      '<p class="small muted">Карточек: '+d.counts.cards+
      '; источников: '+d.sources.length+'; ограничений-кандидатов: '+d.counts.constraints+
      '; вариантов: '+d.counts.candidates+'.</p>'+
      '<p class="small muted">Связи и тексты — исходный материал, не проверенные факты.</p>';
  },
  async inspectCase() {
    const r=Reasoning.current();
    if(!r)return;
    const snapshot=this.analysisSnapshot(r),s={snapshot,pending:true};
    this.caseReports.set(r.id,s);
    const refresh=()=>{const panel=document.getElementById('reasoningCaseReport');
      if(panel && Reasoning.current()?.id===r.id)panel.innerHTML=this.casePanel(r);};
    refresh();
    try {
      const response=await fetch('api/reasoning/case',{method:'POST',
        headers:{'Content-Type':'application/json'},body:snapshot});
      const d=await response.json();
      if(!response.ok)throw new Error(d.error||'Не удалось проверить структуру.');
      if(!d?.task||!Array.isArray(d.claims)||!Array.isArray(d.sources))
        throw new Error('Неверный формат структуры задачи.');
      s.data=d;
    }catch(e){s.error=e.message||'Ошибка проверки структуры.';}
    finally{s.pending=false;refresh();}
  },
  exampleTransferSpec() {
    return {kind:'binary_transfer',
      participants:['Перевозчик','Волк','Коза','Капуста'],
      operator:'Перевозчик',capacity:1,
      unsafePairs:[['Волк','Коза'],['Коза','Капуста']]};
  },
  editPlan(proposedJson=null,fromAi=false) {
    const r=Reasoning.current();
    if(!r||r.taskKind!=='planning')return toast('Сначала выберите метод «Планирование».','bad');
    const snapshot=this.analysisSnapshot(r);
    const raw=typeof proposedJson==='string'?proposedJson:
      (r.formalPlan?JSON.stringify(r.formalPlan,null,2):'');
    UI.open('<h3>Формальные правила планирования</h3>'+
      '<p class="small muted">Правила не извлекаются автоматически из карточек. '+
      'Проверьте правила перед запуском. Для черновика ИИ обязательно проверьте каждое условие. '+
      'Поддерживаются binary_transfer (перевозки) '+
      'и binary_actions (состояния, действия, запреты).</p>'+
      '<textarea class="inp" id="reasoningFormalPlanJson" rows="15" '+
      'placeholder="Вставьте JSON формальной задачи">'+Reasoning.esc(raw)+'</textarea>'+
      '<div class="row wrap" style="margin:10px 0">'+
      '<button class="btn" id="reasoningExampleTransfer">Пример: волк, коза, капуста</button></div>'+
      (fromAi?'<label class="fld small"><input type="checkbox" id="reasoningConfirmPremises"> '+
        'Я проверил все исходные правила и принимаю их как условия именно этой задачи.</label>':'')+
      '<div class="actions"><button class="btn" data-close>Отмена</button>'+
      '<button class="btn primary" id="reasoningSavePlan">Сохранить правила</button></div>');
    document.getElementById('reasoningExampleTransfer').onclick=()=>{
      document.getElementById('reasoningFormalPlanJson').value=
        JSON.stringify(this.exampleTransferSpec(),null,2);
    };
    document.getElementById('reasoningSavePlan').onclick=()=>{
      if(Reasoning.current()?.id!==r.id||this.analysisSnapshot(r)!==snapshot)
        return toast('Карта изменилась. Закройте редактор и повторите проверку.','bad');
      if(fromAi&&!document.getElementById('reasoningConfirmPremises')?.checked)
        return toast('Подтвердите, что проверили и приняли предложенные правила.','bad');
      let parsed;
      try {parsed=JSON.parse(document.getElementById('reasoningFormalPlanJson').value);}
      catch(e){return toast('Исправьте формат JSON: '+e.message,'bad');}
      if(!parsed||typeof parsed!=='object'||Array.isArray(parsed))
        return toast('Правила должны быть объектом JSON.','bad');
      Reasoning.update({formalPlan:parsed});
      UI.close();App.renderView();
      toast('Правила сохранены как модель задачи. Реальные условия не проверены.');
    };
  },
  planPanel(r) {
    const s=this.planReports.get(r.id);
    if(!s)return '';
    if(s.snapshot!==this.analysisSnapshot(r))return '<p class="small muted">Правила или карта изменились. Найдите план заново.</p>';
    if(s.pending)return '<p class="small muted">Ищем кратчайший путь по заданным правилам…</p>';
    if(s.error)return '<p class="small" role="alert">'+Reasoning.esc(s.error)+'</p>';
    const d=s.data;
    if(!d)return '';
    return '<section style="margin-top:10px"><h4>Формальная проверка плана</h4>'+
      '<p class="small"><b>'+(d.solved?'План найден':'План не найден')+'</b>. '+
      Reasoning.esc(d.explanation)+'</p>'+
      (d.solved?'<p class="small">Минимальное число действий: <b>'+d.stepCount+
      '</b>; проверено состояний: '+d.statesExplored+'.</p>'+
      '<ol class="small">'+d.steps.map(x=>'<li>'+Reasoning.esc(x.action)+
        '<div class="muted">После: '+Object.entries(x.after).map(([name,val])=>
          Reasoning.esc(name)+': '+val).join('; ')+'</div></li>').join('')+
      '</ol>':'<p class="small">Проверено состояний: '+d.statesExplored+'.</p>')+
      '<p class="small muted">'+Reasoning.esc(d.warning)+'</p>'+
      '<p class="small muted">План не создаёт автоматически карточки или связи.</p></section>';
  },
  async solvePlan() {
    const r=Reasoning.current();
    if(!r||r.taskKind!=='planning'||!r.formalPlan)
      return toast('Сначала выберите планирование и задайте правила.','bad');
    const snapshot=this.analysisSnapshot(r),s={snapshot,pending:true};
    this.planReports.set(r.id,s);
    const refresh=()=>{const panel=document.getElementById('reasoningPlanReport');
      if(panel && Reasoning.current()?.id===r.id)panel.innerHTML=this.planPanel(r);};
    refresh();
    try {
      const response=await fetch('api/reasoning/plan',{method:'POST',
        headers:{'Content-Type':'application/json'},body:snapshot});
      const data=await response.json();
      if(!response.ok)throw new Error(data.error||'Не удалось найти план.');
      if(!data||data.verifiedWithinModel!==true||!Array.isArray(data.steps)||
          data.scope!=='task_model')throw new Error('План не прошёл проверку формата.');
      s.data=data;
    }catch(e){s.error=e.message||'Ошибка поиска плана.';}
    finally{s.pending=false;refresh();}
  },
  comparison: new Map(),
  comparisonPanel(r) {
    const state=this.comparison.get(r.id);
    if(!state) return '';
    if(state.snapshot!==this.analysisSnapshot(r))
      return '<p class="small muted">Карта изменилась. Сравните альтернативы заново.</p>';
    if(state.pending) return '<p class="small muted">ИИ составляет предварительную матрицу критериев…</p>';
    if(state.error) return '<section class="card"><p role="alert">'+Reasoning.esc(state.error)+'</p>'+
      '<button class="btn" data-act="reasoningCompare">Повторить сравнение</button></section>';
    const d=state.data;
    if(!d) return '';
    const sourceLabels=(ids=[])=>ids.map(id=>{
      const source=d.evidence?.[id];
      return source ? Reasoning.esc(source.kind==='dialogue'?'Ответ: '+source.title:
        source.type+': '+source.title) : 'Неизвестный источник';
    }).join('; ')||'Нет ссылок на основания';
    const labels={satisfied:'Предположительно выполнено',conflict:'Возможное противоречие',
      unknown:'Недостаточно данных'};
    const types={hard:'Обязательное ограничение',soft:'Критерий предпочтения'};
    const criteria=d.criteria;
    const rows=d.rows.map(row=>{
      const option=d.options.find(o=>o.id===row.optionId);
      return '<tr><th style="text-align:left;min-width:140px">'+Reasoning.esc(option?.title||row.optionId)+'</th>'+
        criteria.map(criterion=>{
          const cell=row.assessments.find(x=>x.criterionId===criterion.id);
          if(!cell)return '<td>Нет оценки</td>';
          return '<td style="min-width:180px;vertical-align:top"><strong>'+
            Reasoning.esc(labels[cell.status]||'Неизвестно')+'</strong>'+
            '<div class="small">'+Reasoning.esc(cell.basis)+'</div>'+
            '<div class="small muted"><b>Основания:</b> '+sourceLabels(cell.sourceIds)+'</div>'+
            '<div class="small muted">'+Reasoning.esc(cell.auditNote||'')+'</div>'+
            '<div class="small muted">Проверить: '+Reasoning.esc(cell.check)+'</div>'+
            (cell.sourceIds?.length?'<button class="btn sm" data-act="reasoningInspectClaim" data-kind="cell" data-criterion="'+Reasoning.esc(criterion.id)+'" data-option="'+Reasoning.esc(row.optionId)+'">Проверить основания</button>':'')+
            this.inspectionHtml(r,state,'cell:'+row.optionId+':'+criterion.id)+'</td>';
        }).join('')+'</tr>';
    }).join('');
    return '<section class="reasoning-comparison" style="margin-top:14px"><h3>Матрица сравнения</h3>'+
      '<p class="small">'+Reasoning.esc(d.explanation)+'</p>'+
      '<p class="small"><strong>Решение не установлено.</strong> '+Reasoning.esc(d.warning)+'</p>'+
      '<div style="overflow-x:auto"><table class="table" style="min-width:530px;width:100%"><thead><tr>'+
      '<th>Вариант</th>'+criteria.map(x=>'<th style="min-width:180px">'+Reasoning.esc(x.name)+
        '<div class="small muted">'+Reasoning.esc(types[x.kind])+'</div>'+
        '<div class="small muted">Основание: '+Reasoning.esc(x.reason)+'</div>'+
        '<div class="small muted"><b>Ссылки:</b> '+sourceLabels(x.sourceIds)+'</div>'+
        '<div class="small muted">'+Reasoning.esc(x.verificationNote||'')+'</div>'+
        (x.sourceIds?.length?'<button class="btn sm" data-act="reasoningInspectClaim" data-kind="criterion" data-criterion="'+Reasoning.esc(x.id)+'">Проверить основания</button>':'')+
        this.inspectionHtml(r,state,'criterion:'+x.id)+'</th>').join('')+
      '</tr></thead><tbody>'+rows+'</tbody></table></div>'+
      (d.auditWarnings?.length ?
        '<p class="small"><b>Требуют проверки:</b> '+d.auditWarnings.map(Reasoning.esc).join('; ')+'</p>' : '')+
      '<p class="small"><strong>Следующий шаг:</strong> '+Reasoning.esc(d.nextStep)+'</p>'+
      '<p class="small muted">Предварительные оценки ИИ не являются проверенными фактами. '+
      'Сравнение не изменяет карточки и связи.</p></section>';
  },
  async compareAlternatives() {
    const r=Reasoning.current();
    if(!r || this.comparison.get(r.id)?.pending) return;
    const snapshot=this.analysisSnapshot(r);
    const s={snapshot,pending:true};
    this.comparison.set(r.id,s);
    const refresh=()=>{
      const panel=document.getElementById('reasoningComparisonPanel');
      if(panel && Reasoning.current()?.id===r.id)
        panel.innerHTML=this.comparisonPanel(r);
    };
    refresh();
    try {
      const response=await fetch('api/ai/reasoning/compare',{
        method:'POST',headers:{'Content-Type':'application/json'},
        body:JSON.stringify({...JSON.parse(snapshot),dialogue:r.dialogue||[]})
      });
      const data=await response.json();
      if(!response.ok) throw new Error(data.error||'Не удалось выполнить сравнение.');
      if(!data || !Array.isArray(data.criteria)||!Array.isArray(data.rows)||
          !Array.isArray(data.options)||data.decision!=='not_established'||
          data.verified!==false)
        throw new Error('Получена некорректная матрица сравнения.');
      s.data=data;
    }catch(e){s.error=e.message||'Ошибка сравнительного анализа.';}
    finally{s.pending=false;refresh();}
  },
  variants: new Map(),
  variantsPanel(r) {
    const s=this.variants.get(r.id);
    if (!s) return '';
    if (s.snapshot!==this.analysisSnapshot(r)) return '<p class="muted small">Карта изменилась. Запросите новые варианты.</p>';
    if (s.pending) return '<p class="muted small">ИИ формирует варианты для проверки…</p>';
    if (s.error) return '<section class="card"><p role="alert">'+Reasoning.esc(s.error)+'</p>'+
      '<button class="btn" data-act="reasoningProposeVariants">Повторить запрос</button></section>';
    if (!s.data) return '';
    const kind=s.data.kind;
    const entries=s.data.candidates.map((v,i)=>{
      if(s.reviewed.has(i)) return '';
      const prefix='reasoningVariant'+i;
      const draft=s.drafts?.[i];
      const body=draft?.body ?? [v.description,'Основания: '+v.basis,'Допущения: '+v.assumptions,
        'Проверить: '+v.checks].join('\n\n');
      return '<section class="card reasoning-variant-card"><h4>'+Reasoning.esc(kind)+' '+(i+1)+'</h4>'+
        '<label class="fld"><span>Название</span><input class="inp" id="'+prefix+'Title" value="'+Reasoning.esc(draft?.title ?? v.title)+'"></label>'+
        '<label class="fld"><span>Описание, основания, неопределённости и проверки</span>'+
        '<textarea class="inp" id="'+prefix+'Body" rows="9">'+Reasoning.esc(body)+'</textarea></label>'+
        '<p class="small muted">Предложение ИИ не подтверждено. Перед сохранением проверьте основания и ограничения.</p>'+
        '<div class="row wrap"><button class="btn primary" data-act="reasoningAcceptVariant" data-id="'+i+'">Принять в карту</button>'+
        '<button class="btn" data-act="reasoningRejectVariant" data-id="'+i+'">Отклонить</button></div></section>';
    }).join('');
    return '<section class="reasoning-variants"><h3>Предложения ИИ: '+Reasoning.esc(kind)+'</h3>'+
      '<p class="small">'+Reasoning.esc(s.data.explanation)+'</p>'+
      (entries || '<p class="muted small">Все предложения рассмотрены. При необходимости запросите новые.</p>')+
      '</section>';
  },
  async proposeVariants() {
    const r=Reasoning.current();
    if(!r || this.variants.get(r.id)?.pending) return;
    const snapshot=this.analysisSnapshot(r);
    const s={snapshot,pending:true,reviewed:new Set()};
    this.variants.set(r.id,s);
    const refresh=()=>{
      const panel=document.getElementById('reasoningVariantsPanel');
      if(panel && Reasoning.current()?.id===r.id) panel.innerHTML=this.variantsPanel(r);
    };
    refresh();
    try {
      const response=await fetch('api/ai/reasoning/variants',{
        method:'POST',headers:{'Content-Type':'application/json'},
        body:JSON.stringify({...JSON.parse(snapshot),dialogue:r.dialogue||[]})
      });
      const data=await response.json();
      if(!response.ok) throw new Error(data.error||'Не удалось сформировать варианты.');
      if(!data || !['Альтернатива','Гипотеза'].includes(data.kind) ||
          !Array.isArray(data.candidates) || data.candidates.length<2 ||
          data.candidates.length>3 || !data.explanation?.trim())
        throw new Error('Модель вернула некорректные предложения.');
      s.data=data;
    } catch(e) {s.error=e.message||'Ошибка генерации вариантов.';}
    finally {s.pending=false;refresh();}
  },
  rememberVariantEdits(s) {
    s.drafts=s.drafts||{};
    s.data?.candidates?.forEach((candidate,i)=>{
      if(s.reviewed.has(i)) return;
      const title=document.getElementById('reasoningVariant'+i+'Title');
      const body=document.getElementById('reasoningVariant'+i+'Body');
      if(title&&body) s.drafts[i]={title:title.value,body:body.value};
    });
  },
  acceptVariant(index) {
    const r=Reasoning.current(),s=this.variants.get(r?.id);
    if(!r||!s||s.pending||s.snapshot!==this.analysisSnapshot(r)||
       !s.data?.candidates?.[index]||s.reviewed.has(index))
      return toast('Предложение устарело. Запросите варианты заново.','bad');
    this.rememberVariantEdits(s);
    const title=s.drafts?.[index]?.title.trim();
    const body=s.drafts?.[index]?.body.trim();
    if(!title||!body) return toast('Введите название и описание.','bad');
    const type=s.data.kind==='Гипотеза'?'hypothesis':'alternative';
    if(r.nodes.some(n=>n.type===type&&n.title.toLocaleLowerCase()===title.toLocaleLowerCase()))
      return toast('Карточка с таким названием уже существует.','bad');
    const node=Reasoning.addNode(type,title,body);
    if(!node) return toast('Не удалось создать карточку.','bad');
    s.reviewed.add(index);
    // Acceptance is a deliberate graph change. Keep unreviewed proposals usable.
    s.snapshot=this.analysisSnapshot(Reasoning.current());
    App.renderView();
    toast('Вариант добавлен в карту после подтверждения. Остальные можно рассмотреть отдельно.');
  },
  rejectVariant(index) {
    const r=Reasoning.current(),s=this.variants.get(r?.id);
    if(!r||!s||s.snapshot!==this.analysisSnapshot(r)||!s.data?.candidates?.[index])
      return toast('Предложение устарело.','bad');
    this.rememberVariantEdits(s);
    s.reviewed.add(index);
    const panel=document.getElementById('reasoningVariantsPanel');
    if(panel) panel.innerHTML=this.variantsPanel(r);
    toast('Предложение отклонено. Карта не изменена.');
  },
  nextSteps: new Map(),
  rejectedQuestions(r) {
    try {
      const all = JSON.parse(localStorage.getItem('lgr.reasoning.rejected.v1') || '{}');
      return Array.isArray(all[r.id]) ? all[r.id].slice(-50) : [];
    } catch { return []; }
  },
  rememberRejected(r, question, reason) {
    try {
      const all = JSON.parse(localStorage.getItem('lgr.reasoning.rejected.v1') || '{}');
      const existing = Array.isArray(all[r.id]) ? all[r.id] : [];
      all[r.id] = [...existing, {question, reason}].slice(-50);
      localStorage.setItem('lgr.reasoning.rejected.v1', JSON.stringify(all));
    } catch { toast('Не удалось сохранить историю отклонений.', 'bad'); }
  },
  dialoguePanel(r) {
    const history=(r.dialogue || []).slice(-12).reverse();
    if (!history.length) return '<div class="muted small">История уточнений пока пуста.</div>';
    return history.map(entry=>'<div class="reasoning-dialogue-entry"><div class="small"><b>ИИ:</b> '+
      Reasoning.esc(entry.question)+'</div><div class="small"><b>Вы:</b> '+
      Reasoning.esc(entry.answer || (entry.outcome==='rejected'?'Предложение отклонено':'Нет ответа'))+
      '</div><div class="muted small">'+(entry.outcome==='card'?'Создана карточка «'+Reasoning.esc(entry.cardType)+'»':
      entry.outcome==='rejected'?'Отклонено'+(entry.reason?': '+Reasoning.esc(entry.reason):''):
      'Сохранено только в истории')+'</div></div>').join('');
  },
  nextStepPanel(r) {
    const s = this.nextSteps.get(r.id);
    if (!s) return '<div class="small muted" style="padding:8px 0">Нажмите «Продолжить рассуждение», чтобы ИИ предложил необходимое уточнение либо объяснил, почему дальнейшие вопросы не нужны.</div>';
    if (s.snapshot !== this.analysisSnapshot(r)) return '<div class="small muted" style="padding:10px 16px">Карта изменилась. Запросите следующий шаг заново.</div>';
    if (s.pending) return '<div class="small muted" style="padding:10px 16px">ИИ определяет следующий шаг…</div>';
    if (s.error) return '<div role="alert" style="padding:10px 16px">' + Reasoning.esc(s.error) + '</div>';
    const d = s.data;
    if (!d) return '';
    if (d.action==='inspect_structure') {
      return '<section class="card" style="margin:10px 0"><h3>Структура причинной задачи</h3>'+
        '<p>'+Reasoning.esc(d.explanation)+'</p>'+
        '<button class="btn" data-act="reasoningInspectCase">Проверить структуру</button></section>';
    }
    if (['formalize','solve'].includes(d.action)) {
      return '<section class="card" style="margin:10px 0"><h3>Следующий этап: '+
        (d.action==='formalize'?'Формализовать правила':'Найти план')+'</h3>'+
        '<p>'+Reasoning.esc(d.explanation)+'</p>'+
        '<div class="row wrap"><button class="btn primary" data-act="'+
        (d.action==='formalize'?'reasoningEditPlan':'reasoningSolvePlan')+'">'+
        (d.action==='formalize'?'Задать правила':'Найти план')+'</button></div></section>';
    }
    if (['explore','compare','evaluate'].includes(d.action)) {
      const labels={explore:'Сформировать варианты',compare:'Сравнить варианты',evaluate:'Проверить гипотезы'};
      return '<section class="card" style="margin:10px 0"><h3>Следующий этап: '+labels[d.action]+'</h3>'+
        '<p>'+Reasoning.esc(d.explanation)+'</p>'+
        '<p class="small muted">Этап определён по структуре карты и истории ответов. Это не готовый вывод. '+
        'Новые карточки и связи автоматически не создаются.</p>'+
        '<div class="row wrap">'+
        (['explore','compare','evaluate'].includes(d.action) ?
          '<button class="btn primary" data-act="reasoningProposeVariants">ИИ, предложи варианты</button>' : '')+
        (d.action==='explore' ? '<button class="btn" data-act="'+(r.mode==='research'?'reasoningAddHypothesis':'reasoningAddAlternative')+'">'+
          (r.mode==='research'?'Добавить гипотезу вручную':'Добавить вариант вручную')+'</button>' : '')+
        (['compare','evaluate'].includes(d.action) ?
          '<button class="btn primary" data-act="reasoningCompare">Сравнить по критериям</button>' : '')+
        '<button class="btn" data-act="reasoningAnalyze">Разобрать карту</button>'+
        '<button class="btn" data-act="reasoningCopyPrompt">Промпт для внешнего чата</button></div></section>';
    }
    if (d.action === 'finish') return '<section class="card" style="margin:10px 0"><h3>ИИ предлагает остановить уточнения</h3><p>' + Reasoning.esc(d.explanation) + '</p><p class="small muted">Рассуждение автоматически не закрывается. Вы можете продолжить его позднее.</p></section>';
    return '<section class="card" style="margin:10px 0"><h3>Новая карточка: ' + Reasoning.esc(d.cardType) + '</h3>' +
      '<p><b>Зачем:</b> ' + Reasoning.esc(d.explanation) + '</p><p><b>Вопрос:</b> ' + Reasoning.esc(d.question) + '</p>' +
      '<label class="fld"><span>Тип карточки (можно изменить)</span><select class="inp" id="reasoningNextType">' +
      Object.entries(Reasoning.NODE_TYPES).filter(([k])=>k!=='question'&&k!=='conclusion'&&k!=='evidence').map(([k,v])=>
        '<option value="'+k+'" '+(v===d.cardType?'selected':'')+'>'+Reasoning.esc(v)+'</option>').join('')+
      '</select></label>' +
      '<label class="fld"><span>Название карточки</span><input class="inp" id="reasoningNextTitle" value="' + Reasoning.esc(d.title) + '"></label>' +
      '<label class="fld"><span>Ваш ответ</span><textarea class="inp" id="reasoningNextAnswer" rows="3" placeholder="Опишите то, что известно."></textarea></label>' +
      (d.linkSourceId ? '<label class="fld"><input type="checkbox" id="reasoningNextLink"> Создать предложенную связь «'+Reasoning.esc(d.linkType)+'» от «'+Reasoning.esc(r.nodes.find(n=>n.id===d.linkSourceId)?.title||'')+'» к новой карточке (только если смысл связи верен)</label>' : '') +
      '<label class="fld"><span>Почему вопрос не подходит? (необязательно)</span><input class="inp" id="reasoningRejectReason" placeholder="Например: требует расчёта или уже обсуждалось"></label>' +
      '<div class="row wrap"><button class="btn primary" data-act="reasoningAcceptNextStep">Добавить карточку</button><button class="btn" data-act="reasoningSaveDialogueOnly">Только в историю</button><button class="btn" data-act="reasoningRejectNextStep">Отклонить</button></div></section>';
  },
  async nextStep() {
    const r = Reasoning.current();
    if (!r || this.nextSteps.get(r.id)?.pending) return;
    const snapshot = this.analysisSnapshot(r), s = {snapshot, pending:true};
    this.nextSteps.set(r.id, s);
    const refresh = () => {
      const panel = document.getElementById('reasoningNextStepPanel');
      if (panel && Reasoning.current()?.id === r.id) panel.innerHTML = this.nextStepPanel(r);
    };
    refresh();
    try {
      const response = await fetch('api/ai/reasoning/next-step', {
        method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({...JSON.parse(snapshot), dialogue:r.dialogue || [], rejectedQuestions:this.rejectedQuestions(r)})
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || 'Не удалось получить следующий шаг.');
      if (!data || !['ask','finish','explore','compare','evaluate','formalize','solve','inspect_structure'].includes(data.action) || !data.explanation?.trim())
        throw new Error('ИИ не объяснил предлагаемый шаг.');
      // The AI receives public n1/n2 IDs; map them back to the actual graph IDs.
      const refs = JSON.parse(snapshot).nodes;
      const index = refs.findIndex(n => n.id === data.linkSourceId);
      data.linkSourceId = index >= 0 ? r.nodes[index]?.id || '' : '';
      if (!data.linkSourceId) data.linkType = '';
      s.data = data;
    } catch (e) { s.error = e.message || 'Ошибка разбора.'; }
    finally { s.pending = false; refresh(); }
  },
  acceptNextStep() {
    const r = Reasoning.current(), s = this.nextSteps.get(r?.id);
    if (!r || !s || s.pending || s.snapshot !== this.analysisSnapshot(r) || s.data?.action !== 'ask')
      return toast('Предложение устарело. Запросите следующий шаг заново.', 'bad');
    const body = document.getElementById('reasoningNextAnswer')?.value.trim();
    const title = document.getElementById('reasoningNextTitle')?.value.trim();
    if (!body || !title) return toast('Укажите название и ответ.', 'bad');
    const d = s.data;
    const type = document.getElementById('reasoningNextType')?.value;
    if (!Reasoning.NODE_TYPES[type] || type === 'question' || type === 'conclusion' || type === 'evidence')
      return toast('Выберите тип содержательной карточки.', 'bad');
    const n = Reasoning.addNode(type, title, body);
    if (!n) return toast('Карточку не удалось создать.', 'bad');
    if (document.getElementById('reasoningNextLink')?.checked) {
      const linkType = Object.keys(Reasoning.EDGE_TYPES).find(k => Reasoning.EDGE_TYPES[k] === d.linkType);
      if (linkType && r.nodes.some(old => old.id === d.linkSourceId))
        Reasoning.addEdge(d.linkSourceId, n.id, linkType, 'Связь отдельно подтверждена пользователем.');
    }
    Reasoning.addDialogue(d.question, body, 'card', n.id, Reasoning.NODE_TYPES[type]);
    this.nextSteps.delete(r.id);
    App.renderView();
    toast('Ответ сохранён в истории, содержательная карточка добавлена.');
  },
  saveDialogueOnly() {
    const r=Reasoning.current(),s=this.nextSteps.get(r?.id);
    if (!r || !s || s.data?.action!=='ask' || s.snapshot!==this.analysisSnapshot(r))
      return toast('Предложение устарело.', 'bad');
    const answer=document.getElementById('reasoningNextAnswer')?.value.trim();
    if (!answer) return toast('Введите ответ или пояснение.', 'bad');
    Reasoning.addDialogue(s.data.question, answer, 'dialogue');
    this.nextSteps.delete(r.id);
    App.renderView();
    toast('Ответ записан только в историю, граф не изменён.');
  },
  rejectNextStep() {
    const r = Reasoning.current(); if (!r) return;
    const s = this.nextSteps.get(r.id);
    if (s?.data?.action === 'ask') {
      const reason = document.getElementById('reasoningRejectReason')?.value.trim() || 'Пользователь отклонил запрос';
      this.rememberRejected(r, s.data.question, reason);
      Reasoning.addDialogue(s.data.question, '', 'rejected', '', '', reason);
    }
    this.nextSteps.delete(r.id); App.renderView(); toast('Отклонение запомнено. Граф не изменён.');
  },
  analyses: new Map(),
  analysisSnapshot(r) {
    const ids = new Map(r.nodes.map((node, i) => [node.id, 'n' + (i + 1)]));
    return JSON.stringify({
      title: r.title, question: r.question, mode: Reasoning.MODES[r.mode] || r.mode,
      taskKind:r.taskKind||'auto',taskScope:r.taskScope||'auto',
      formalPlan:r.formalPlan||null,
      formalizationReviews:r.formalizationReviews||{},
      dialogue:(r.dialogue||[]).map(d=>({id:d.id,question:d.question,
        answer:d.answer||'',outcome:d.outcome||'dialogue',cardId:d.cardId||'',
        cardType:d.cardType||'',reason:d.reason||''})),
      status: Reasoning.STATUSES[r.status] || r.status, result: Reasoning.RESULTS[r.result] || '',
      nodes: r.nodes.map(n => ({id: ids.get(n.id), type: Reasoning.NODE_TYPES[n.type], title: n.title, body: n.body || ''})),
      edges: r.edges.map(e => ({source: ids.get(e.source), target: ids.get(e.target),
        type: Reasoning.EDGE_TYPES[e.type], context: e.context || ''}))
    });
  },
  chatPrompt(r) {
    const map = JSON.parse(this.analysisSnapshot(r));
    map.dialogue = (r.dialogue || []).map(x=>({
      question:x.question, answer:x.answer || '', outcome:x.outcome,
      reason:x.reason || '', cardType:x.cardType || ''
    }));
    return [
      'Помоги мне решить исходный вопрос карты LifeGraph. Отвечай по-русски, простыми словами.',
      'Ниже полный материал: question — исходная задача, nodes — смысловые карточки, edges — связи, dialogue — история вопросов ИИ и ответов пользователя. Сведения из истории учитывать наравне с содержанием карточек, но не считать автоматически доказанными техническими требованиями.',
      'Раздели известные факты, слова пользователя без независимого подтверждения, предположения и неизвестное. Не спрашивай снова то, на что уже есть ответ в dialogue. Не перекладывай на пользователя выбор места или инженерные расчёты.',
      'Не путай ещё не выбранное место отверстия или выхлопной трубы с невозможностью выбирать место самого отопителя: оцени эти решения совместно. Требования безопасности проверяй по руководству конкретной модели. Не придумывай зазоры или нормативы.',
      'Предложи 2–3 возможных варианта для дальнейшей проверки по геометрии и доступным условиям, сравни их преимущества, ограничения и требования к безопасному отводу продуктов сгорания. Не объявляй вариант безопасным или оптимальным без подтверждения необходимых условий.',
      'Если важнейших сведений не хватает, перечисли их и задай один вопрос о реально доступных пользователю исходных данных. Отдельно назови, какие выводы прежнего ИИ были некорректными.',
      JSON.stringify(map, null, 2)
    ].join('\n\n');
  },
  async copyPrompt() {
    const r = Reasoning.current();
    if (!r) return;
    const prompt = this.chatPrompt(r);
    try {
      await navigator.clipboard.writeText(prompt);
      toast('Промпт скопирован. Вставьте его в чат с ИИ.');
    } catch {
      UI.open('<h3>Промпт для чата с ИИ</h3><label class="fld"><span>Скопируйте текст вручную</span><textarea class="inp" id="reasoningPromptText" rows="12" readonly></textarea></label><button class="btn" data-close>Закрыть</button>');
      const field = document.getElementById('reasoningPromptText');
      field.value = prompt;
      field.focus();
      field.select();
    }
  },
  chatProvider() {
    return localStorage.getItem('lgr.reasoning.provider') === 'chatgpt' ? 'chatgpt' : 'deepseek';
  },
  chatUrlKey(provider) {
    return provider === 'chatgpt' ? 'lgr.reasoning.chatUrl' : 'lgr.reasoning.deepseekUrl';
  },
  chatSettings(start = false) {
    UI.open('<h3>Настройки чата</h3><label class="fld"><span>Сервис</span><select class="inp" id="reasoningProvider"><option value="deepseek">DeepSeek</option><option value="chatgpt">ChatGPT</option></select></label><label class="fld"><span>Ссылка на вашу переписку</span><input id="reasoningChatUrl" class="inp" placeholder="https://chatgpt.com/c/…"></label>' +
      '<label class="fld"><span>Как сформулировать практический вывод</span><textarea id="reasoningChatStyle" class="inp" rows="3" placeholder="Например: решение, причина, одно действие"></textarea></label>' +
      '<button id="reasoningChatSave" class="btn primary">' + (start ? 'Сохранить и отправить карту' : 'Сохранить') + '</button>');
    const url = document.getElementById('reasoningChatUrl');
    const style = document.getElementById('reasoningChatStyle');
    const provider = document.getElementById('reasoningProvider');
    provider.value = this.chatProvider();
    provider.onchange = () => {
      url.placeholder = provider.value === 'deepseek' ? 'https://chat.deepseek.com/a/chat/s/…' : 'https://chatgpt.com/c/…';
      url.value = localStorage.getItem(this.chatUrlKey(provider.value)) || '';
    };
    provider.onchange();
    style.value = localStorage.getItem('lgr.reasoning.chatStyle') || '';
    document.getElementById('reasoningChatSave').onclick = () => {
      const link = url.value.trim().replace(/\/$/, '');
      const pattern = provider.value === 'deepseek' ? /^https:\/\/chat\.deepseek\.com\/a\/chat\/s\/[\w-]+$/ : /^https:\/\/chatgpt\.com\/c\/[\w-]+$/;
      if (!pattern.test(link)) return toast('Нужна ссылка вида ' + url.placeholder, 'bad');
      localStorage.setItem('lgr.reasoning.provider', provider.value);
      localStorage.setItem(this.chatUrlKey(provider.value), link);
      localStorage.setItem('lgr.reasoning.chatStyle', style.value.trim());
      UI.close();
      if (start) this.analyze(false, link);
    };
  },
  async requestWebChat(r, url, conclude) {
    if (!globalThis.chrome?.runtime?.sendMessage) throw new Error('Загрузите расширение LifeGraph и обновите страницу.');
    const id = crypto.randomUUID();
    const prompt = [this.chatPrompt(r), localStorage.getItem('lgr.reasoning.chatStyle'),
      conclude ? 'Учти сохранённый ответ пользователя и подведи итог без нового вопроса.' : '',
      'Для интерфейса верни только JSON. В summary помести практический вывод или один конкретный вопрос. ' +
      'action: answer для уточнения, observe для наблюдения или finish для итога. Заполни четыре раздела, ' +
      'cards содержит только ID использованных карточек. Скопируй id запроса. Формат:',
      JSON.stringify({id, summary:'…', action:'finish', analysis:Object.fromEntries(
        ['question','basis','gap','next'].map(k => [k, {text:'…',cards:[]}]))})
    ].filter(Boolean).join('\n\n');
    const reply = await new Promise((resolve, reject) => {
      chrome.runtime.sendMessage('plfojejpbkkbmdamghbjflbdfpkgnmaj', {type:'reasoningChat', id, url, prompt}, value => {
        const error = chrome.runtime.lastError;
        if (error) reject(new Error('Нет связи с расширением. Проверьте его установку и вкладку выбранного чата.'));
        else resolve(value);
      });
    });
    if (reply?.error) throw new Error(reply.error);
    const data = reply?.data;
    const ids = new Set(JSON.parse(this.analysisSnapshot(r)).nodes.map(n => n.id));
    if (data?.id !== id || typeof data.summary !== 'string' || !data.summary.trim() ||
        !['finish','answer','observe'].includes(data.action)) throw new Error('Некорректный ответ чата.');
    const analysis = {};
    for (const key of ['question','basis','gap','next']) {
      const part = data.analysis?.[key];
      if (typeof part?.text !== 'string' || !Array.isArray(part.cards) || !part.cards.every(ref => ids.has(ref)))
        throw new Error('Чат вернул неверную структуру раздела или ссылку на карточку.');
      analysis[key] = {text:part.text, cards:part.cards};
    }
    return {summary:data.summary, action:conclude ? 'finish' : data.action, analysis};
  },
  analysisPanel(r) {
    const state = this.analyses.get(r.id);
    if (!state) return '';
    if (state.snapshot !== this.analysisSnapshot(r)) return '<p class="muted small">Карта изменилась. Запустите разбор ещё раз.</p>';
    if (state.pending) return '<p class="muted">ИИ разбирает карту…</p>';
    if (state.error) return '<div role="alert"><p>' + Reasoning.esc(state.error) + '</p>' +
      (state.chatUrl ? '<p class="small muted">Для ручного разбора можно скопировать весь промпт вместе с историей уточнений и вставить его в выбранный внешний чат.</p>' +
      '<button class="btn primary" data-act="reasoningCopyPrompt">Скопировать промпт для чата</button>' : '') + '</div>';
    const labels = {question:r.mode === 'research' ? 'Исследовательский вопрос' : 'Вопрос и критерий', basis:r.mode === 'research' ? 'Анализ гипотез' : 'Основание гипотезы', gap:'Чего не хватает', next:'Следующая проверка'};
    const cards = new Map(JSON.parse(state.snapshot).nodes.map(n => [n.id, n.title]));
    const summary = Reasoning.esc(state.summary || state.analysis.next.text);
    let controls = '<button class="btn" data-act="reasoningSaveConclusion">Сохранить вывод в схеме</button>';
    if (state.action === 'answer' || state.action === 'observe') {
      const label = state.targetId
        ? 'Дополните наблюдение «' + Reasoning.esc(r.nodes.find(n => n.id === state.targetId).title) + '»'
        : 'Добавьте в схему наблюдение';
      controls = '<label class="fld"><span>' + label + '</span><textarea class="inp" rows="2" ' +
        'id="reasoningAnswer" placeholder="Запишите своими словами, что вы видели или помните"></textarea></label>' +
        '<button class="btn primary" data-act="reasoningSubmitAnswer">Записать и получить вывод</button>';
    }
    return '<section><h3>Практический вывод</h3><p>' + summary + '</p>' + controls +
      '<details><summary class="btn">Полный анализ</summary>' + Object.entries(labels).map(([key, label]) => {
      const part = state.analysis[key];
      const refs = [...new Set(part.cards)].map(id => Reasoning.esc(cards.get(id))).join(' · ');
      const evidence = (part.evidence || []).map(note => '<p class="small">' + Reasoning.esc(note) + '</p>').join('');
      const warning = part.warning ? '<p class="muted small">' + Reasoning.esc(part.warning) + '</p>' : '';
      return '<h4>' + label + '</h4><p>' + Reasoning.esc(part.text) + '</p>' + evidence + warning +
        (refs ? '<p class="muted small">Карточки: ' + refs + '</p>' : '');
    }).join('') + '</details></section><hr>';
  },
  submitAnswer() {
    const r = Reasoning.current();
    const state = this.analyses.get(r?.id);
    if (!state || state.snapshot !== this.analysisSnapshot(r)) return;
    const answer = document.getElementById('reasoningAnswer')?.value.trim();
    if (!answer) return toast('Введите ответ или напишите «не помню».');
    const note = 'Уточнение разбора: ' + state.summary + '\nОтвет пользователя: ' + answer;
    const node = r.nodes.find(n => n.id === state.targetId);
    if (node) Reasoning.updateNode(node.id, {body:[node.body, note].filter(Boolean).join('\n\n')});
    else Reasoning.addNode('observation', answer.slice(0, 80), note);
    App.renderView();
    if (Reasoning.saveState === 'error') return toast('Ошибка сохранения. Экспортируйте карту.', 'bad');
    return this.analyze(true, state.chatUrl);
  },
  saveConclusion() {
    const r = Reasoning.current();
    const state = this.analyses.get(r?.id);
    if (!state || state.snapshot !== this.analysisSnapshot(r) || !state.summary) return;
    Reasoning.addNode('conclusion', 'Вывод по вопросу', state.summary);
    App.renderView();
  },
  async analyze(conclude = false, chatUrl = null) {
    const r = Reasoning.current();
    if (!r) return;
    if (!r.nodes.length) return toast('Добавьте хотя бы одну карточку.');
    const snapshot = this.analysisSnapshot(r);
    const prior = this.analyses.get(r.id);
    if (prior?.pending && prior.snapshot === snapshot) return;
    conclude = conclude || Boolean(prior?.conclude && prior.snapshot === snapshot);
    const state = {snapshot, pending:true, conclude, chatUrl};
    this.analyses.set(r.id, state);
    const refresh = () => {
      const panel = document.getElementById('reasoningAnalysis');
      if (panel && Reasoning.current()?.id === r.id) panel.innerHTML = this.analysisPanel(Reasoning.current());
    };
    refresh();
    try {
      let data;
      if (chatUrl) {
        data = await this.requestWebChat(r, chatUrl, conclude);
      } else {
        const response = await fetch('api/ai/reasoning', {method:'POST',
          headers:{'Content-Type':'application/json'}, body:conclude
            ? JSON.stringify({...JSON.parse(snapshot), conclude:true}) : snapshot});
        data = await response.json();
        if (!response.ok) throw new Error(data.error || 'Разбор не выполнен.');
      }
      state.analysis = data.analysis;
      state.summary = data.summary || data.analysis.next.text;
      state.action = data.action;
      const index = JSON.parse(snapshot).nodes.findIndex(n => n.id === data.target);
      state.targetId = r.nodes[index]?.id;
    } catch (error) {
      state.error = error.message || 'Не удалось выполнить разбор.';
    } finally {
      state.pending = false;
      refresh();
    }
  },
  exportCurrent(){const r=Reasoning.current();if(!r)return;download(JSON.stringify({format:'lifegraph-reasoning',version:1,exportedAt:new Date().toISOString(),items:[r]},null,2),'reasoning-'+r.id+'.json','application/json');},
  importFile(input){const file=input.files&&input.files[0];if(!file)return;const reader=new FileReader();reader.onload=()=>{try{Reasoning.importJSON(reader.result,false);App.renderView();toast('Задачи импортированы');}catch(e){toast('Импорт не выполнен: '+e.message,'bad');}};reader.readAsText(file);input.value='';},
  async removeCurrent(){const r=Reasoning.current();if(r&&await UI.confirm('Удалить рассуждение «'+r.title+'» вместе со всеми карточками и связями?','Удалить')){Reasoning.remove(r.id);App.renderView();}},
  finish(){Reasoning.update({status:'completed'});App.renderView();}
};
Views.reasoning=ReasoningView;
