'use strict';

/* Независимый экземпляр Cytoscape: не обращается к Graph и основной модели LifeGraph. */
const ReasoningGraph = (() => {
  let cy=null, resizeObserver=null, suppress=false;
  const palette={question:'#5278d8',hypothesis:'#9a6bd3',fact:'#398b72',observation:'#4a9ba8',argument:'#b17b3e',criterion:'#78869a',evidence:'#3d8c9c',alternative:'#b46c83',interim:'#718b50',conclusion:'#2f9e6b'};
  function saveViewport(){if(!cy||suppress)return;Reasoning.setViewport({zoom:cy.zoom(),pan:cy.pan()});}
  function destroy(){if(routeFrame != null){cancelAnimationFrame(routeFrame);routeFrame=null;}if(resizeObserver){resizeObserver.disconnect();resizeObserver=null;}if(cy){cy.container().removeEventListener('wheel', fastWheelZoom, true);cy.destroy();cy=null;}}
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
  // Route on the lines through card centres and padded borders. A segment between
  // neighbouring free grid points cannot cross a box: each box also has a centre line.
  function routingGrid(nodes) {
    const boxes = nodes.map(n => {
      const {x, y} = n.position();
      const hw = n.outerWidth() / 2 + 16, hh = n.outerHeight() / 2 + 16;
      return {id:n.id(), x, y, left:x-hw, right:x+hw, top:y-hh, bottom:y+hh};
    });
    const sorted = values => [...new Set(values)].sort((a,b) => a-b);
    const xs = sorted(boxes.flatMap(b => [b.left, b.x, b.right]));
    const ys = sorted(boxes.flatMap(b => [b.top, b.y, b.bottom]));
    const width = xs.length, size = width * ys.length;
    const blocked = new Uint8Array(size);
    const cell = (x,y) => ys.indexOf(y) * width + xs.indexOf(x);
    const ports = new Map();
    for (const b of boxes) {
      const left = xs.indexOf(b.left), right = xs.indexOf(b.right);
      const top = ys.indexOf(b.top), bottom = ys.indexOf(b.bottom);
      for (let row = top+1; row < bottom; row++) {
        blocked.fill(1, row*width+left+1, row*width+right);
      }
      const exits = [[b.left,b.y],[b.right,b.y],[b.x,b.top],[b.x,b.bottom]];
      ports.set(b.id, exits.filter(([x,y]) => !boxes.some(other => other !== b &&
        Math.min(x,b.x) < other.right && Math.max(x,b.x) > other.left &&
        Math.min(y,b.y) < other.bottom && Math.max(y,b.y) > other.top
      )).map(([x,y]) => cell(x,y)));
    }
    return function route(source, target) {
      const previous = new Int32Array(size).fill(-1);
      const queue = [];
      for (const start of ports.get(source.id())) {
        if (!blocked[start]) { previous[start] = start; queue.push(start); }
      }
      const ends = new Set(ports.get(target.id()));
      for (let head = 0; head < queue.length; head++) {
        const at = queue[head], col = at % width;
        if (ends.has(at)) {
          const path = [target.position()];
          let index = at;
          while (true) {
            path.push({x:xs[index % width], y:ys[Math.floor(index / width)]});
            if (previous[index] === index) break;
            index = previous[index];
          }
          path.push(source.position());
          path.reverse();
          return path.slice(1,-1).filter((p,i) =>
            !(path[i].x === p.x && p.x === path[i+2].x) &&
            !(path[i].y === p.y && p.y === path[i+2].y));
        }
        const neighbours = [col > 0 ? at-1 : -1, col+1 < width ? at+1 : -1, at-width, at+width];
        for (const next of neighbours) {
          if (next >= 0 && next < size && !blocked[next] && previous[next] === -1) {
            previous[next] = at;
            queue.push(next);
          }
        }
      }
      return null;
    };
  }
  function routeEdges() {
    if (!cy || !cy.edges().length) return;
    const route = routingGrid(cy.nodes());
    cy.batch(() => cy.edges().forEach(edge => {
      const source = edge.source(), target = edge.target();
      const bends = route(source, target);
      if (!bends) { edge.style('visibility','hidden'); return; }
      const start = source.position(), end = target.position();
      const dx = end.x-start.x, dy = end.y-start.y, length = Math.hypot(dx,dy);
      if (!length) { edge.style('visibility','hidden'); return; }
      if (!bends.length) { edge.style({'visibility':'visible','curve-style':'straight'}); return; }
      // Cytoscape specifies bends in coordinates along and perpendicular to the edge.
      const weights = [], distances = [];
      for (const p of bends) {
        const x = p.x-start.x, y = p.y-start.y;
        weights.push((x*dx+y*dy)/(length*length));
        distances.push((y*dx-x*dy)/length);
      }
      edge.style({'visibility':'visible','curve-style':'round-segments','edge-distances':'node-position',
        'segment-weights':weights.join(' '),'segment-distances':distances.join(' '),'segment-radii':8});
    }));
  }
  let routeFrame;
  function scheduleRoutes() {
    if (routeFrame == null) routeFrame = requestAnimationFrame(() => {
      routeFrame = null;
      routeEdges();
    });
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
      {selector:'edge',style:{'width':2,'line-color':mutedColor,'target-arrow-color':mutedColor,'target-arrow-shape':'triangle','curve-style':'round-taxi','taxi-radius':16,'taxi-direction':'auto','label':'data(label)','font-size':10,'color':mutedColor,'text-background-color':bgColor,'text-background-opacity':0.9,'text-background-padding':3}},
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
    routeEdges();
    cy.on('drag','node',scheduleRoutes);
    cy.on('zoom pan',saveViewport);
    resizeObserver=typeof ResizeObserver!=='undefined'?new ResizeObserver(()=>cy&&cy.resize()):null;
    if(resizeObserver)resizeObserver.observe(el);
    if(!r.nodes.length){cy.zoom(1);cy.pan({x:80,y:70});}
  }
  function arrange() {
    const map = Reasoning.current();
    if (!cy || !map?.nodes.length) return;
    const positions = new Map();
    const connected = cy.elements().components();
    const singles = [];
    let top = 0;
    for (const component of connected) {
      const nodes = component.nodes();
      if (nodes.length === 1) {
        singles.push(nodes[0]);
        continue;
      }
      // Follow links in either direction so even cycles and shared evidence stay close.
      let roots = nodes.filter(n => n.data('type') === 'question');
      if (!roots.length) roots = nodes.filter(n => n.indegree() === 0);
      if (!roots.length) roots = nodes.slice(0, 1);
      const columns = [];
      component.bfs({roots, directed:false, visit(node, edge, previous, index, depth) {
        if (!columns[depth]) columns[depth] = [];
        columns[depth].push(node);
      }});
      const height = Math.max(...columns.map(column => column.length)) * 164;
      columns.forEach((column, depth) => {
        const startY = top + (height - (column.length - 1) * 164) / 2;
        column.forEach((node, row) => positions.set(node.id(), {x:120 + depth * 380, y:startY + row * 164}));
      });
      top += height + 80;
    }
    const width = Math.ceil(Math.sqrt(singles.length));
    singles.forEach((node, i) => positions.set(node.id(), {
      x:120 + (i % width) * 380, y:top + 82 + Math.floor(i / width) * 164
    }));
    suppress = true;
    try {
      cy.nodes().positions(node => positions.get(node.id()));
      routeEdges();
      fit();
      Reasoning.update({
        nodes:map.nodes.map(node => ({...node, ...positions.get(node.id)})),
        viewport:{zoom:cy.zoom(), pan:{...cy.pan()}}
      });
    } finally { suppress = false; }
  }
  function fit(){if(cy&&cy.elements().length)cy.fit(undefined,50);}
  function addNode(n){if(!cy||!n)return;cy.add({data:{id:n.id,label:n.title,type:n.type,color:palette[n.type]||'#78869a'},position:{x:n.x,y:n.y}});cy.$id(n.id).select();routeEdges();}
  function refreshNode(n){if(!cy||!n)return;const el=cy.$id(n.id);if(el.length){el.data('label',n.title);el.data('type',n.type);}}
  function select(id){if(!cy)return;cy.nodes().unselect();if(id)cy.$id(id).select();}
  return {mount,destroy,arrange,fit,addNode,refreshNode,select,get instance(){return cy;}};
})();
