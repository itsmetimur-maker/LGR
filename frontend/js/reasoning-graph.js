'use strict';

/* Независимый экземпляр Cytoscape: не обращается к Graph и основной модели LifeGraph. */
const ReasoningGraph = (() => {
  let cy=null, resizeObserver=null, suppress=false;
  const palette={question:'#5278d8',hypothesis:'#9a6bd3',fact:'#398b72',observation:'#4a9ba8',argument:'#b17b3e',criterion:'#78869a',evidence:'#3d8c9c',alternative:'#b46c83',interim:'#718b50',conclusion:'#2f9e6b'};
  function saveViewport(){if(!cy||suppress)return;Reasoning.setViewport({zoom:cy.zoom(),pan:cy.pan()});}
  function destroy(){if(resizeObserver){resizeObserver.disconnect();resizeObserver=null;}if(cy){cy.destroy();cy=null;}}
  function mount(containerId){
    const el=document.getElementById(containerId);if(!el)return;
    destroy();
    const r=Reasoning.current();if(!r)return;
    cy=cytoscape({container:el,elements:[
      ...r.nodes.map(n=>({data:{id:n.id,label:n.title,type:n.type},position:{x:n.x,y:n.y},selected:n.id===Reasoning.snapshot().selectedNodeId})),
      ...r.edges.map(e=>({data:{id:e.id,source:e.source,target:e.target,label:Reasoning.EDGE_TYPES[e.type]||e.type,type:e.type}}))
    ],style:[
      {selector:'node',style:{'shape':'round-rectangle','width':190,'height':86,'background-color':ele=>palette[ele.data('type')]||'#78869a','background-opacity':0.13,'border-width':2,'border-color':ele=>palette[ele.data('type')]||'#78869a','label':'data(label)','color':'var(--text)','font-size':12,'font-family':'system-ui, sans-serif','text-wrap':'wrap','text-max-width':164,'text-valign':'center','text-halign':'center','padding':'10px','text-outline-width':0}},
      {selector:'node:selected',style:{'border-width':3,'border-color':'var(--accent)','background-opacity':0.24}},
      {selector:'edge',style:{'width':2,'line-color':'var(--muted)','target-arrow-color':'var(--muted)','target-arrow-shape':'triangle','curve-style':'bezier','label':'data(label)','font-size':10,'color':'var(--muted)','text-background-color':'var(--bg)','text-background-opacity':0.9,'text-background-padding':3}},
      {selector:'edge[type="contradicts"]',style:{'line-color':'var(--bad)','target-arrow-color':'var(--bad)','line-style':'dashed'}},
      {selector:'.faded',style:{'opacity':0.18}}
    ],layout:{name:'preset'},minZoom:0.15,maxZoom:2.5,wheelSensitivity:0.18,selectionType:'single',boxSelectionEnabled:false,autoungrabify:false});
    const vp=r.viewport||{zoom:1,pan:{x:0,y:0}};
    if(r.nodes.length){cy.zoom(vp.zoom||1);cy.pan(vp.pan||{x:0,y:0});}
    cy.on('tap','node',e=>{Reasoning.selectNode(e.target.id());});
    cy.on('tap',e=>{if(e.target===cy)Reasoning.selectNode(null);});
    cy.on('dragfree','node',e=>{const n=Reasoning.current()?.nodes.find(x=>x.id===e.target.id());if(n){Reasoning.updateNode(n.id,{x:e.target.position('x'),y:e.target.position('y')});}});
    cy.on('zoom pan',saveViewport);
    resizeObserver=typeof ResizeObserver!=='undefined'?new ResizeObserver(()=>cy&&cy.resize()):null;
    if(resizeObserver)resizeObserver.observe(el);
    if(!r.nodes.length){cy.zoom(1);cy.pan({x:80,y:70});}
  }
  function fit(){if(cy&&cy.elements().length)cy.fit(undefined,50);}
  function addNode(n){if(!cy||!n)return;cy.add({data:{id:n.id,label:n.title,type:n.type},position:{x:n.x,y:n.y}});cy.$id(n.id).select();}
  function refreshNode(n){if(!cy||!n)return;const el=cy.$id(n.id);if(el.length){el.data('label',n.title);el.data('type',n.type);}}
  function select(id){if(!cy)return;cy.nodes().unselect();if(id)cy.$id(id).select();}
  return {mount,destroy,fit,addNode,refreshNode,select,get instance(){return cy;}};
})();
