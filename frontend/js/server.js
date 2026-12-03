'use strict';
/* ================= Связь с локальным сервером =================
   Интерфейс работает с данными в памяти, как в прототипе. После каждого изменения
   модуль вычисляет разницу с последним сохранённым состоянием и отправляет на сервер
   только изменённое (POST /api/sync). Если страница открыта как файл (file://),
   сервер не используется и данные хранятся в браузере. */
const Server = {
  enabled: false, last: null, timer: null, busy: false, again: false, status: 'ok', error: '', lastSync: null, retryTimer: null,
  cloudPublishing:false, cloudIndicator:'idle', cloudMessage:'', cloudRevision:0,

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
    const rd = mapDiff(prev.reviews, cur.reviews);
    if (rd.up.length || rd.del.length) ops.reviews = {upsert: Object.fromEntries(rd.up.map(k => [k, s.reviews[k]])), delete: rd.del};
    if (prev.settings !== cur.settings) { ops.settings = s.settings; n++; }
    const newLog = (s.log || []).filter(l => !prev.logKeys.has(l.t + '|' + l.label)).reverse();
    if (newLog.length) { ops.log = newLog; n += newLog.length; }
    return n ? ops : null;
  },

  schedule(){ this.cloudRevision++; this.cloudIndicator='dirty'; this.cloudMessage='Есть изменения после последней проверки обмена.'; clearTimeout(this.timer); this.timer = setTimeout(() => this.flush(), 350); this.setStatus('pending'); },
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
  async cloudStatus(){ const r=await fetch('api/cloud-sync',{cache:'no-store'}); const j=await r.json(); if(!r.ok) throw new Error(j.error || 'HTTP '+r.status); return j; },
  async refreshCloudIndicator(){
    if(!this.enabled || Store.memoryOnly || this.cloudPublishing || this.cloudStatusBusy)return;
    this.cloudStatusBusy=true;
    const rev=this.cloudRevision;
    try{
      const c=await this.cloudStatus();
      if(this.cloudPublishing || rev!==this.cloudRevision || !c.configured || !c.linked)return;
      if(c.last?.outcome==='error'){
        this.cloudIndicator='error';this.cloudMessage=c.last.message||'Ошибка обмена; локальные данные сохранены.';
      }else if(c.automatic){
        const dirty=this.busy || this.status!=='ok' || (this.last && this.diff(this.last,this.index(Store.state),Store.state));
        this.cloudIndicator=c.busy?'busy':(dirty||c.pending)?'dirty':c.last?.outcome==='ok'?'ok':'idle';
        this.cloudMessage=(c.last?.message||'Автоматическая синхронизация')+' Доставка на другой ПК облачным клиентом не подтверждена.';
      }
      App.renderFoot();
    }catch(e){/* local status remains independent of the cloud connection */}
    finally{this.cloudStatusBusy=false;}
  },
  startCloudIndicator(){
    if(!this.enabled || Store.memoryOnly || this.cloudStatusTimer)return;
    this.refreshCloudIndicator();
    this.cloudStatusTimer=setInterval(()=>this.refreshCloudIndicator(),3000);
    window.addEventListener('focus',()=>this.refreshCloudIndicator());
  },
  async cloudPublish(){
    if(!this.enabled || !this.last || Store.memoryOnly) throw new Error('Локальное сохранение недоступно.');
    // Give an already running save a chance to finish, rather than asking for a second click.
    const original=Store.state, deadline=Date.now()+15000;
    while(this.busy && Date.now()<deadline) await new Promise(resolve=>setTimeout(resolve,100));
    if(this.busy) throw new Error('Локальное сохранение ещё не завершено. Повторите после его окончания.');
    if(Store.state!==original) throw new Error('Состояние данных изменилось во время сохранения. Проверьте записи перед отправкой.');
    await this.flush();
    if(Store.state!==original) throw new Error('Состояние данных изменилось во время сохранения. Проверьте записи перед отправкой.');
    if(this.busy || this.status !== 'ok' || this.diff(this.last,this.index(Store.state),Store.state)) throw new Error('Сначала дождитесь сохранения изменений на локальном сервере.');
    const revision=this.cloudRevision;
    const r=await fetch('api/cloud-sync/publish',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'});
    const j=await r.json(); if(!r.ok || j.ok!==true) throw new Error(j.error || 'Отправка не подтверждена.');
    return {...j, current:revision===this.cloudRevision && !this.busy && this.status==='ok' && !this.diff(this.last,this.index(Store.state),Store.state)};
  },
  async cloudConfigure(folder){ const r=await fetch('api/cloud-sync/configure',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({folder})}); const j=await r.json(); if(!r.ok) throw new Error(j.error || 'HTTP '+r.status); return j; },
  async manualStatus(){const r=await fetch('api/manual-snapshot',{cache:'no-store'});if(!r.ok)throw new Error('Состояние ручного обмена недоступно');return r.json();},
  async manualFlush(){
    if(!this.enabled||!this.last||Store.memoryOnly)throw new Error('Локальное сохранение недоступно.');
    const deadline=Date.now()+15000;
    while(this.busy&&Date.now()<deadline)await new Promise(r=>setTimeout(r,100));
    if(this.busy)throw new Error('Дождитесь завершения сохранения.');
    await this.flush();
    if(this.busy||this.status!=='ok'||this.diff(this.last,this.index(Store.state),Store.state))throw new Error('Не все изменения сохранены.');
  },
  async manualExport(password){
    await this.manualFlush();
    const r=await fetch('api/manual-snapshot/export',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({password})});
    if(!r.ok)throw new Error((await r.json()).error||'Ошибка выгрузки');
    const blob=await r.blob(),url=URL.createObjectURL(blob),a=document.createElement('a');
    a.href=url;a.download='lifegraph-'+todayISO()+'.lgrsync';document.body.appendChild(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(url),1000);
  },
  async manualImport(file,password,detach){
    await this.manualFlush();
    const encoded=btoa(String.fromCharCode(...new TextEncoder().encode(password)));
    const r=await fetch('api/manual-snapshot/import',{method:'POST',headers:{'Content-Type':'application/octet-stream','X-Snapshot-Password':encoded,'X-Snapshot-Detach':detach?'yes':'no'},body:file});
    const j=await r.json();if(!r.ok)throw new Error(j.error||'Ошибка проверки снимка');return j.pending;
  },
  async manualCancel(){const r=await fetch('api/manual-snapshot/cancel',{method:'POST'});if(!r.ok)throw new Error('Не удалось отменить импорт');},
  async backup(){ const r = await fetch('api/backup', {method:'POST'}); return r.json(); },
};
window.addEventListener('pagehide', () => Server.flushOnExit());
