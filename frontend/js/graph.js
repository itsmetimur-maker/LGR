'use strict';
/* ================= Визуализация графа (Cytoscape.js) ================= */
function cssVar(n){ return getComputedStyle(document.documentElement).getPropertyValue(n).trim(); }
function mix(hex, hex2, t){
  const p = h => { h = h.replace('#',''); if (h.length === 3) h = h.split('').map(c=>c+c).join(''); return [0,2,4].map(i => parseInt(h.slice(i,i+2),16)); };
  const a = p(hex), b = p(hex2); return '#' + a.map((v,i) => Math.round(v*(1-t) + b[i]*t).toString(16).padStart(2,'0')).join('');
}

const Graph = {
  cy: null, clusters: true, focusId: null, highlighted: null, linkFrom: null, lastMs: 0, ready: false,
  filters: {types: new Set(Object.keys(TYPES)), statuses: new Set(['idea','active','paused','done','']), sphere: '', tag: '', archived: false},

  init(){
    if (window.cytoscapeFcose && !this._fc) { try { cytoscape.use(cytoscapeFcose); } catch(e){} this._fc = true; }
    this.cy = cytoscape({container: $('#cy'), style: this.style(), minZoom: 0.03, maxZoom: 3, boxSelectionEnabled: true, textureOnViewport: false, hideEdgesOnViewport: false});
    const cy = this.cy;
    cy.on('tap', 'node', ev => {
      const id = ev.target.id();
      if (this.linkFrom) { const from = this.linkFrom; this.endLink(); if (from !== id) UI.linkDialog(from, id); return; }
      App.select(id);
    });
    cy.on('tap', 'edge', ev => App.selectEdge(ev.target.id()));
    cy.on('tap', ev => { if (ev.target === cy) { if (this.linkFrom) this.endLink(); else App.select(null); } });
    cy.on('dbltap', ev => { if (ev.target === cy) UI.createDialog({pos: ev.position}); });
    cy.on('cxttap', 'node', ev => UI.ctxMenu(ev.target.id(), ev.originalEvent));
    cy.on('dragfree', 'node', ev => { ev.target.forEach(n => { const x = D.node(n.id()); if (x && !n.isParent()) x.pos = {...n.position()}; }); Store.save(); });
    cy.on('mouseover', 'node', ev => { $('#cy').style.cursor = 'pointer'; });
    cy.on('mouseout', 'node', () => { $('#cy').style.cursor = ''; });
    this.ready = true;
  },

  style(){
    const text = cssVar('--text'), muted = cssVar('--muted'), border = cssVar('--border'), bg = cssVar('--bg'), acc = cssVar('--accent'), bad = cssVar('--bad'), surf = cssVar('--surface');
    this.bg = bg.startsWith('#') ? bg : '#f6f6f3';
    return [
      {selector:'node', style:{'shape':'data(shape)','width':'data(size)','height':'data(size)','background-color':'data(tint)','border-width':2,'border-color':'data(color)',
        'label':'data(label)','font-size':12,'color':text,'text-valign':'bottom','text-halign':'center','text-margin-y':4,'text-wrap':'wrap','text-max-width':130,
        'min-zoomed-font-size':4,'text-background-color':bg,'text-background-opacity':0.75,'text-background-padding':1,'text-background-shape':'roundrectangle',
        'transition-property':'opacity, border-width','transition-duration':'150ms'}},
      {selector:'node[hasProg = 1]', style:{'pie-size':'86%','pie-1-background-color':'data(color)','pie-1-background-size':'data(prog)','pie-1-background-opacity':0.55}},
      {selector:'node[type = "goal"]', style:{'font-weight':600,'border-width':2.5}},
      {selector:'node[type = "sphere"]', style:{'font-size':14,'font-weight':700,'background-opacity':0.9,'border-width':3}},
      {selector:'node[type = "barrier"]', style:{'border-color':bad}},
      {selector:'$node > node', style:{}},
      {selector:'node:parent', style:{'shape':'round-rectangle','background-color':'data(tint)','background-opacity':0.35,'border-width':1.5,'border-style':'solid','border-color':'data(color)','border-opacity':0.6,
        'text-valign':'top','text-halign':'center','text-margin-y':-6,'font-size':15,'font-weight':700,'color':'data(color)','padding':28,'text-background-opacity':0}},
      {selector:'node[status = "done"]', style:{'opacity':0.6}},
      {selector:'node[status = "idea"], node[status = "paused"]', style:{'border-style':'dashed'}},
      {selector:'node.archived', style:{'opacity':0.35,'border-style':'dotted'}},
      {selector:'edge', style:{'width':'data(w)','curve-style':'bezier','line-color':muted,'target-arrow-color':muted,'target-arrow-shape':'triangle','arrow-scale':0.8,'opacity':0.65,
        'label':'','font-size':10,'color':muted,'text-background-color':surf,'text-background-opacity':1,'text-background-padding':2}},
      {selector:'edge.part', style:{'line-color':border,'target-arrow-color':border,'target-arrow-shape':'triangle-backcurve','width':1.6,'opacity':0.9}},
      {selector:'edge.neg', style:{'line-color':bad,'target-arrow-color':bad,'line-style':'dashed','target-arrow-shape':'tee'}},
      {selector:'edge.requires', style:{'line-style':'dotted','target-arrow-shape':'chevron','width':2}},
      {selector:'edge.measures', style:{'line-style':'dashed','line-dash-pattern':[2,4],'line-color':acc,'target-arrow-color':acc,'target-arrow-shape':'circle','opacity':0.5,'width':1.3}},
      {selector:'edge.uses', style:{'line-style':'dotted','target-arrow-shape':'diamond','width':1.2,'opacity':0.5}},
      {selector:'edge.hidden-part', style:{'display':'none'}},
      {selector:'edge:selected, edge.hl', style:{'label':'data(lbl)','opacity':1,'line-color':acc,'target-arrow-color':acc,'width':3}},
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
    const sp = D.sphereOf(n.id); const color = n.type === 'sphere' ? (n.color || '#888') : (sp ? sp.color : '#8a8a90');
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
          const pos = n.pos || this.guessPos(n); cy.add({group:'nodes', data: {...d, parent: par || undefined}, position: {...pos}, classes: n.archived ? 'archived' : ''}); added++;
          if (!n.pos) n.pos = {...pos};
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
    const cy = this.cy; const f = this.filters;
    cy.batch(() => {
      cy.nodes().forEach(el => {
        const n = D.node(el.id()); if (!n) return;
        let ok = f.types.has(n.type) || (this.clusters && n.type === 'sphere');
        if (ok && n.type !== 'sphere' && !f.statuses.has(n.status || '')) ok = false;
        if (ok && f.sphere && n.type !== 'sphere') ok = D.sphereOf(n.id)?.id === f.sphere;
        if (ok && f.sphere && n.type === 'sphere' && n.id !== f.sphere) ok = false;
        if (ok && f.tag) ok = (n.tags || []).includes(f.tag) || (n.type === 'sphere' && this.clusters);
        el.toggleClass('filtered', !ok);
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
    UI.graphToolbarState?.();
  },

  layout(opts={}){
    const cy = this.cy; const n = cy.nodes().length; if (!n) return;
    if ($('#graphWrap').style.display !== 'block') { this.needsLayout = true; return; }
    const t0 = performance.now();
    const vis = cy.elements().not('.filtered');
    let l;
    if (opts.name === 'hier') {
      l = vis.layout({name:'breadthfirst', directed:false, roots: cy.nodes('[type = "sphere"]').not('.filtered'), spacingFactor: 0.9, animate: n < 300, animationDuration: 500, nodeDimensionsIncludeLabels: true});
    } else {
      const big = n > 600;
      l = vis.layout({name: window.cytoscapeFcose ? 'fcose' : 'cose', quality: big ? 'draft' : 'default', randomize: opts.randomize ?? true, animate: !big, animationDuration: 600,
        nodeRepulsion: () => big ? 4500 : 5200, idealEdgeLength: e => e.data('etype') === 'part' ? 55 : 85, edgeElasticity: () => 0.45, nestingFactor: 0.4, gravity: 0.9, gravityCompound: 1.4, gravityRangeCompound: 1.2,
        nodeSeparation: 55, packComponents: true, tile: true, numIter: big ? 1200 : 2500, fit: true, padding: 30, nodeDimensionsIncludeLabels: !big});
    }
    l.one('layoutstop', () => {
      cy.nodes().forEach(el => { if (!el.isParent()) { const x = D.node(el.id()); if (x) x.pos = {...el.position()}; } });
      Store.save(); this.layoutMs = Math.round(performance.now() - t0); this.stats();
    });
    l.run();
  },
  fit(){ this.cy.animate({fit: {eles: this.cy.elements().not('.filtered').not('.faded'), padding: 40}}, {duration: 350}); },
  center(id){ const el = this.cy.getElementById(id); if (el.nonempty()) this.cy.animate({center: {eles: el}, zoom: Math.max(this.cy.zoom(), 0.9)}, {duration: 350}); },
  selectNode(id){ if (!this.cy) return; this.cy.elements().unselect(); if (id) this.cy.getElementById(id).select(); },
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
  resize(){ if (this.cy) { this.cy.resize(); } },
};
