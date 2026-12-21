/* Global network of independent thoughts and their semantic relations. */
(function () {
  'use strict';
  const TD = window.ThoughtDevelopment;
  if (!TD || !window.cytoscape) return;
  const reflection = Views.reflection;
  const kinds = {
    develops: {label:'Развивает',color:'#4388D8',arrow:'triangle'},
    explains: {label:'Объясняет',color:'#24A77A',arrow:'triangle'},
    supports: {label:'Подтверждает',color:'#479B89',arrow:'triangle'},
    contradicts: {label:'Противоречит',color:'#D36B78',arrow:'tee'},
    associates: {label:'Ассоциируется',color:'#8B97A5',arrow:'none'},
    generates: {label:'Порождает',color:'#D39A38',arrow:'triangle'}
  };
  const safe = value => String(value ?? '').replace(/[&<>"']/g, ch => ({
    '&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'
  }[ch]));
  // Link creation/editing from the PM map is scoped to the currently open field.
  // Stored cross-field links are preserved, but cannot be newly created invisibly.
  const thoughts = () => {
    const items = [...thoughtLibraryItems()].sort((a,b)=>(a.t||0)-(b.t||0));
    const fieldId = reflection.activeFieldId || null;
    return fieldId ? items.filter(item => item.thoughtFieldId === fieldId) : items;
  };
  const links = () => D.s.thoughtLinks || [];
  const nodeId = id => 'idea-' + id;
  const edgeId = id => 'thought-link-' + id;
  const validRelations = items => {
    const ids=new Set(items.map(item=>item.id));
    return links().filter(link=>ids.has(link.sourceThoughtId)&&ids.has(link.targetThoughtId));
  };
  const networkFor = (items, focusId) => {
    const focus = items.find(item => item.id === focusId);
    if (!focus) return {focus:null,items:[],relations:[]};
    const relations = validRelations(items).filter(link =>
      link.sourceThoughtId === focusId || link.targetThoughtId === focusId
    );
    const visibleIds = new Set([focusId]);
    relations.forEach(link => {
      visibleIds.add(link.sourceThoughtId);
      visibleIds.add(link.targetThoughtId);
    });
    return {
      focus,
      items: items.filter(item => visibleIds.has(item.id)),
      relations
    };
  };

  TD.networkCy = null;
  TD.networkPanel = function () {
    const allItems = thoughts();
    const network = networkFor(allItems, reflection.selected);
    if (!network.focus) {
      reflection.screen = 'library';
      return TD.libraryPanel();
    }
    const sourceText = String(network.focus.text || '').replace(/\s+/g,' ').trim();
    const preview = sourceText.length > 180 ? sourceText.slice(0,177) + '…' : sourceText;
    const backLabel = reflection.networkReturnScreen === 'workspace' ? '← К мысли' : '← Мои мысли';
    const connectedCount = Math.max(0, network.items.length - 1);
    const canLinkExisting = allItems.some(item => item.id !== network.focus.id);
    return '<div class="td-network-page">' +
      '<header class="td-network-header">' +
        '<button type="button" class="btn sm" id="td-network-back">' + backLabel + '</button>' +
        '<div class="td-network-heading"><h2>Карта связей</h2>' +
          '<p><strong>Исходная мысль:</strong> ' + safe(preview) + '</p></div>' +
        '<div class="td-network-actions">' +
          '<button type="button" class="btn" id="td-network-add-existing" ' + (!canLinkExisting ? 'disabled' : '') +
            '>Связать с существующей</button>' +
          '<button type="button" class="btn primary" id="td-network-add-new">+ Новая мысль и связь</button></div>' +
      '</header>' +
      '<div class="td-network-toolbar"><span class="td-network-stats">' +
        '1 исходная мысль · ' + connectedCount + ' связанных · ' + network.relations.length + ' связей</span>' +
        '<div class="td-network-zoom"><button type="button" class="btn sm" id="td-network-zoom-out" aria-label="Уменьшить">−</button>' +
          '<button type="button" class="btn sm" id="td-network-zoom-in" aria-label="Увеличить">+</button>' +
          '<button type="button" class="btn sm" id="td-network-fit">Обзор</button></div></div>' +
      '<section class="td-network-canvas" aria-label="Карта связей выбранной мысли">' +
        '<div id="td-network-cy"></div>' +
        (!network.relations.length ? '<div class="td-network-empty td-network-unconnected">У этой мысли пока нет связей. Свяжите её с существующей мыслью или создайте новую — связь будет добавлена сразу.</div>' : '') +
      '</section>' +
      '<footer class="td-network-legend">' +
        Object.entries(kinds).map(([,item])=>'<span><i style="background:'+item.color+'"></i>'+item.label+'</span>').join('') +
      '</footer></div>';
  };

  TD.openNetworkForThought = function (thoughtId, returnScreen = 'library') {
    const item = thoughts().find(entry => entry.id === thoughtId);
    if (!item) {
      toast('Выбранная мысль больше не найдена.', 'bad');
      return;
    }
    reflection.selected = item.id;
    reflection.networkReturnScreen = returnScreen === 'workspace' ? 'workspace' : 'library';
    reflection.screen = 'network';
    App.renderView();
  };

  TD.openNetworkLinkModal = function (link = null) {
    const items = thoughts();
    const focus = items.find(item => item.id === reflection.selected);
    if (!focus) { toast('Сначала выберите исходную мысль.', 'bad'); return; }
    const otherItems = items.filter(item => item.id !== focus.id);
    if (!link && !otherItems.length) {
      toast('Добавьте ещё одну мысль или создайте новую связанную мысль.', 'bad');
      return;
    }
    const optionHtml = (sourceItems, selectedId) => sourceItems.map(item =>
      '<option value="'+safe(item.id)+'"'+(item.id===selectedId?' selected':'')+'>'+
      safe(String(item.text||'').replace(/\s+/g,' ').slice(0,110))+'</option>'
    ).join('');
    const kindHtml = Object.entries(kinds).map(([key,item]) =>
      '<option value="'+key+'"'+((link?.kind||'associates')===key?' selected':'')+'>'+item.label+'</option>'
    ).join('');
    const first = link?.sourceThoughtId || focus.id;
    const second = link?.targetThoughtId || otherItems[0]?.id;
    const sourceField = link
      ? '<select id="td-network-link-source" class="inp" required>'+optionHtml(items,first)+'</select>'
      : '<div class="td-network-fixed-thought">'+safe(String(focus.text||''))+'</div>';
    const targetOptions = link ? items : otherItems;
    UI.open('<div class="td-network-form"><h3>'+(link?'Изменить связь':'Связать исходную мысль')+'</h3>'+
      '<form id="td-network-link-form">'+
        '<label class="fld"><span>Исходная мысль</span>'+sourceField+'</label>'+
        '<label class="fld"><span>Тип связи</span><select id="td-network-link-kind" class="inp" required>'+kindHtml+'</select></label>'+
        '<label class="fld"><span>Связать с мыслью</span><select id="td-network-link-target" class="inp" required>'+optionHtml(targetOptions,second)+'</select></label>'+
        '<label class="fld"><span>Почему эти мысли связаны? (необязательно)</span><textarea id="td-network-link-note" class="inp" rows="3" maxlength="2000">'+safe(link?.note||'')+'</textarea></label>'+
        '<div class="actions">'+(link?'<button type="button" class="btn danger" id="td-network-link-delete">Удалить связь</button>':'')+
          '<button type="button" class="btn" id="td-network-link-cancel">Отмена</button>'+
          '<button type="submit" class="btn primary">Сохранить</button></div></form></div>');
    $('#td-network-link-cancel')?.addEventListener('click',()=>UI.close());
    $('#td-network-link-delete')?.addEventListener('click',()=>{
      if(!link)return;
      Store.change('Удалена связь между мыслями',state=>{
        state.thoughtLinks=(state.thoughtLinks||[]).filter(item=>item.id!==link.id);
      },{kind:'thoughtLinks'});
      UI.close(); App.renderView(); toast('Связь удалена',null,true);
    });
    $('#td-network-link-form')?.addEventListener('submit',event=>{
      event.preventDefault();
      let sourceThoughtId=link ? $('#td-network-link-source').value : focus.id;
      let targetThoughtId=$('#td-network-link-target').value;
      const kind=$('#td-network-link-kind').value;
      const note=$('#td-network-link-note').value.trim();
      if(sourceThoughtId===targetThoughtId){toast('Выберите две разные мысли.','bad');return;}
      if(kind==='associates' && targetThoughtId<sourceThoughtId)[sourceThoughtId,targetThoughtId]=[targetThoughtId,sourceThoughtId];
      const duplicate=links().find(item=>item.id!==link?.id && item.sourceThoughtId===sourceThoughtId &&
        item.targetThoughtId===targetThoughtId && item.kind===kind);
      if(duplicate){toast('Такая связь уже существует.','bad');return;}
      const stamp=Date.now();
      const record={id:link?.id||uid('tln'),sourceThoughtId,targetThoughtId,kind,note,created:link?.created||stamp,updated:stamp};
      Store.change(link?'Изменена связь между мыслями':'Создана связь между мыслями',state=>{
        state.thoughtLinks=state.thoughtLinks||[];
        const index=state.thoughtLinks.findIndex(item=>item.id===record.id);
        if(index>=0)state.thoughtLinks[index]=record;else state.thoughtLinks.push(record);
      },{kind:'thoughtLinks'});
      UI.close(); App.renderView(); toast(link?'Связь обновлена':'Связь создана',null,true);
    });
  };

  TD.openNetworkNewThoughtModal = function () {
    const focus = thoughts().find(item => item.id === reflection.selected);
    if (!focus) { toast('Сначала выберите исходную мысль.', 'bad'); return; }
    const kindHtml = Object.entries(kinds).map(([key,item]) =>
      '<option value="'+key+'"'+(key==='associates'?' selected':'')+'>'+item.label+'</option>'
    ).join('');
    UI.open('<div class="td-network-form"><h3>Новая мысль и связь</h3>'+
      '<p class="muted small">Новая запись будет сохранена в «Мои мысли» и сразу связана с исходной.</p>'+
      '<form id="td-network-new-form">'+
        '<label class="fld"><span>Исходная мысль</span><div class="td-network-fixed-thought">'+safe(String(focus.text||''))+'</div></label>'+
        '<label class="fld"><span>Новая мысль</span><textarea id="td-network-new-text" class="inp" rows="4" maxlength="20000" required placeholder="Сформулируйте связанную мысль..."></textarea></label>'+
        '<label class="fld"><span>Тип связи</span><select id="td-network-new-kind" class="inp" required>'+kindHtml+'</select></label>'+
        '<label class="fld"><span>Почему эти мысли связаны? (необязательно)</span><textarea id="td-network-new-note" class="inp" rows="3" maxlength="2000"></textarea></label>'+
        '<div class="actions"><button type="button" class="btn" id="td-network-new-cancel">Отмена</button>'+
          '<button type="submit" class="btn primary">Создать и связать</button></div></form></div>');
    $('#td-network-new-cancel')?.addEventListener('click',()=>UI.close());
    $('#td-network-new-form')?.addEventListener('submit',event=>{
      event.preventDefault();
      const text = $('#td-network-new-text').value.trim();
      if (!text) { $('#td-network-new-text').focus(); return; }
      const createdThought = Ops.saveInbox(text, null, {type:'thought'});
      if (!createdThought?.id) { toast('Не удалось сохранить новую мысль.', 'bad'); return; }
      let sourceThoughtId = focus.id;
      let targetThoughtId = createdThought.id;
      const kind = $('#td-network-new-kind').value;
      const note = $('#td-network-new-note').value.trim();
      if (kind === 'associates' && targetThoughtId < sourceThoughtId) {
        [sourceThoughtId,targetThoughtId] = [targetThoughtId,sourceThoughtId];
      }
      const stamp = Date.now();
      const record = {id:uid('tln'),sourceThoughtId,targetThoughtId,kind,note,created:stamp,updated:stamp};
      Store.change('Создана новая мысль и связь',state=>{
        state.thoughtLinks=state.thoughtLinks||[];
        state.thoughtLinks.push(record);
      },{kind:'thoughtLinks'});
      UI.close();
      reflection.selected = focus.id;
      App.renderView();
      toast('Новая мысль создана и связана с исходной.',null,true);
    });
  };


  TD.bindNetwork = function () {
    const allItems = thoughts();
    const network = networkFor(allItems, reflection.selected);
    if (!network.focus) { reflection.screen='library'; return; }
    const items = network.items;
    const relations = network.relations;
    $('#td-network-back')?.addEventListener('click',()=>{
      reflection.screen = reflection.networkReturnScreen === 'workspace' ? 'workspace' : 'library';
      reflection.networkReturnScreen = null;
      App.renderView();
    });
    $('#td-network-add-existing')?.addEventListener('click',()=>this.openNetworkLinkModal());
    $('#td-network-add-new')?.addEventListener('click',()=>this.openNetworkNewThoughtModal());
    if(this.networkCy){this.networkCy.destroy();this.networkCy=null;}
    if(!items.length)return;
    const degree=new Map(items.map(item=>[item.id,0]));
    relations.forEach(link=>{
      degree.set(link.sourceThoughtId,(degree.get(link.sourceThoughtId)||0)+1);
      degree.set(link.targetThoughtId,(degree.get(link.targetThoughtId)||0)+1);
    });
    const elements=[
      ...items.map(item=>{
        const count=degree.get(item.id)||0;
        const text=String(item.text||'').replace(/\s+/g,' ').trim();
        const label=text.length>140?text.slice(0,137)+'…':text;
        return {group:'nodes',data:{
          id:nodeId(item.id),thoughtId:item.id,
          label,
          background:count>=3?'#E6F2EE':count?'#EAF1FB':'#F0F2F5',
          border:count>=3?'#479B89':count?'#668DC6':'#8B97A5',
          borderWidth:count>=3?3.2:count?2.4:1.5
        },classes:item.id===network.focus.id?'td-network-focus':''};
      }),
      ...relations.map(link=>({group:'edges',data:{
        id:edgeId(link.id),linkId:link.id,source:nodeId(link.sourceThoughtId),target:nodeId(link.targetThoughtId),
        label:kinds[link.kind]?.label||link.kind,color:kinds[link.kind]?.color||'#8B97A5',
        arrow:kinds[link.kind]?.arrow||'triangle'
      },classes:'kind-'+link.kind}))
    ];
    this.networkCy=cytoscape({
      container:$('#td-network-cy'),elements,minZoom:0.16,maxZoom:2,boxSelectionEnabled:true,
      style:[
        {selector:'node',style:{shape:'round-rectangle',label:'data(label)',width:'label',height:'label',padding:'18px',
          'font-size':14,'font-weight':600,color:'#263447','text-wrap':'wrap','text-max-width':230,
          'text-valign':'center','text-halign':'center','background-color':'data(background)',
          'border-color':'data(border)','border-width':'data(borderWidth)','overlay-opacity':0,'text-background-opacity':0}},
        {selector:'edge',style:{width:2.6,'curve-style':'bezier','line-color':'data(color)',
          'target-arrow-color':'data(color)','target-arrow-shape':'data(arrow)','line-cap':'round',opacity:0.9,
          label:'data(label)','font-size':10.5,'font-weight':650,color:'data(color)','text-rotation':'autorotate',
          'text-background-color':'#FFFFFF','text-background-opacity':0.94,'text-background-padding':4}},
        {selector:'edge.kind-contradicts',style:{'line-style':'dashed'}},
        {selector:'edge.kind-associates',style:{'line-style':'dotted','target-arrow-shape':'none'}},
        {selector:'node.td-network-focus',style:{'background-color':'#FFF3D1','border-color':'#D39A38','border-width':4.5,'font-size':15,'font-weight':750,'z-index':10}},
        {selector:'node:selected',style:{'border-color':'#D39A38','border-width':4,'overlay-opacity':0}}
      ]
    });
    const cy=this.networkCy;
    let zoomFrame=0,zoomTarget=cy.zoom(),zoomAnchor=null;
    function smoothZoom(target,anchor){
      zoomTarget=Math.max(cy.minZoom(),Math.min(cy.maxZoom(),target));
      zoomAnchor=anchor||{x:cy.width()/2,y:cy.height()/2};
      if(zoomFrame)return;
      const tick=()=>{
        const current=cy.zoom(),next=current+(zoomTarget-current)*0.27;
        if(Math.abs(next-zoomTarget)<0.001){
          cy.zoom({level:zoomTarget,renderedPosition:zoomAnchor});zoomFrame=0;return;
        }
        cy.zoom({level:next,renderedPosition:zoomAnchor});
        zoomFrame=requestAnimationFrame(tick);
      };
      zoomFrame=requestAnimationFrame(tick);
    }
    function resetZoomTarget(){
      if(zoomFrame)cancelAnimationFrame(zoomFrame);
      zoomFrame=0;zoomTarget=cy.zoom();
    }
    cy.userZoomingEnabled(false);
    cy.container().addEventListener('wheel',event=>{
      if(event.ctrlKey)return;
      event.preventDefault();
      const rect=cy.container().getBoundingClientRect();
      const anchor={x:event.clientX-rect.left,y:event.clientY-rect.top};
      smoothZoom(zoomTarget*Math.exp(-event.deltaY*(event.deltaMode===1?16:1)*0.0011),anchor);
    },{passive:false});
    if (relations.length) {
      cy.one('layoutstop',()=>{
        const bounds=cy.nodes().boundingBox();
        const container=cy.container();
        const canvasWidth=container?.clientWidth||0;
        const canvasHeight=container?.clientHeight||0;
        const graphIsTall=bounds.h>bounds.w*1.15;
        const canvasIsWide=canvasWidth>canvasHeight*1.15;
        if(canvasIsWide&&graphIsTall){
          const centerX=(bounds.x1+bounds.x2)/2;
          const centerY=(bounds.y1+bounds.y2)/2;
          cy.nodes().forEach(node=>{
            const point=node.position();
            node.position({x:centerX-(point.y-centerY),y:centerY+(point.x-centerX)});
          });
        }
        cy.fit(cy.elements(),64);
        resetZoomTarget();
      });
      cy.layout({
        name:'cose',animate:false,fit:false,padding:48,nodeRepulsion:10000,idealEdgeLength:220,
        edgeElasticity:95,componentSpacing:140,gravity:0.22,numIter:700
      }).run();
    } else {
      cy.nodes().forEach(node=>node.position({x:0,y:0}));
      cy.fit(cy.nodes(),64);
      resetZoomTarget();
    }
    this.networkCy.on('tap','node',event=>{
      const thoughtId=event.target.data('thoughtId'); if(!thoughtId)return;
      reflection.selected=thoughtId;
      reflection.screen='workspace';
      reflection.networkReturnScreen=null;
      reflection.tab='development';
      App.renderView();
    });
    this.networkCy.on('tap','edge',event=>{
      const link=links().find(item=>item.id===event.target.data('linkId'));
      if(link)this.openNetworkLinkModal(link);
    });
    $('#td-network-fit')?.addEventListener('click',()=>{
      resetZoomTarget();
      cy.animate({fit:{eles:cy.elements(),padding:48},duration:350});
      setTimeout(resetZoomTarget,370);
    });
    $('#td-network-zoom-in')?.addEventListener('click',()=>smoothZoom(zoomTarget*1.2));
    $('#td-network-zoom-out')?.addEventListener('click',()=>smoothZoom(zoomTarget/1.2));
  };



  const originalRender=reflection.render;
  reflection.render=function(){if(this.screen==='network')return TD.networkPanel();return originalRender.call(this);};
  const originalAfter=reflection.after;
  reflection.after=function(){
    if(this.screen==='network') TD.bindNetwork();
    else {
      if(TD.networkCy){TD.networkCy.destroy();TD.networkCy=null;}
      originalAfter.call(this);
    }
  };
})();
