'use strict';
/* ================= Аналитика: детерминированные алгоритмы ================= */
const pct = v => v == null ? '—' : Math.round(v * 100) + '%';
const median = a => { if (!a.length) return NaN; const s = [...a].sort((x,y)=>x-y); const m = s.length >> 1; return s.length % 2 ? s[m] : (s[m-1] + s[m]) / 2; };
const quantile = (a, q) => { const s = [...a].sort((x,y)=>x-y); if (!s.length) return NaN; const p = (s.length - 1) * q, lo = Math.floor(p), hi = Math.ceil(p); return s[lo] + (s[hi] - s[lo]) * (p - lo); };

const Analytics = {
  _c: {},
  invalidate(){ this._c = {}; },
  memo(k, f){ return (k in this._c) ? this._c[k] : (this._c[k] = f()); },

  /* ---------- метрики ---------- */
  series(mid){ return this.memo('ser|'+mid, () => Object.entries(D.s.metricValues[mid] || {}).sort((a,b) => a[0] < b[0] ? -1 : 1)); },
  /** ряд для анализа тренда: для сумм — накопительный итог за текущий год */
  trendSeries(mid){
    const m = D.node(mid); const raw = this.series(mid);
    if (m.agg !== 'sum') return raw;
    return this.memo('cum|'+mid, () => {
      const T = todayISO(); const y = T.slice(0,4); const vals = Object.fromEntries(raw.filter(([d]) => d.slice(0,4) === y));
      const first = raw.find(([d]) => d.slice(0,4) === y); if (!first) return [];
      let acc = 0; const out = []; // ежедневный накопительный итог с первой записи года
      for (let d = first[0]; d <= T; d = addDays(d, 1)) { acc += vals[d] || 0; out.push([d, acc]); }
      return out;
    });
  },
  metricCurrent(mid){
    const m = D.node(mid); const s = this.series(mid); if (!s.length) return null;
    const T = todayISO();
    if (m.agg === 'last') return s[s.length-1][1];
    if (m.agg === 'sum') { const y = T.slice(0,4); return s.filter(([d]) => d.slice(0,4) === y).reduce((a, [,v]) => a + v, 0); }
    const from = addDays(T, -7); const last = s.filter(([d]) => d > from && d <= T).map(x => x[1]);
    return last.length ? round(last.reduce((a,b)=>a+b,0) / last.length, 2) : s[s.length-1][1];
  },
  metricAggLabel(m){ return ({last:'последнее значение', avg:'среднее за 7 дней', sum:'сумма за год'})[m.agg] || ''; },

  /** Сопоставляет два соседних равных периода. Используются только фактические записи внутри окон. */
  periodComparison(days=30, end=todayISO()){
    days = Math.max(1, Math.min(365, Number(days) || 30));
    return this.memo('period|'+days+'|'+end, () => {
      const from = addDays(end, -(days - 1));
      const previousTo = addDays(from, -1);
      const previousFrom = addDays(previousTo, -(days - 1));
      const metricWindow = (m, start, finish) => {
        const rows = this.series(m.id).filter(([d]) => d >= start && d <= finish);
        if (!rows.length) return null;
        const vals = rows.map(([,v]) => Number(v)).filter(Number.isFinite);
        if (!vals.length) return null;
        const value = m.agg === 'sum' ? vals.reduce((x,y)=>x+y,0)
          : m.agg === 'avg' ? vals.reduce((x,y)=>x+y,0) / vals.length
          : vals[vals.length - 1];
        return {value: round(value, 2), count: vals.length, first: rows[0][0], last: rows[rows.length-1][0]};
      };
      const metrics = D.nodes('metric').filter(m => !m.archived).map(m => {
        const current = metricWindow(m, from, end);
        const previous = metricWindow(m, previousFrom, previousTo);
        if (!current && !previous) return null;
        const delta = current && previous ? round(current.value - previous.value, 2) : null;
        return {id:m.id, title:m.title, unit:m.unit || '', aggregation:m.agg || 'last',
          current, previous, delta,
          deltaPct: delta != null && previous.value !== 0 ? round(delta / Math.abs(previous.value) * 100, 1) : null};
      }).filter(Boolean).slice(0, 20);
      const habits = D.nodes('habit').filter(h => h.status !== 'dropped' && !h.archived).map(h => {
        const current = this.adherence(h.id, days, end);
        const previous = this.adherence(h.id, days, previousTo);
        if (!current && !previous) return null;
        return {id:h.id, title:h.title,
          current: current ? {rate:round(current.rate,3), done:round(current.done,1), expected:current.expected} : null,
          previous: previous ? {rate:round(previous.rate,3), done:round(previous.done,1), expected:previous.expected} : null,
          deltaPp: current && previous ? round((current.rate - previous.rate) * 100, 1) : null};
      }).filter(Boolean);
      const currentBalance = this.sphereBalance(days, end);
      const previousBalance = this.sphereBalance(days, previousTo);
      const currentTotal = currentBalance.reduce((sum, x) => sum + x.count, 0);
      const previousTotal = previousBalance.reduce((sum, x) => sum + x.count, 0);
      const prevById = new Map(previousBalance.map(x => [x.sphere.id, x]));
      const balance = currentBalance.map(x => {
        const p = prevById.get(x.sphere.id);
        return {id:x.sphere.id, sphere:x.sphere.title,
          current:{actual:currentTotal ? round(x.actual,3) : null, desired:round(x.desired,3), count:round(x.count,1)},
          previous:p ? {actual:previousTotal ? round(p.actual,3) : null, desired:round(p.desired,3), count:round(p.count,1)} : null,
          actualDeltaPp:currentTotal && previousTotal && p ? round((x.actual - p.actual) * 100,1) : null};
      });
      return {days, current:{from,to:end}, previous:{from:previousFrom,to:previousTo}, metrics, habits, balance};
    });
  },

  /* ---------- регулярность привычек ---------- */
  adherence(id, days=28, end=todayISO()){
    const h = D.node(id); if (!h || h.type !== 'habit') return null;
    let expected = 0, done = 0;
    const startLimit = h.start || null;
    for (let i = days - 1; i >= 0; i--) {
      const d = addDays(end, -i); if (startLimit && d < startLimit) continue;
      const c = D.check(d, id);
      if (D.isScheduled(h, d) && (h.schedule?.mode !== 'perWeek')) expected++;
      if (c?.result === 'done') done += 1; else if (c?.result === 'partial') done += 0.5;
    }
    if (h.schedule?.mode === 'perWeek') expected = Math.round(h.schedule.n * days / 7);
    if (!expected) return null;
    // серия: подряд выполненные запланированные дни (сегодня не ломает серию, если ещё не отмечено)
    let streak = 0;
    for (let i = 0; i < 400; i++) {
      const d = addDays(end, -i); if (h.schedule?.mode !== 'perWeek' && !D.isScheduled(h, d)) continue;
      const c = D.check(d, id);
      if (c?.result === 'done' || c?.result === 'partial') streak++;
      else if (i === 0) continue; else if (h.schedule?.mode === 'perWeek') { if (i > 2) break; } else break;
    }
    return {rate: clamp(done / expected, 0, 1), done, expected, streak};
  },

  /* ---------- прогресс ---------- */
  progress(id, depth=0){
    if (depth > 12) return null;
    return this.memo('pr|'+id, () => {
      const n = D.node(id); if (!n) return null;
      if (n.type === 'goal') {
        if (n.status === 'done') return {value:1, method:'Цель отмечена как достигнутая'};
        const me = D.inc(id, 'measures')[0];
        if (me && n.targetValue != null && n.startValue != null && n.targetValue !== n.startValue) {
          const m = D.node(me.source); const cur = this.metricCurrent(m.id);
          if (cur != null) return {value: clamp((cur - n.startValue) / (n.targetValue - n.startValue), 0, 1), cur, metric: m,
            method: `По метрике «${m.title}» (${this.metricAggLabel(m)}): (${round(cur,2)} − ${n.startValue}) / (${n.targetValue} − ${n.startValue})`};
        }
        const kids = D.inc(id, 'part').map(e => ({e, n: D.node(e.source)})).filter(x => x.n.status !== 'dropped');
        let sw = 0, sv = 0; const parts = [];
        for (const k of kids) { const p = this.progress(k.n.id, depth+1); if (!p) continue; const w = k.e.weight || 1; sw += w; sv += w * p.value; parts.push(`${k.n.title}: ${pct(p.value)} × вес ${w}`); }
        if (sw) return {value: sv / sw, method: 'Взвешенное среднее по составным частям (связи «часть»)', parts};
        return null;
      }
      if (n.type === 'action') return {value: n.status === 'done' ? 1 : 0, method: n.status === 'done' ? 'Действие выполнено' : 'Действие не выполнено'};
      if (n.type === 'habit') { const a = this.adherence(id); return a ? {value: a.rate, method: `Регулярность за 28 дней: ${round(a.done,1)} из ${a.expected} запланированных`} : null; }
      if (n.type === 'skill') return {value: clamp((n.level - 1) / ((n.targetLevel || 5) - 1), 0, 1), method: `Текущий уровень ${n.level} из целевого ${n.targetLevel} (шкала 1–5)`};
      if (n.type === 'sphere') {
        const gs = D.children(id).filter(x => x.type === 'goal' && x.status !== 'dropped' && x.status !== 'idea');
        const ps = gs.map(g => this.progress(g.id, depth+1)).filter(Boolean);
        return ps.length ? {value: ps.reduce((a,p)=>a+p.value,0)/ps.length, method:`Среднее по ${ps.length} целям сферы`} : null;
      }
      return null;
    });
  },

  /* ---------- влияние: personalized PageRank ---------- */
  influence(){
    return this.memo('inf', () => {
      const nodes = D.nodes().filter(n => n.status !== 'dropped');
      const idx = new Map(nodes.map((n, i) => [n.id, i])); const N = nodes.length;
      const p = new Float64Array(N); let ps = 0;
      nodes.forEach((n, i) => { if (n.type === 'goal' && (n.status === 'active' || !n.status)) { p[i] = n.importance || 3; ps += p[i]; } });
      const res = new Map(); if (!ps || !N) return {score: res, contrib: new Map(), seeds: 0};
      for (let i = 0; i < N; i++) p[i] /= ps;
      const flows = [];
      for (const e of D.edges()) {
        const a = idx.get(e.source), b = idx.get(e.target); if (a == null || b == null) continue;
        if (e.type === 'influences' && e.weight > 0) flows.push([b, a, e.weight]);
        else if (e.type === 'part') flows.push([b, a, e.weight || 1]);
        else if (e.type === 'requires') flows.push([a, b, 0.7]);
        else if (e.type === 'measures') flows.push([b, a, 0.3]);
      }
      const outW = new Float64Array(N); flows.forEach(f => outW[f[0]] += f[2]);
      const d = 0.85; let r = Float64Array.from(p);
      for (let it = 0; it < 60; it++) {
        const nr = new Float64Array(N); let dang = 0;
        for (let i = 0; i < N; i++) { nr[i] = (1 - d) * p[i]; if (!outW[i]) dang += r[i]; }
        for (const [f, t, w] of flows) nr[t] += d * r[f] * w / outW[f];
        for (let i = 0; i < N; i++) nr[i] += d * dang * p[i];
        r = nr;
      }
      const contrib = new Map();
      for (const [f, t, w] of flows) { const amt = d * r[f] * w / outW[f]; const k = nodes[t].id; if (!contrib.has(k)) contrib.set(k, []); contrib.get(k).push({from: nodes[f].id, amount: amt}); }
      let mx = 0; for (let i = 0; i < N; i++) if (r[i] > mx) mx = r[i];
      nodes.forEach((n, i) => res.set(n.id, {score: mx ? 100 * r[i] / mx : 0, raw: r[i]}));
      return {score: res, contrib, seeds: nodes.filter((n,i) => p[i] > 0).length};
    });
  },
  inf(id){ return this.influence().score.get(id)?.score ?? 0; },
  explainInfluence(id){
    const I = this.influence(); const sc = I.score.get(id); if (!sc) return 'Узел не участвует в расчёте (архив или «отказался»).';
    const n0 = D.node(id); if (n0.type === 'sphere') { const gs = D.children(id).filter(g => g.type === 'goal'); return `Сфера не получает влияние напрямую — она объединяет цели. Целей в сфере: ${gs.length}, активных: ${gs.filter(g => g.status === 'active').length}, суммарная важность активных: ${gs.filter(g => g.status === 'active').reduce((a,g)=>a+(g.importance||3),0)}.`; }
    const c = (I.contrib.get(id) || []).sort((a,b) => b.amount - a.amount); const tot = c.reduce((a,x)=>a+x.amount,0) || 1;
    const top = c.filter(x => x.amount / tot >= 0.03).slice(0, 4).map(x => `«${D.node(x.from).title}» — ${Math.round(100*x.amount/tot)}%`).join(', ');
    const n = D.node(id);
    let s = `Влияние ${Math.round(sc.score)} из 100. Считается как personalized PageRank: «значимость» стартует в активных целях пропорционально их важности и перетекает к тому, что на них работает (связи «часть», «влияет» с весом +, «требует», «измеряет»).`;
    if (n.type === 'goal' && n.status === 'active') s += ` Узел — активная цель, поэтому получает долю напрямую (важность ${n.importance}).`;
    if (top) s += ` Основные источники: ${top}.`;
    return s;
  },
  barrierPressure(id){
    const own = D.inc(id, 'influences').filter(e => e.weight < 0);
    const kids = D.children(id).flatMap(k => D.inc(k.id, 'influences').filter(e => e.weight < 0));
    const list = [...own, ...kids]; return {value: list.reduce((a, e) => a + Math.abs(e.weight) * (D.node(e.source).probability ?? 0.5), 0), list};
  },

  /* ---------- прогноз по темпу (Тейл–Сен) ---------- */
  theilSen(pts){
    const sl = [];
    for (let i = 0; i < pts.length; i++) for (let j = i+1; j < pts.length; j++) if (pts[j][0] !== pts[i][0]) sl.push((pts[j][1] - pts[i][1]) / (pts[j][0] - pts[i][0]));
    const m = median(sl); const b = median(pts.map(p => p[1] - m * p[0]));
    return {slope: m, intercept: b, lo: quantile(sl, 0.25), hi: quantile(sl, 0.75)};
  },
  forecast(id){
    return this.memo('fc|'+id, () => {
      const g = D.node(id); const T = todayISO();
      if (!g || g.type !== 'goal') return null;
      if (g.status === 'done') return {status:'done', text:'Цель достигнута'};
      const me = D.inc(id, 'measures')[0];
      if (!me || g.targetValue == null) {
        const pr = this.progress(id); return {status:'nodata', text: pr ? 'Нет целевой метрики — прогноз по темпу недоступен, показан только прогресс' : 'Нет метрики и составных частей — нечего прогнозировать'};
      }
      const m = D.node(me.source); const ser = this.trendSeries(m.id).filter(([d]) => d >= addDays(T, -42) && d <= T);
      if (ser.length < 10) return {status:'nodata', text:`Недостаточно данных: ${ser.length} точек за 6 недель, нужно не меньше 10`};
      const pts = ser.map(([d, v]) => [diffDays(T, d), v]);
      const ts = this.theilSen(pts); const cur = ts.intercept; // оценка «сейчас» по тренду
      const up = g.targetValue >= g.startValue; const left = g.targetValue - cur;
      const res = {metric: m, slope: ts.slope, cur: round(cur, 2), left: round(left, 2), pts, ts};
      if ((up && left <= 0) || (!up && left >= 0)) return {...res, status:'ok', text:'Целевое значение уже достигнуто по тренду', eta: T};
      const daysLeft = g.deadline ? diffDays(T, g.deadline) : null;
      res.need = daysLeft > 0 ? left / daysLeft : null;
      const eta = s => (s && Math.sign(s) === Math.sign(left)) ? addDays(T, Math.ceil(left / s)) : null;
      res.eta = eta(ts.slope); res.etaFast = eta(up ? ts.hi : ts.lo); res.etaSlow = eta(up ? ts.lo : ts.hi);
      if (!res.eta) return {...res, status:'bad', text: Math.abs(ts.slope * 7) < 0.01 ? 'Тренда нет: за 6 недель значение не растёт' : `Тренд не в ту сторону: ${fmtNum(ts.slope*7)} ${m.unit}/нед`};
      if (!g.deadline) return {...res, status:'ok', text:`При текущем темпе — ${fmtDateY(res.eta)}`};
      const slack = diffDays(res.eta, g.deadline);
      res.status = slack >= 0 ? 'ok' : (slack >= -Math.max(7, daysLeft * 0.15) ? 'warn' : 'bad');
      res.text = res.status === 'ok' ? `Успеваю: ожидаемо ${fmtDateY(res.eta)}, запас ${slack} дн.` : res.status === 'warn' ? `На грани: ожидаемо ${fmtDateY(res.eta)}, срок ${fmtDateY(g.deadline)}` : `Не успеваю: ожидаемо ${fmtDateY(res.eta)}, срок ${fmtDateY(g.deadline)}`;
      return res;
    });
  },

  /* ---------- баланс сфер ---------- */
  sphereBalance(days=28, end=todayISO()){
    return this.memo('bal|'+days+'|'+end, () => {
      const from = addDays(end, -days); const spheres = D.nodes('sphere');
      const cnt = new Map(spheres.map(s => [s.id, 0])); const last = new Map();
      for (const [k, c] of Object.entries(D.s.checks)) {
        const [d, id] = k.split('|'); const n = D.node(id); if (!n || n.archived) continue;
        const sp = D.sphereOf(id); if (!sp) continue;
        if (!last.has(sp.id) || last.get(sp.id) < d) if (c.result !== 'skip') last.set(sp.id, d);
        if (d > from && d <= end) cnt.set(sp.id, (cnt.get(sp.id) || 0) + (c.result === 'done' ? 1 : c.result === 'partial' ? 0.5 : 0));
      }
      const tot = [...cnt.values()].reduce((a,b)=>a+b,0) || 1; const shareTot = spheres.reduce((a,s)=>a+(s.share||0),0) || 1;
      return spheres.map(s => ({sphere: s, actual: cnt.get(s.id) / tot, desired: (s.share||0) / shareTot, count: cnt.get(s.id), last: last.get(s.id) || null}));
    });
  },

  /* ---------- диагностика ---------- */
  diagnostics(){
    return this.memo('diag', () => {
      const st = D.s.settings; const T = todayISO(); const out = [];
      const add = (sev, title, text, ids, fix) => out.push({id: title + ids.join(), sev, title, text, ids, fix});
      const goals = D.nodes('goal');
      const active = goals.filter(g => g.status === 'active');
      const servesGoal = id => { const seen = new Set(); const st2 = [id]; while (st2.length) { const x = st2.pop(); if (seen.has(x)) continue; seen.add(x); for (const e of D.out(x)) { if (e.type === 'influences' && e.weight <= 0) continue; if (e.type === 'uses' || e.type === 'requires') continue; const t = D.node(e.target); if (t.type === 'goal' || t.type === 'sphere') return true; st2.push(t.id); } } return false; };
      for (const g of active) {
        const hasWork = D.inc(g.id, 'part').some(e => ['action','habit','goal'].includes(D.node(e.source).type)) || D.inc(g.id, 'influences').some(e => e.weight > 0 && ['action','habit','skill'].includes(D.node(e.source).type));
        if (!hasWork) add('bad', `Цель без действий: «${g.title}»`, 'К активной цели не ведёт ни одно действие, привычка или подцель — непонятно, что делать дальше.', [g.id], {label:'Добавить первый шаг', act:'addStep', id:g.id});
        if (!g.criterion && !D.inc(g.id, 'measures').length) add('warn', `Нет критерия готовности: «${g.title}»`, 'Нет ни метрики, ни словесного критерия — невозможно понять, что цель достигнута.', [g.id], {label:'Открыть свойства', act:'select', id:g.id});
        if (g.deadline && g.deadline < T) add('bad', `Срок прошёл: «${g.title}»`, `Срок был ${fmtDateY(g.deadline)}, цель всё ещё активна. Перенесите срок, поставьте на паузу или откажитесь осознанно.`, [g.id], {label:'Открыть свойства', act:'select', id:g.id});
        const f = this.forecast(g.id); if (f && f.status === 'bad' && f.eta !== undefined) add('warn', `Прогноз: не успеваю — «${g.title}»`, f.text, [g.id], {label:'Подробнее', act:'select', id:g.id});
      }
      for (const n of D.nodes().filter(n => (n.type === 'action' || n.type === 'habit') && n.status !== 'done' && n.status !== 'dropped'))
        if (!servesGoal(n.id)) add('warn', `${TYPES[n.type].short} без цели: «${n.title}»`, 'Не ведёт ни к одной цели. Свяжите с целью или уберите, если не нужно.', [n.id], {label:'В архив', act:'archive', id:n.id});
      if (active.length > st.wipLimit) add('warn', `Перегруз: ${active.length} активных целей`, `Больше лимита ${st.wipLimit}. Параллельная работа над многими целями снижает шанс довести каждую. Поставьте часть на паузу.`, active.map(g => g.id), {label:'Показать цели', act:'view', id:'tree'});
      for (const r of D.nodes('resource')) {
        const used = D.inc(r.id, 'uses').filter(e => !['done','dropped','paused'].includes(D.node(e.source).status)).reduce((a, e) => a + (e.weight || 0), 0);
        if (r.capacity && used > r.capacity) add('bad', `Ресурс перегружен: «${r.title}»`, `Запланировано ${round(used,1)} ${r.unit||''} при доступных ${r.capacity}. Пересмотрите нагрузку.`, [r.id, ...D.inc(r.id,'uses').map(e=>e.source)], {label:'Открыть ресурс', act:'select', id:r.id});
      }
      const I = this.influence(); let tot = 0; const nonGoal = D.nodes().filter(n => !['goal','sphere'].includes(n.type));
      nonGoal.forEach(n => tot += I.score.get(n.id)?.raw || 0);
      for (const n of nonGoal) { const sh = 100 * (I.score.get(n.id)?.raw || 0) / (tot || 1); if (sh > st.bottleneckShare) add('warn', `Узкое место: «${n.title}»`, `На этом узле держится ${Math.round(sh)}% влияния всех действий и навыков. Если он «выпадет», пострадает много целей — продумайте запасной вариант.`, [n.id], {label:'Фокус на узле', act:'focus', id:n.id}); }
      for (const b of this.sphereBalance(28)) {
        if (b.desired > 0 && (!b.last || diffDays(b.last, T) >= st.abandonDays)) add('warn', `Сфера заброшена: «${b.sphere.title}»`, `Нет отметок ${b.last ? diffDays(b.last, T) + ' дн.' : 'ни разу'} при желаемой доле внимания ${Math.round(b.desired*100)}%.`, [b.sphere.id], {label:'Фокус на сфере', act:'focus', id:b.sphere.id});
        else if (Math.abs(b.actual - b.desired) * 100 > st.imbalancePp) add('info', `Дисбаланс: «${b.sphere.title}»`, `Фактическая доля отметок ${Math.round(b.actual*100)}% против желаемых ${Math.round(b.desired*100)}% (за 28 дней).`, [b.sphere.id], {label:'Баланс сфер', act:'view', id:'analytics'});
      }
      for (const b of D.nodes('barrier')) if (!b.countermeasure && D.out(b.id, 'influences').some(e => e.weight < 0)) add('warn', `Барьер без контрмеры: «${b.title}»`, `Мешает: ${D.out(b.id,'influences').map(e => '«' + D.node(e.target).title + '»').join(', ')}. Сформулируйте, что будете делать, когда он сработает.`, [b.id], {label:'Задать контрмеру', act:'select', id:b.id});
      for (const h of D.nodes('habit').filter(h => h.status === 'active')) { const a = this.adherence(h.id); if (a && a.rate < 0.4) add('info', `Привычка проседает: «${h.title}»`, `Регулярность ${pct(a.rate)} за 28 дней. Уменьшите планку или смените время.`, [h.id], {label:'Открыть', act:'select', id:h.id}); }
      const order = {bad:0, warn:1, info:2}; return out.sort((a,b) => order[a.sev] - order[b.sev]);
    });
  },

  /* ---------- связи метрик (Спирмен со сдвигом) ---------- */
  spearman(x, y){
    const rank = a => { const idx = a.map((v,i)=>[v,i]).sort((p,q)=>p[0]-q[0]); const r = new Array(a.length); for (let i=0;i<idx.length;){ let j=i; while (j+1<idx.length && idx[j+1][0]===idx[i][0]) j++; const rr=(i+j)/2+1; for (let k=i;k<=j;k++) r[idx[k][1]]=rr; i=j+1; } return r; };
    const rx = rank(x), ry = rank(y), n = x.length; const mx = (n+1)/2;
    let num=0, dx=0, dy=0; for (let i=0;i<n;i++){ num+=(rx[i]-mx)*(ry[i]-mx); dx+=(rx[i]-mx)**2; dy+=(ry[i]-mx)**2; }
    return dx && dy ? num / Math.sqrt(dx*dy) : 0;
  },
  correlations(days=null, end=todayISO()){
    const windowKey = days ? `${days}|${end}` : 'all';
    return this.memo('corr|'+windowKey, () => {
      const from = days ? addDays(end, -(days - 1)) : null;
      const ms = D.nodes('metric').filter(m => m.daily !== false && this.series(m.id).length >= 30);
      const res = [];
      for (const a of ms) for (const b of ms) {
        if (a.id === b.id) continue;
        for (const lag of [0,1,2]) {
          const va = D.s.metricValues[a.id], vb = D.s.metricValues[b.id]; const x = [], y = [];
          for (const d of Object.keys(va)) {
            const shifted = addDays(d, lag);
            if (days && (d < from || d > end || shifted > end)) continue;
            const v2 = vb[shifted]; if (v2 !== undefined) { x.push(va[d]); y.push(v2); }
          }
          if (x.length >= 30) res.push({a, b, lag, rho: this.spearman(x, y), n: x.length});
        }
      }
      return {metrics: ms, pairs: res};
    });
  },
  rho(aid, bid, lag=0){ return this.correlations().pairs.find(p => p.a.id === aid && p.b.id === bid && p.lag === lag); },
};
