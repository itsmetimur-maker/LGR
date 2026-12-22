'use strict';
/* ================= Связь с локальным сервером =================
   Интерфейс работает с данными в памяти, как в прототипе. После каждого изменения
   модуль вычисляет разницу с последним сохранённым состоянием и отправляет на сервер
   только изменённое (POST /api/sync). Если страница открыта как файл (file://),
   сервер не используется и данные хранятся в браузере. */
const Server = {
  enabled: false, last: null, timer: null, busy: false, again: false, status: 'ok', error: '', lastSync: null, retryTimer: null,

  async detect(){
    if (location.protocol === 'file:') return false;
    try { const r = await fetch('api/health', {cache: 'no-store'}); this.enabled = r.ok && (await r.json()).app === 'LifeGraph'; }
    catch(e){ this.enabled = false; }
    return this.enabled;
  },
  async loadState(){
    const r = await fetch('api/state', {cache: 'no-store'}); if (!r.ok) throw new Error('Сервер не отдал данные');
    const s = await r.json(); this.last = this.index(s); return s;
  },

  /** Снимок состояния в виде «ключ → JSON-строка» для быстрого сравнения */
  index(s){
    const J = JSON.stringify; const mv = new Map();
    for (const [m, vals] of Object.entries(s.metricValues || {})) for (const [d, v] of Object.entries(vals)) mv.set(m + '|' + d, v);
    return {
      nodes: new Map(s.nodes.map(n => [n.id, J(n)])), edges: new Map(s.edges.map(e => [e.id, J(e)])),
      checks: new Map(Object.entries(s.checks || {}).map(([k, v]) => [k, J(v)])), mv,
      journal: new Map(Object.entries(s.journal || {}).map(([k, v]) => [k, J(v)])),
      discoveries: new Map((s.discoveries || []).map(x => [x.id, J(x)])),
      inbox: new Map((s.inbox || []).map(x => [x.id, J(x)])),
      thoughtBranches: new Map((s.thoughtBranches || []).map(x => [x.id, J(x)])),
      thoughtEvents: new Map((s.thoughtEvents || []).map(x => [x.id, J(x)])),
      thoughtLinks: new Map((s.thoughtLinks || []).map(x => [x.id, J(x)])),
      thoughtFields: new Map((s.thoughtFields || []).map(x => [x.id, J(x)])),
      thoughtFieldMemberships: new Map((s.thoughtFieldMemberships || []).map(x =>
        [JSON.stringify([x.thoughtId, x.fieldId]), J(x)]
      )),
      reviews: new Map(Object.entries(s.reviews || {}).map(([k, v]) => [k, J(v)])),
      settings: J(s.settings || {}), logKeys: new Set((s.log || []).map(l => l.t + '|' + l.label)),
    };
  },
  diff(prev, cur, s){
    const ops = {}; let n = 0;
    const mapDiff = (a, b) => { const up = [], del = []; for (const [k, v] of b) if (a.get(k) !== v) up.push(k); for (const k of a.keys()) if (!b.has(k)) del.push(k); n += up.length + del.length; return {up, del}; };
    const nd = mapDiff(prev.nodes, cur.nodes); const byId = new Map(s.nodes.map(x => [x.id, x]));
    if (nd.up.length || nd.del.length) ops.nodes = {upsert: nd.up.map(id => byId.get(id)), delete: nd.del};
    const ed = mapDiff(prev.edges, cur.edges); const eById = new Map(s.edges.map(x => [x.id, x]));
    if (ed.up.length || ed.del.length) ops.edges = {upsert: ed.up.map(id => eById.get(id)), delete: ed.del};
    const cd = mapDiff(prev.checks, cur.checks);
    if (cd.up.length || cd.del.length) ops.checks = {upsert: Object.fromEntries(cd.up.map(k => [k, s.checks[k]])), delete: cd.del};
    const md = mapDiff(prev.mv, cur.mv);
    if (md.up.length || md.del.length) ops.metricValues = {upsert: md.up.map(k => { const [m, d] = k.split('|'); return [m, d, cur.mv.get(k)]; }), delete: md.del.map(k => k.split('|'))};
    const jd = mapDiff(prev.journal, cur.journal);
    if (jd.up.length || jd.del.length) ops.journal = {upsert: Object.fromEntries(jd.up.map(k => [k, s.journal[k]])), delete: jd.del};
    const dd = mapDiff(prev.discoveries, cur.discoveries);
    if (dd.up.length || dd.del.length) { const byId = new Map((s.discoveries || []).map(x => [x.id, x])); ops.discoveries = {upsert: dd.up.map(id => byId.get(id)), delete: dd.del}; }
    const ib = mapDiff(prev.inbox, cur.inbox);
    if(ib.up.length || ib.del.length){const byId=new Map((s.inbox || []).map(x=>[x.id,x]));ops.inbox={upsert:ib.up.map(id=>byId.get(id)),delete:ib.del};}
    const tb = mapDiff(prev.thoughtBranches, cur.thoughtBranches);
    if(tb.up.length || tb.del.length){const byId=new Map((s.thoughtBranches || []).map(x=>[x.id,x]));ops.thoughtBranches={upsert:tb.up.map(id=>byId.get(id)),delete:tb.del};}
    const te = mapDiff(prev.thoughtEvents, cur.thoughtEvents);
    if(te.up.length || te.del.length){const byId=new Map((s.thoughtEvents || []).map(x=>[x.id,x]));ops.thoughtEvents={upsert:te.up.map(id=>byId.get(id)),delete:te.del};}
    const tl = mapDiff(prev.thoughtLinks, cur.thoughtLinks);
    if(tl.up.length || tl.del.length){const byId=new Map((s.thoughtLinks || []).map(x=>[x.id,x]));ops.thoughtLinks={upsert:tl.up.map(id=>byId.get(id)),delete:tl.del};}
    const tf = mapDiff(prev.thoughtFields, cur.thoughtFields);
    if(tf.up.length || tf.del.length){const byId=new Map((s.thoughtFields || []).map(x=>[x.id,x]));ops.thoughtFields={upsert:tf.up.map(id=>byId.get(id)),delete:tf.del};}
    const tfm = mapDiff(prev.thoughtFieldMemberships, cur.thoughtFieldMemberships);
    if(tfm.up.length || tfm.del.length){
      const byPair = new Map((s.thoughtFieldMemberships || []).map(x => [JSON.stringify([x.thoughtId, x.fieldId]), x]));
      ops.thoughtFieldMemberships = {
        upsert: tfm.up.map(key => byPair.get(key)),
        delete: tfm.del.map(key => {
          const [thoughtId, fieldId] = JSON.parse(key);
          return {thoughtId, fieldId};
        }),
      };
    }
    const rd = mapDiff(prev.reviews, cur.reviews);
    if (rd.up.length || rd.del.length) ops.reviews = {upsert: Object.fromEntries(rd.up.map(k => [k, s.reviews[k]])), delete: rd.del};
    if (prev.settings !== cur.settings) { ops.settings = s.settings; n++; }
    const newLog = (s.log || []).filter(l => !prev.logKeys.has(l.t + '|' + l.label)).reverse();
    if (newLog.length) { ops.log = newLog; n += newLog.length; }
    return n ? ops : null;
  },

  schedule(){ clearTimeout(this.timer); this.timer = setTimeout(() => this.flush(), 350); this.setStatus('pending'); },
  async flush(){
    if (!this.enabled || !this.last || Store.memoryOnly) return;
    if (this.busy) { this.again = true; return; }
    const s = Store.state; const cur = this.index(s); const ops = this.diff(this.last, cur, s);
    if (!ops) { this.setStatus('ok'); return; }
    this.busy = true; this.setStatus('saving');
    try {
      const r = await fetch('api/sync', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify(ops)});
      const j = await r.json().catch(() => ({}));
      if (r.status === 400) { await this.rejected(j.error || 'ошибка данных'); }
      else if (!r.ok) throw new Error(j.error || ('HTTP ' + r.status));
      else { this.last = cur; this.lastSync = Date.now(); this.setStatus('ok'); clearTimeout(this.retryTimer); }
    } catch(e) {
      this.setStatus('offline', e.message); clearTimeout(this.retryTimer); this.retryTimer = setTimeout(() => this.flush(), 5000);
    } finally {
      this.busy = false; if (this.again) { this.again = false; this.flush(); }
    }
  },
  /** Сервер отклонил изменения: показываем причину и возвращаемся к сохранённым данным */
  async rejected(msg){
    toast('Сервер отклонил изменение: ' + msg, 'bad');
    try { const s = await this.loadState(); Store.state = migrate(s); Store.undoStack = []; Store.redoStack = []; Store.rev++; Analytics.invalidate(); Store.emit('reset'); this.setStatus('ok'); }
    catch(e){ this.setStatus('offline', e.message); }
  },
  /** При закрытии вкладки — отправить то, что не успело уйти */
  flushOnExit(){
    if (!this.enabled || !this.last || Store.memoryOnly) return;
    const ops = this.diff(this.last, this.index(Store.state), Store.state); if (!ops) return;
    try { fetch('api/sync', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify(ops), keepalive: true}); } catch(e){}
  },
  setStatus(st, err=''){ this.status = st; this.error = err; if (typeof App !== 'undefined' && App.renderFoot) App.renderFoot(); },
  async info(){ const r = await fetch('api/info', {cache:'no-store'}); return r.json(); },
  async backup(){ const r = await fetch('api/backup', {method:'POST'}); return r.json(); },
};
window.addEventListener('pagehide', () => Server.flushOnExit());
