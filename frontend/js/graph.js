'use strict';
/* ================= Визуализация графа (Cytoscape.js) ================= */
function cssVar(n){ return getComputedStyle(document.documentElement).getPropertyValue(n).trim(); }
function mix(hex, hex2, t){
  const p = h => { h = h.replace('#',''); if (h.length === 3) h = h.split('').map(c=>c+c).join(''); return [0,2,4].map(i => parseInt(h.slice(i,i+2),16)); };
  const a = p(hex), b = p(hex2); return '#' + a.map((v,i) => Math.round(v*(1-t) + b[i]*t).toString(16).padStart(2,'0')).join('');
}

const Graph = {
  cy: null, clusters: false, focusId: null, highlighted: null, linkFrom: null, lastMs: 0, ready: false,
  scopeMode: 'sphere', activeSphere: null, activeRoot: null, layoutMode: 'map', showCrossLinks: true, collapsed: new Set(),
  filters: {types: new Set(Object.keys(TYPES)), statuses: new Set(['idea','active','paused','done','']), sphere: '', tag: '', archived: false},

  init(){
    this.scopeMode = D.s.settings.graphScopeMode || 'sphere';
    this.activeSphere = D.s.settings.graphActiveSphere || D.nodes('sphere')[0]?.id || null;
    this.activeRoot = D.s.settings.graphActiveRoot || this.activeSphere;
    this.collapsed = new Set(D.s.settings.graphCollapsed || []);
    this.layoutMode = D.s.settings.graphLayoutMode || 'map';
    this.showCrossLinks = D.s.settings.graphCrossLinks !== false;
    if (window.cytoscapeFcose && !this._fc) { try { cytoscape.use(cytoscapeFcose); } catch(e){} this._fc = true; }
    this.cy = cytoscape({container: $('#cy'), style: this.style(), minZoom: 0.03, maxZoom: 3, boxSelectionEnabled: true, textureOnViewport: false, hideEdgesOnViewport: false});
    const cy = this.cy;
    cy.on('tap', 'node', ev => {
      const id = ev.target.id();
      if (this.linkFrom) { const from = this.linkFrom; this.endLink(); if (from !== id) UI.linkDialog(from, id); return; }
      App.select(id);
    });
    cy.on('tap', 'edge', ev => App.selectEdge(ev.target.id()));
    cy.on('dbltap', 'node', ev => this.toggleBranch(ev.target.id()));
    cy.on('tap', ev => { if (ev.target === cy) { if (this.linkFrom) this.endLink(); else App.select(null); } });
    cy.on('dbltap', ev => { if (ev.target === cy) UI.createDialog({pos: ev.position}); });
    cy.on('cxttap', 'node', ev => UI.ctxMenu(ev.target.id(), ev.originalEvent));
    cy.on('grab', 'node', ev => {
      this.draggingNode = true;
      this.reparentDrag = !!ev.originalEvent?.altKey;
      const actions = $('#graphNodeActions');
      if (actions) { actions.style.display = 'none'; actions.style.pointerEvents = 'none'; }
    });
    // Cytoscape emits free on every release, dragfree only after real movement.
    // free precedes dragfree, so preserve the Alt-at-grab flag until dragfree.
    cy.on('free', 'node', () => {
      this.draggingNode = false;
      const actions = $('#graphNodeActions');
      if (actions) actions.style.pointerEvents = 'auto';
      this.updateNodeActions();
    });
    cy.on('dragfree', 'node', ev => {
      try {
        const id = ev.target.id();
        if (this.reparentDrag) this.reparentDragged(id);
        else { this.clampDraggedNode(ev.target); this.saveLayoutPositions(); }
      } finally {
        this.reparentDrag = false;
        this.draggingNode = false;
        const actions = $('#graphNodeActions');
        if (actions) actions.style.pointerEvents = 'auto';
        this.updateNodeActions();
      }
    });
    cy.on('pan zoom', () => this.updateNodeActions());
    cy.on('position', 'node', () => this.updateNodeActions());
    cy.on('select unselect', 'node', () => this.updateNodeActions());
    cy.on('mouseover', 'node', ev => { $('#cy').style.cursor = 'pointer'; });
    cy.on('mouseout', 'node', () => { $('#cy').style.cursor = ''; });
    cy.on('mouseover mousemove', 'node', ev => Help.graphHover('node', ev.target.id(), ev.originalEvent));
    cy.on('mouseover mousemove', 'edge', ev => Help.graphHover('edge', ev.target.id(), ev.originalEvent));
    cy.on('mouseout', 'node, edge', () => Help.graphLeave());
    cy.on('grab', 'node', () => Help.graphLeave());
    cy.on('pan zoom', () => Help.graphLeave());
    this.ready = true;
  },

  style(){
    const text = cssVar('--text'), muted = cssVar('--muted'), border = cssVar('--border'), bg = cssVar('--bg'), acc = cssVar('--accent'), bad = cssVar('--bad'), surf = cssVar('--surface');
    const font=uiFontFamily(D.s.settings),scale=uiFontSize(D.s.settings.uiFontSize)/14;
    this.bg = bg.startsWith('#') ? bg : '#f6f6f3';
    return [
      {selector:'node', style:{'shape':'data(shape)','width':'data(size)','height':'data(size)','background-color':'data(tint)','border-width':2,'border-color':'data(color)',
        'label':'data(label)','font-family':font,'font-size':12*scale,'color':text,'text-valign':'bottom','text-halign':'center','text-margin-y':4,'text-wrap':'wrap','text-max-width':130*scale,
        'min-zoomed-font-size':4,'text-background-color':bg,'text-background-opacity':0.75,'text-background-padding':1,'text-background-shape':'roundrectangle',
        'transition-property':'opacity, border-width','transition-duration':'150ms'}},
      {selector:'node[hasProg = 1]', style:{'pie-size':'86%','pie-1-background-color':'data(color)','pie-1-background-size':'data(prog)','pie-1-background-opacity':0.55}},
      {selector:'node[type = "goal"]', style:{'font-weight':600,'border-width':2.5}},
      {selector:'node[type = "sphere"]', style:{'font-size':14*scale,'font-weight':700,'background-opacity':0.9,'border-width':3}},
      {selector:'node[type = "barrier"]', style:{'border-color':bad}},
      {selector:'$node > node', style:{}},
      {selector:'node:parent', style:{'shape':'round-rectangle','background-color':'data(tint)','background-opacity':0.35,'border-width':1.5,'border-style':'solid','border-color':'data(color)','border-opacity':0.6,
        'text-valign':'top','text-halign':'center','text-margin-y':-6,'font-size':15*scale,'font-weight':700,'color':'data(color)','padding':28,'text-background-opacity':0}},
      {selector:'node[status = "done"]', style:{'opacity':0.6}},
      {selector:'node[status = "idea"], node[status = "paused"]', style:{'border-style':'dashed'}},
      {selector:'node.archived', style:{'opacity':0.35,'border-style':'dotted'}},
      {selector:'node.external', style:{'border-style':'dashed','border-width':2,'opacity':0.82}},
      {selector:'edge', style:{'width':1.2,'curve-style':'unbundled-bezier','control-point-distances':34,'control-point-weights':0.5,'line-style':'dashed','line-color':muted,'line-opacity':0.32,'target-arrow-color':mix(muted,text,0.28),'target-arrow-opacity':0.82,'target-arrow-shape':'triangle','arrow-scale':0.9,
        'label':'','font-family':font,'font-size':10*scale,'color':muted,'text-background-color':surf,'text-background-opacity':1,'text-background-padding':2}},
      {selector:'edge.relates', style:{'line-style':'dotted','line-opacity':0.65,'target-arrow-shape':'vee','width':1.4}},
      {selector:'edge.part', style:{'curve-style':'round-taxi','taxi-direction':'auto','taxi-turn':'50%','taxi-radius':11,'line-style':'solid','line-color':border,'line-opacity':0.92,'target-arrow-color':mix(border,text,0.25),'target-arrow-opacity':0.95,'target-arrow-shape':'triangle-backcurve','arrow-scale':0.9,'width':2,'opacity':0.92}},
      {selector:'edge.neg', style:{'line-color':bad,'target-arrow-color':mix(bad,text,0.25),'target-arrow-opacity':0.82,'line-style':'dashed','target-arrow-shape':'tee','arrow-scale':0.9}},
      {selector:'edge.requires', style:{'line-style':'dotted','target-arrow-color':mix(muted,text,0.28),'target-arrow-opacity':0.82,'target-arrow-shape':'chevron','arrow-scale':0.9,'width':2}},
      {selector:'edge.measures', style:{'line-style':'dashed','line-dash-pattern':[2,4],'line-color':acc,'line-opacity':0.5,'target-arrow-color':mix(acc,text,0.25),'target-arrow-opacity':0.82,'target-arrow-shape':'circle','arrow-scale':0.9,'opacity':0.5,'width':1.3}},
      {selector:'edge.uses', style:{'line-style':'dotted','target-arrow-color':mix(muted,text,0.28),'target-arrow-opacity':0.82,'target-arrow-shape':'diamond','arrow-scale':0.9,'line-opacity':0.5,'width':1.2,'opacity':0.5}},
      {selector:'edge.hidden-part', style:{'display':'none'}},
      {selector:'edge:selected, edge.hl', style:{'label':'data(lbl)','opacity':1,'line-opacity':1,'target-arrow-opacity':1,'line-color':acc,'target-arrow-color':acc,'width':3}},
      {selector:'node:selected', style:{'border-width':4,'border-color':acc,'overlay-opacity':0}},
      {selector:'node.hl', style:{'border-width':5,'border-color':acc,'underlay-color':acc,'underlay-opacity':0.18,'underlay-padding':8}},
      {selector:'node.linksrc', style:{'border-width':5,'border-color':acc,'border-style':'double'}},
      {selector:'.faded', style:{'opacity':0.1,'text-opacity':0.15}},
      {selector:'node:parent.faded', style:{'opacity':0.3}},
      {selector:'.filtered', style:{'display':'none'}},
    ];
  },
  restyle(){ if (this.cy) { this.cy.style(this.style()); this.sync(); } },

  nodeData(n){
    const sp = D.sphereOf(n.id);
    const raw = n.type === 'sphere' ? n.color : sp?.color;
    const color = typeof raw === 'string' && /^#(?:[\da-f]{3}|[\da-f]{6})$/i.test(raw) ? raw : '#8a8a90';
    const inf = Analytics.inf(n.id); const pr = (n.type === 'goal' || n.type === 'habit' || n.type === 'skill') ? Analytics.progress(n.id) : null;
    const size = n.type === 'sphere' ? 70 : n.type === 'goal' ? 40 + inf * 0.36 : n.type === 'metric' || n.type === 'resource' ? 28 : 28 + inf * 0.3;
    const d = {id: n.id, label: n.title, type: n.type, shape: TYPES[n.type].shape, color, tint: mix(color, this.bg || '#ffffff', 0.78), size: Math.round(size),
      prog: pr ? Math.round(pr.value * 100) : 0, hasProg: pr ? 1 : 0, status: n.status || ''};
    const par = this.clusters && n.type !== 'sphere' && sp && !sp.archived ? sp.id : null;
    return {d, par};
  },
  edgeData(e){
    const w = e.type === 'influences' ? Math.abs(e.weight) * 3.2 + 0.8 : e.type === 'part' ? 1.6 : 1.4;
    const lbl = e.type === 'influences' ? `${EDGE_TYPES[e.type].label} ${e.weight > 0 ? '+' : ''}${e.weight}` : e.type === 'uses' ? `использует ${e.weight}` : EDGE_TYPES[e.type].label;
    return {id: e.id, source: e.source, target: e.target, w: round(w, 2), lbl, etype: e.type};
  },
  edgeClasses(e){
    const c = [e.type]; if (e.type === 'influences' && e.weight < 0) c.push('neg');
    if (this.clusters && e.type === 'part' && D.node(e.target)?.type === 'sphere') c.push('hidden-part');
    return c.join(' ');
  },

  sync(opts={}){
    if (!this.cy) return; const t0 = performance.now(); const cy = this.cy;
    const all = this.filters.archived;
    const nodes = D.nodes(null, all).sort((a,b) => (a.type === 'sphere' ? 0 : 1) - (b.type === 'sphere' ? 0 : 1));
    const want = new Set(); let added = 0;
    cy.batch(() => {
      for (const n of nodes) {
        want.add(n.id); const {d, par} = this.nodeData(n); const el = cy.getElementById(n.id);
        if (el.empty()) {
          const pos = this.positionFor(n) || this.guessPos(n); cy.add({group:'nodes', data: {...d, parent: par || undefined}, position: {...pos}, classes: n.archived ? 'archived' : ''}); added++;
        } else {
          el.data(d); if ((el.data('parent') || null) !== par) el.move({parent: par});
          el.toggleClass('archived', !!n.archived);
        }
      }
      const edges = all ? D.s.edges.filter(e => want.has(e.source) && want.has(e.target)) : D.edges();
      for (const e of edges) {
        want.add(e.id); const el = cy.getElementById(e.id); const data = this.edgeData(e);
        if (el.empty()) cy.add({group:'edges', data, classes: this.edgeClasses(e)});
        else { if (el.data('source') !== e.source || el.data('target') !== e.target) { el.remove(); cy.add({group:'edges', data, classes: this.edgeClasses(e)}); } else { el.data(data); el.classes(this.edgeClasses(e)); } }
      }
      cy.elements().forEach(el => { if (!want.has(el.id())) el.remove(); });
    });
    this.applyView();
    this.lastMs = Math.round(performance.now() - t0);
    if (opts.layout) this.layout(opts.layout === true ? {} : opts.layout);
    this.stats();
  },
  guessPos(n){
    const nb = [...D.out(n.id), ...D.inc(n.id)].map(e => e.source === n.id ? e.target : e.source).map(id => this.cy.getElementById(id)).find(x => x.nonempty() && !x.isParent());
    const ext = this.cy.extent();
    const base = nb ? nb.position() : {x: (ext.x1 + ext.x2) / 2, y: (ext.y1 + ext.y2) / 2};
    return {x: base.x + (Math.random() - 0.5) * 120, y: base.y + 60 + Math.random() * 60};
  },

  applyView(){
    const cy = this.cy, f = this.filters;
    this.applyHierarchyEdgeStyle();
    if (this.scopeMode === 'sphere' && !D.node(this.activeSphere)) this.activeSphere = D.nodes('sphere')[0]?.id || null;
    if (this.scopeMode === 'node' && !D.node(this.activeRoot)) this.scopeMode = 'sphere';
    const local = new Set(), hiddenByCollapse = new Set();
    const hideChildren = id => D.children(id).forEach(child => { if (!hiddenByCollapse.has(child.id)) { hiddenByCollapse.add(child.id); hideChildren(child.id); } });
    this.collapsed.forEach(hideChildren);
    if (this.scopeMode === 'all' || (this.scopeMode === 'sphere' && !this.activeSphere)) cy.nodes().forEach(el => { if (!hiddenByCollapse.has(el.id())) local.add(el.id()); });
    else if (this.scopeMode === 'node') {
      const root = D.node(this.activeRoot); if (root && !hiddenByCollapse.has(root.id)) local.add(root.id);
      const addDescendants = id => D.children(id).forEach(child => { if (!hiddenByCollapse.has(child.id) && !local.has(child.id)) { local.add(child.id); addDescendants(child.id); } });
      if (root) addDescendants(root.id);
    } else cy.nodes().forEach(el => { const n = D.node(el.id()); if (n && !hiddenByCollapse.has(n.id) && this.hierarchySphere(n.id)?.id === this.activeSphere) local.add(n.id); });
    const external = new Set();
    if (this.scopeMode !== 'all' && this.showCrossLinks) {
      D.edges().filter(e => e.type !== 'part' && (local.has(e.source) || local.has(e.target))).forEach(e => {
        if (!local.has(e.source)) external.add(e.source);
        if (!local.has(e.target)) external.add(e.target);
      });
    }
    cy.batch(() => {
      cy.nodes().forEach(el => {
        const n = D.node(el.id()); if (!n) return;
        let ok = (local.has(n.id) || external.has(n.id)) && (f.types.has(n.type) || n.type === 'sphere');
        if (ok && n.type !== 'sphere' && !f.statuses.has(n.status || '')) ok = false;
        if (ok && f.sphere && n.type !== 'sphere') ok = D.sphereOf(n.id)?.id === f.sphere;
        if (ok && f.sphere && n.type === 'sphere') ok = n.id === f.sphere;
        if (ok && f.tag) ok = (n.tags || []).includes(f.tag) || (n.type === 'sphere' && this.clusters);
        el.toggleClass('filtered', !ok);
        el.toggleClass('external', ok && external.has(n.id));
      });
      cy.edges().forEach(edge => {
        const source = edge.data('source'), target = edge.data('target');
        const hierarchyOutside = edge.data('etype') === 'part' && this.scopeMode === 'sphere' && (!local.has(source) || !local.has(target));
        edge.toggleClass('filtered', hierarchyOutside || cy.getElementById(source).hasClass('filtered') || cy.getElementById(target).hasClass('filtered'));
      });
      cy.elements().removeClass('faded');
      let keep = null;
      if (this.focusId) {
        const c = cy.getElementById(this.focusId);
        if (c.nonempty()) { keep = c; for (let i = 0; i < (D.s.settings.focusDepth || 1); i++) keep = keep.union(keep.neighborhood()); keep = keep.union(keep.parents()).union(c.descendants()); }
      }
      if (this.highlighted && this.highlighted.size) {
        const hl = cy.nodes().filter(n => this.highlighted.has(n.id())); keep = (keep || cy.collection()).union(hl).union(hl.neighborhood()).union(hl.parents());
      }
      cy.nodes().removeClass('hl'); if (this.highlighted) cy.nodes().filter(n => this.highlighted.has(n.id())).addClass('hl');
      if (keep) cy.elements().difference(keep).addClass('faded');
    });
    this.stats(); this.updateNodeActions();
  },

  hierarchySphere(id){
    let cur = D.node(id), seen = new Set();
    while (cur && !seen.has(cur.id)) { if (cur.type === 'sphere') return cur; seen.add(cur.id); cur = D.parent(cur.id); }
    return null;
  },
  applyHierarchyEdgeStyle(mode=this.layoutMode){
    const edges = this.cy?.edges('.part'); if (!edges?.length) return;
    if (mode === 'map') edges.style({'curve-style':'unbundled-bezier','control-point-distances':58,'control-point-weights':0.5,'taxi-radius':0});
    else edges.style({'curve-style':'round-taxi','taxi-direction':mode === 'org' ? 'vertical' : 'horizontal','taxi-turn':'50%','taxi-radius':11,'control-point-distances':0});
  },
  layout(opts={}){
    const cy = this.cy, mode = opts.name || this.layoutMode;
    const rootId = this.scopeMode === 'node' ? this.activeRoot : this.activeSphere;
    const nodes = this.scopeMode === 'all' ? cy.nodes().not('.filtered') : cy.nodes().not('.filtered').not('.external');
    if (!nodes.length) return;
    if ($('#graphWrap').style.display !== 'block') { this.needsLayout = true; return; }
    const t0 = performance.now();
    const partEdges = cy.edges('.part').filter(e => !e.source().hasClass('filtered') && !e.target().hasClass('filtered'));
    const hierarchy = nodes.union(partEdges);
    this.applyHierarchyEdgeStyle(mode);
    const root = this.scopeMode !== 'all' && rootId ? cy.getElementById(rootId) : nodes.filter(n => D.node(n.id())?.type === 'sphere');

    const finish = () => {
      this.layoutMode = mode;
      D.s.settings.graphLayoutMode = mode;
      this.positionExternalNodes(nodes);
      this.fit();
      this.saveLayoutPositions();
      this.layoutMs = Math.round(performance.now() - t0);
      this.stats();
    };

    if (mode === 'map') {
      const layout = hierarchy.layout({name: window.cytoscapeFcose ? 'fcose' : 'cose',
        quality:'default', randomize:true,
        nodeRepulsion: node => 4200 + Math.max(0, node.outerWidth() * node.outerHeight() - 1600) * 0.2,
        idealEdgeLength: edge => edge.data('etype') === 'part' ? 74 : 60,
        edgeElasticity: edge => edge.data('etype') === 'part' ? 0.35 : 0.18,
        nodeSeparation: 36, packComponents:true, tile:true, numIter:1200,
        animate:true, animationDuration:450, fit:false, padding:55, nodeDimensionsIncludeLabels:true});
      layout.one('layoutstop', finish);
      layout.run();
      return;
    }

    // Детерминированная иерархическая раскладка. В отличие от breadthfirst,
    // интервалы между узлами рассчитываются по реальным габаритам подписей.
    const visibleIds = new Set(nodes.map(n => n.id()));
    const childrenOf = id => D.children(id).filter(child => visibleIds.has(child.id));
    const nodeWidth = node => {
      const box = node.boundingBox({includeLabels:true});
      return Math.max(48, box.w || node.outerWidth() || 48);
    };
    const siblingGap = 42, rootGap = 96, rankGap = 112;
    const widths = new Map(), visiting = new Set();
    const measure = node => {
      const id = node.id();
      if (widths.has(id)) return widths.get(id);
      if (visiting.has(id)) return nodeWidth(node);
      visiting.add(id);
      const children = childrenOf(id).map(child => cy.getElementById(child.id));
      const ownWidth = nodeWidth(node);
      const childWidth = children.reduce((sum, child, index) =>
        sum + measure(child) + (index ? siblingGap : 0), 0);
      const width = Math.max(ownWidth, childWidth);
      widths.set(id, width);
      visiting.delete(id);
      return width;
    };

    let roots = this.scopeMode !== 'all' && root && root.nonempty() && visibleIds.has(root.id())
      ? [root]
      : nodes.filter(node => {
          const parent = D.parent(node.id());
          return !parent || !visibleIds.has(parent.id);
        });
    roots = roots.filter(node => !node.hasClass('external'));
    if (!roots.length) roots = nodes.filter(node => D.node(node.id())?.type === 'sphere');
    roots.forEach(measure);

    const positions = new Map();
    const place = (node, left, depth) => {
      const id = node.id(), width = widths.get(id) || nodeWidth(node);
      const children = childrenOf(id).map(child => cy.getElementById(child.id));
      const childTotal = children.reduce((sum, child, index) =>
        sum + (widths.get(child.id()) || nodeWidth(child)) + (index ? siblingGap : 0), 0);
      const ownX = left + width / 2;
      const childLeft = left + (width - childTotal) / 2;
      let cursor = childLeft;
      children.forEach(child => {
        const childWidth = widths.get(child.id()) || nodeWidth(child);
        place(child, cursor, depth + 1);
        cursor += childWidth + siblingGap;
      });
      if (!node.isParent()) {
        const y = depth * rankGap;
        positions.set(id, mode === 'tree' ? {x:y, y:ownX} : {x:ownX, y});
      }
    };
    let cursor = 0;
    roots.forEach((node, index) => {
      const width = widths.get(node.id()) || nodeWidth(node);
      place(node, cursor, 0);
      cursor += width + (index ? rootGap : 0);
    });
    cy.batch(() => positions.forEach((position, id) => {
      const node = cy.getElementById(id);
      if (node.nonempty() && !node.isParent()) node.position(position);
    }));
    finish();
  },
  depth(id){
    let d = 0, cur = D.node(id), seen = new Set();
    const rootId = this.scopeMode === 'node' ? this.activeRoot : this.activeSphere;
    while (cur && cur.id !== rootId && !seen.has(cur.id)) { seen.add(cur.id); cur = D.parent(cur.id); if (cur) d++; }
    return d;
  },
  layoutKey(){ return (this.scopeMode === 'all' ? 'all' : (this.scopeMode === 'node' ? 'node-' + (this.activeRoot || 'none') : (this.activeSphere || 'all'))) + ':' + this.layoutMode + ':v2'; },
  positionFor(n){
    const layouts = D.s.settings.graphLayouts || {};
    return layouts[this.layoutKey()]?.[n.id] || n.pos || null;
  },
  restoreLayoutPositions(){
    const cy = this.cy, positions = D.s.settings.graphLayouts?.[this.layoutKey()];
    const nodes = this.scopeMode === 'all' ? cy.nodes().not('.filtered') : cy.nodes().not('.filtered').not('.external');
    if (!positions || !nodes.length || !nodes.every(el => positions[el.id()])) return false;
    cy.batch(() => nodes.forEach(el => el.position(positions[el.id()])));
    this.positionExternalNodes(nodes);
    this.fit(); this.updateNodeActions(); return true;
  },
  saveLayoutPositions(){
    const cy = this.cy; if (!cy) return;
    D.s.settings.graphLayouts ||= {};
    const key = this.layoutKey(), positions = D.s.settings.graphLayouts[key] || {};
    const nodes = this.scopeMode === 'all' ? cy.nodes().not('.filtered') : cy.nodes().not('.filtered').not('.external');
    nodes.forEach(el => { if (!el.isParent()) positions[el.id()] = {...el.position()}; });
    D.s.settings.graphLayouts[key] = positions;
    D.s.settings.graphScopeMode = this.scopeMode;
    D.s.settings.graphActiveSphere = this.activeSphere;
    D.s.settings.graphActiveRoot = this.activeRoot;
    D.s.settings.graphCollapsed = [...this.collapsed];
    D.s.settings.graphLayoutMode = this.layoutMode;
    D.s.settings.graphCrossLinks = this.showCrossLinks;
    Store.save();
  },
  setScope(mode, rootId){
    if (mode === 'all') this.scopeMode = 'all';
    else if (mode === 'node') { const selected = D.node(rootId || App.sel?.id); if (!selected || !['sphere','goal'].includes(selected.type)) return toast('Выберите сферу или цель для перехода внутрь'); this.scopeMode = 'node'; this.activeRoot = selected.id; }
    else { this.scopeMode = 'sphere'; if (rootId) this.activeSphere = rootId; if (!this.activeSphere) this.activeSphere = D.nodes('sphere')[0]?.id || null; }
    D.s.settings.graphScopeMode = this.scopeMode; D.s.settings.graphActiveSphere = this.activeSphere; D.s.settings.graphActiveRoot = this.activeRoot;
    Store.save(); this.applyView(); if (!this.restoreLayoutPositions()) this.layout({name:this.layoutMode, randomize:false});
  },
  toggleBranch(id){
    if (this.collapsed.has(id)) this.collapsed.delete(id); else if (D.children(id).length) this.collapsed.add(id); else return;
    D.s.settings.graphCollapsed = [...this.collapsed]; Store.save(); this.applyView(); this.fit();
  },
  positionExternalNodes(localNodes){
    if (!this.cy || this.scopeMode === 'all') return;
    const cy = this.cy;
    const locals = localNodes || cy.nodes().not('.filtered').not('.external');
    if (!locals.length) return;
    const localBox = locals.boundingBox({includeLabels:true});
    const cx = (localBox.x1 + localBox.x2) / 2;
    const cyCenter = (localBox.y1 + localBox.y2) / 2;
    const halfW = Math.max(1, localBox.w / 2);
    const halfH = Math.max(1, localBox.h / 2);
    const localIds = new Set(locals.map(el => el.id()));
    const placed = [];
    const externalNodes = cy.nodes('.external').not('.filtered').toArray()
      .sort((a, b) => a.id().localeCompare(b.id()));

    externalNodes.forEach(el => {
      const anchors = [];
      D.edges().forEach(edge => {
        if (edge.type === 'part') return;
        if (edge.source === el.id() && localIds.has(edge.target)) anchors.push(cy.getElementById(edge.target));
        else if (edge.target === el.id() && localIds.has(edge.source)) anchors.push(cy.getElementById(edge.source));
      });
      if (!anchors.length) return;

      let ax = 0, ay = 0;
      anchors.forEach(node => { const p = node.position(); ax += p.x; ay += p.y; });
      ax /= anchors.length; ay /= anchors.length;
      let preferred = Math.atan2(ay - cyCenter, ax - cx);
      if (!Number.isFinite(preferred) || Math.hypot(ax - cx, ay - cyCenter) < 1) {
        const hash = [...el.id()].reduce((sum, ch) => sum + ch.charCodeAt(0), 0);
        preferred = hash % 360 * Math.PI / 180;
      }

      const box = el.boundingBox({includeLabels:true});
      const w = Math.max(32, box.w || el.outerWidth() || 32);
      const h = Math.max(32, box.h || el.outerHeight() || 32);
      let chosen = null;
      const gap = 48;
      const angleStep = Math.max(0.28, (Math.max(w, h) + 20) / (Math.max(halfW, halfH) + 100));

      // Сначала ищем свободное место рядом с направлением связи. Если сектор занят,
      // пробуем соседние углы, затем следующий внешний пояс.
      for (let ring = 0; ring < 5 && !chosen; ring++) {
        for (let attempt = 0; attempt < 72; attempt++) {
          const offset = attempt === 0 ? 0 : Math.ceil(attempt / 2) * angleStep * (attempt % 2 ? 1 : -1);
          const angle = preferred + offset;
          const dx = Math.cos(angle), dy = Math.sin(angle);
          const localSupport = Math.abs(dx) * halfW + Math.abs(dy) * halfH;
          const nodeSupport = Math.abs(dx) * w / 2 + Math.abs(dy) * h / 2;
          const distance = localSupport + nodeSupport + gap + ring * (Math.max(w, h) + 36);
          const candidate = {x: cx + dx * distance, y: cyCenter + dy * distance};
          const collision = placed.some(other =>
            Math.abs(candidate.x - other.x) < (w + other.w) / 2 + 18 &&
            Math.abs(candidate.y - other.y) < (h + other.h) / 2 + 18);
          if (!collision) { chosen = candidate; break; }
        }
      }

      if (chosen) {
        el.position(chosen);
        placed.push({x:chosen.x, y:chosen.y, w, h});
      }
    });
  },
  clampDraggedNode(node){
    if (!node || node.empty() || node.isParent()) return;
    const extent = this.cy.extent(), p = node.position(), margin = Math.max(18, node.outerWidth() / 2 + 8);
    const minX = extent.x1 + margin, maxX = extent.x2 - margin, minY = extent.y1 + margin, maxY = extent.y2 - margin;
    node.position({x: minX > maxX ? (extent.x1 + extent.x2) / 2 : Math.max(minX, Math.min(maxX, p.x)),
      y: minY > maxY ? (extent.y1 + extent.y2) / 2 : Math.max(minY, Math.min(maxY, p.y))});
  },
  reparentDragged(id){
    const node = D.node(id); if (!node || node.type === 'sphere') return this.saveLayoutPositions();
    const from = this.cy.getElementById(id).renderedPosition();
    const currentParent = D.parent(id)?.id;
    const candidates = this.cy.nodes().not('.filtered').filter(el => el.id() !== id && el.id() !== currentParent && ['goal','sphere'].includes(D.node(el.id())?.type));
    let nearest = null, distance = 76;
    candidates.forEach(el => { const p = el.renderedPosition(), d = Math.hypot(p.x - from.x, p.y - from.y); if (d < distance) { distance = d; nearest = el; } });
    if (!nearest || D.parent(id)?.id === nearest.id()) return this.saveLayoutPositions();
    const error = validateEdge(id, nearest.id(), 'part');
    if (error) { this.saveLayoutPositions(); return toast('Нельзя переместить узел: ' + error, 'bad'); }
    Ops.addEdge(id, nearest.id(), 'part');
    this.layout({name:this.layoutMode, randomize:false});
    toast('Узел перемещён в новую ветвь');
  },
  setLayout(mode){
    if (!['map','org','tree'].includes(mode)) return;
    this.layoutMode = mode; D.s.settings.graphLayoutMode = mode; Store.save();
    this.applyHierarchyEdgeStyle(mode);
    if (!this.restoreLayoutPositions()) this.layout({name:mode, randomize:false});
  },
  updateNodeActions(){
    const box = $('#graphNodeActions'); if (!box || !this.cy) return;
    if (this.draggingNode) { box.style.display = 'none'; return; }
    const selected = this.cy.nodes(':selected').first();
    if (selected.empty() || selected.hasClass('filtered')) { box.style.display = 'none'; return; }
    const n = D.node(selected.id()); if (!n) { box.style.display = 'none'; return; }
    const p = selected.renderedPosition(), wrap = $('#graphWrap');
    const childOk = ['sphere','goal'].includes(n.type);
    const hasChildren = D.children(n.id).length > 0 || this.collapsed.has(n.id);
    const parent = D.parent(n.id);
    const siblingOk = n.type === 'sphere' || (!!parent && ['sphere','goal'].includes(parent.type));
    if (!childOk && !siblingOk && !hasChildren) { box.style.display = 'none'; return; }
    box.innerHTML = (childOk ? '<button class="btn sm primary" data-act="graphAddChild" data-id="'+n.id+'" title="Ins — добавить дочерний узел">＋ Ветка</button>' : '') +
      (siblingOk ? '<button class="btn sm" data-act="graphAddSibling" data-id="'+n.id+'" title="Enter — добавить соседний узел">＋ Рядом</button>' : '') +
      (hasChildren ? '<button class="btn sm" data-act="graphToggleBranch" data-id="'+n.id+'" title="Двойной щелчок — свернуть или развернуть ветвь">'+(this.collapsed.has(n.id)?'＋ Развернуть':'− Свернуть')+'</button>' : '') +
      (n.type === 'goal' ? '<button class="btn sm" data-act="graphScope" data-v="node" data-id="'+n.id+'" title="Показать только эту цель и её ветви">Внутрь</button>' : '');
    box.style.display = 'flex';
    box.style.left = Math.max(8, Math.min(wrap.clientWidth - box.offsetWidth - 8, p.x + 16)) + 'px';
    box.style.top = Math.max(8, Math.min(wrap.clientHeight - box.offsetHeight - 8, p.y - 12)) + 'px';
  },
  fit(){ this.cy.animate({fit: {eles: this.cy.elements().not('.filtered').not('.faded'), padding: 40}}, {duration: 350}); },
  center(id){ const el = this.cy.getElementById(id); if (el.nonempty()) this.cy.animate({center: {eles: el}, zoom: Math.max(this.cy.zoom(), 0.9)}, {duration: 350}); },
  selectNode(id){ if (!this.cy) return; this.cy.elements().unselect(); if (id) this.cy.getElementById(id).select(); this.updateNodeActions(); },
  selectEdge(id){ if (!this.cy) return; this.cy.elements().unselect(); if (id) this.cy.getElementById(id).select(); this.updateNodeActions(); },
  setFocus(id){ this.focusId = id; this.applyView(); if (id) setTimeout(() => this.fit(), 30); },
  highlight(ids){ this.highlighted = ids && ids.length ? new Set(ids) : null; this.applyView(); if (ids?.length) setTimeout(() => this.cy.animate({fit:{eles: this.cy.nodes().filter(n => this.highlighted.has(n.id())), padding: 120}}, {duration: 400}), 30); },
  startLink(id){ this.linkFrom = id; this.cy.getElementById(id).addClass('linksrc'); const h = $('#linkHint'); h.style.display = 'block'; h.textContent = `Связь от «${D.node(id).title}»: щёлкните целевой узел (Esc — отмена)`; },
  endLink(){ if (this.linkFrom) this.cy.getElementById(this.linkFrom).removeClass('linksrc'); this.linkFrom = null; $('#linkHint').style.display = 'none'; },
  stats(){
    const el = $('#graphStats'); if (!el || !this.cy) return;
    const vis = this.cy.nodes().not('.filtered').length;
    el.textContent = `${vis} из ${this.cy.nodes().length} узлов · ${this.cy.edges().length} связей · синхр. ${this.lastMs} мс${this.layoutMs ? ' · раскладка ' + this.layoutMs + ' мс' : ''}`;
  },
  png(){
    const data = this.cy.png({full: true, scale: 2, bg: cssVar('--bg'), output: 'blob'});
    download(data, `lifegraph-${todayISO()}.png`);
  },
  resize(){ if (this.cy) { this.cy.resize(); this.updateNodeActions(); } },
};
