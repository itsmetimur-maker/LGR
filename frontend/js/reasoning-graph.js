'use strict';

/* Независимый экземпляр Cytoscape: не обращается к Graph и основной модели LifeGraph. */
const ReasoningGraph = (() => {
  let cy=null, resizeObserver=null, suppress=false;
  const palette={question:'#5278d8',hypothesis:'#9a6bd3',fact:'#398b72',observation:'#4a9ba8',argument:'#b17b3e',criterion:'#78869a',evidence:'#3d8c9c',alternative:'#b46c83',interim:'#718b50',conclusion:'#2f9e6b'};
  function saveViewport(){if(!cy||suppress)return;Reasoning.setViewport({zoom:cy.zoom(),pan:cy.pan()});}
  function destroy(){if(resizeObserver){resizeObserver.disconnect();resizeObserver=null;}if(cy){cy.container().removeEventListener('wheel', fastWheelZoom, true);cy.destroy();cy=null;}}
  function fastWheelZoom(event) {
    if (!cy || !event.ctrlKey || !event.deltaY) return;
    event.preventDefault();
    event.stopImmediatePropagation();
    const container = event.currentTarget;
    const unit = event.deltaMode === 1 ? 32 : event.deltaMode === 2 ? container.clientHeight : 1;
    const steps = Math.max(-3, Math.min(3, event.deltaY * unit / 100));
    const level = Math.max(cy.minZoom(), Math.min(cy.maxZoom(), cy.zoom() * 1.35 ** -steps));
    const rect = container.getBoundingClientRect();
    cy.zoom({level, renderedPosition:{x:event.clientX - rect.left, y:event.clientY - rect.top}});
  }
  function mount(containerId){
    const el=document.getElementById(containerId);if(!el)return;
    const cs=getComputedStyle(document.documentElement), textColor=cs.getPropertyValue('--text').trim()||'#1d1d1f', mutedColor=cs.getPropertyValue('--muted').trim()||'#6c6c70', bgColor=cs.getPropertyValue('--bg').trim()||'#f6f6f3', accentColor=cs.getPropertyValue('--accent').trim()||'#3b6ef5', badColor=cs.getPropertyValue('--bad').trim()||'#d6455d';
    destroy();
    const r=Reasoning.current();if(!r)return;
    // Register before Cytoscape's capture listener so Ctrl+wheel is handled once.
    el.addEventListener('wheel', fastWheelZoom, {capture:true, passive:false});
    cy=cytoscape({container:el,elements:[
      ...r.nodes.map(n=>({data:{id:n.id,label:n.title,type:n.type,color:palette[n.type]||'#78869a'},position:{x:n.x,y:n.y},selected:n.id===Reasoning.snapshot().selectedNodeId})),
      ...r.edges.map(e=>({data:{id:e.id,source:e.source,target:e.target,label:Reasoning.EDGE_TYPES[e.type]||e.type,type:e.type}}))
    ],style:[
      {selector:'node',style:{'shape':'round-rectangle','width':190,'height':86,'background-color':'data(color)','background-opacity':0.13,'border-width':2,'border-color':'data(color)','label':'data(label)','color':textColor,'font-size':12,'font-family':'system-ui, sans-serif','text-wrap':'wrap','text-max-width':164,'text-valign':'center','text-halign':'center','padding':'10px','text-outline-width':0}},
      {selector:'node:selected',style:{'border-width':3,'border-color':accentColor,'background-opacity':0.24}},
      {selector:'edge',style:{'width':2,'line-color':mutedColor,'target-arrow-color':mutedColor,'target-arrow-shape':'triangle','curve-style':'bezier','label':'data(label)','font-size':10,'color':mutedColor,'text-background-color':bgColor,'text-background-opacity':0.9,'text-background-padding':3}},
      {selector:'edge[type="contradicts"]',style:{'line-color':badColor,'target-arrow-color':badColor,'line-style':'dashed'}},
      {selector:'.faded',style:{'opacity':0.18}}
    ],layout:{name:'preset'},minZoom:0.15,maxZoom:2.5,wheelSensitivity:0.18,selectionType:'single',boxSelectionEnabled:false,autoungrabify:false});
    const vp=r.viewport||{zoom:1,pan:{x:0,y:0}};
    if(r.nodes.length){cy.zoom(vp.zoom||1);cy.pan(vp.pan||{x:0,y:0});}
    const selectedId=Reasoning.snapshot().selectedNodeId;if(selectedId&&cy.$id(selectedId).length)cy.$id(selectedId).select();
    const pickButton = document.getElementById('reasoningPickEdge');
    const hint = document.getElementById('reasoningPickHint');
    let picking = false, source = null;
    function setPicking(active){
      picking = active;
      source = null;
      pickButton.setAttribute('aria-pressed', String(active));
      pickButton.textContent = active ? 'Отмена' : 'Связать мышью';
      hint.textContent = active ? 'Выберите начало стрелки' : '';
      cy.nodes().unselect();
      const selected = Reasoning.snapshot().selectedNodeId;
      if(!active && selected) cy.$id(selected).select();
    }
    pickButton.disabled = r.nodes.length < 2;
    pickButton.onclick = () => setPicking(!picking);
    cy.on('tap','node',e=>{
      const id = e.target.id();
      if(!picking){
        Reasoning.selectNode(id);
        App.renderView();
        return;
      }
      if(!source){
        source = id;
        e.target.select();
        hint.textContent = 'Выберите конец стрелки';
        return;
      }
      if(source === id){
        hint.textContent = 'Выберите другую карточку для конца стрелки';
        e.target.select();
        return;
      }
      const from = source;
      setPicking(false);
      ReasoningView.addEdgeDialog(from, id);
    });
    cy.on('tap',e=>{if(e.target===cy && !picking){Reasoning.selectNode(null);App.renderView();}});
    cy.on('dragfree','node',e=>{const n=Reasoning.current()?.nodes.find(x=>x.id===e.target.id());if(n){Reasoning.updateNode(n.id,{x:e.target.position('x'),y:e.target.position('y')});}});
    cy.on('zoom pan',saveViewport);
    resizeObserver=typeof ResizeObserver!=='undefined'?new ResizeObserver(()=>cy&&cy.resize()):null;
    if(resizeObserver)resizeObserver.observe(el);
    if(!r.nodes.length){cy.zoom(1);cy.pan({x:80,y:70});}
  }
  function fit(){if(cy&&cy.elements().length)cy.fit(undefined,50);}
  function addNode(n){if(!cy||!n)return;cy.add({data:{id:n.id,label:n.title,type:n.type,color:palette[n.type]||'#78869a'},position:{x:n.x,y:n.y}});cy.$id(n.id).select();}
  function refreshNode(n){if(!cy||!n)return;const el=cy.$id(n.id);if(el.length){el.data('label',n.title);el.data('type',n.type);}}
  function select(id){if(!cy)return;cy.nodes().unselect();if(id)cy.$id(id).select();}
  return {mount,destroy,fit,addNode,refreshNode,select,get instance(){return cy;}};
})();
