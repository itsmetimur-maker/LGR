'use strict';
/* ================= Простые SVG-графики без библиотек ================= */
const Charts = {
  movingAvg(pts, k=7){ return pts.map((p, i) => { const w = pts.slice(Math.max(0, i-k+1), i+1); return [p[0], w.reduce((a,x)=>a+x[1],0)/w.length]; }); },
  spark(series, color='var(--accent)', w=160, h=36){
    if (series.length < 2) return `<svg width="${w}" height="${h}"></svg>`;
    const ys = series.map(p => p[1]); const mn = Math.min(...ys), mx = Math.max(...ys); const sy = v => h - 3 - (mx === mn ? 0.5 : (v - mn) / (mx - mn)) * (h - 6);
    const sx = i => 2 + i * (w - 4) / (series.length - 1);
    const d = series.map((p, i) => `${i ? 'L' : 'M'}${sx(i).toFixed(1)} ${sy(p[1]).toFixed(1)}`).join('');
    return `<svg width="${w}" height="${h}" viewBox="0 0 ${w} ${h}"><path d="${d}" fill="none" stroke="${color}" stroke-width="1.6" stroke-linejoin="round"/><circle cx="${sx(series.length-1)}" cy="${sy(ys[ys.length-1])}" r="2.5" fill="${color}"/></svg>`;
  },
  /** Линейный график по датам: основной ряд, скользящее среднее, цель, второй ряд (своя шкала справа), линия тренда */
  line({series, color='var(--accent)', avg=true, target=null, second=null, secondColor='#e8823a', trend=null, unit='', unit2='', w=760, h=260, from=null, to=null}){
    if (!series.length) return '<div class="empty">Нет данных за период</div>';
    const P = {l: 44, r: second ? 46 : 16, t: 14, b: 26}; const W = w - P.l - P.r, H = h - P.t - P.b;
    const d0 = from || series[0][0], d1 = to || series[series.length-1][0]; const span = Math.max(1, diffDays(d0, d1));
    const sx = d => P.l + diffDays(d0, d) / span * W;
    const ys = series.map(p => p[1]).concat(target != null ? [target] : []).concat(trend ? trend.map(p => p[1]) : []);
    let mn = Math.min(...ys), mx = Math.max(...ys); if (mn === mx) { mn -= 1; mx += 1; } const pad = (mx - mn) * 0.08; mn -= pad; mx += pad;
    const sy = v => P.t + H - (v - mn) / (mx - mn) * H;
    const path = (pts, f) => pts.map((p, i) => `${i ? 'L' : 'M'}${sx(p[0]).toFixed(1)} ${f(p[1]).toFixed(1)}`).join('');
    const ticks = 4; let g = '';
    for (let i = 0; i <= ticks; i++) { const v = mn + (mx - mn) * i / ticks; const y = sy(v); g += `<line x1="${P.l}" x2="${P.l+W}" y1="${y}" y2="${y}" class="chart-axis" stroke-width="1"/><text x="${P.l-6}" y="${y+4}" text-anchor="end" class="chart-lbl">${fmtNum(v)}</text>`; }
    const xt = 5; for (let i = 0; i <= xt; i++) { const d = addDays(d0, Math.round(span * i / xt)); g += `<text x="${sx(d)}" y="${h-6}" text-anchor="middle" class="chart-lbl">${fmtDate(d).replace(/ (\S{3})\S*/, ' $1')}</text>`; }
    let body = '';
    if (target != null) body += `<line x1="${P.l}" x2="${P.l+W}" y1="${sy(target)}" y2="${sy(target)}" stroke="var(--good)" stroke-dasharray="5 4" stroke-width="1.4"/><text x="${P.l+W-4}" y="${sy(target)-5}" text-anchor="end" class="chart-lbl" style="fill:var(--good)">цель ${fmtNum(target)} ${esc(unit)}</text>`;
    if (second && second.length) {
      const s2 = second.map(p => p[1]); let a = Math.min(...s2), b = Math.max(...s2); if (a === b) { a -= 1; b += 1; }
      const sy2 = v => P.t + H - (v - a) / (b - a) * H;
      body += `<path d="${path(this.movingAvg(second), sy2)}" fill="none" stroke="${secondColor}" stroke-width="2" opacity=".9"/>`;
      for (let i = 0; i <= ticks; i++) { const v = a + (b - a) * i / ticks; body += `<text x="${P.l+W+6}" y="${sy2(v)+4}" class="chart-lbl" style="fill:${secondColor}">${fmtNum(v)}</text>`; }
    }
    const dots = series.length <= 120 ? series.map(p => `<circle cx="${sx(p[0]).toFixed(1)}" cy="${sy(p[1]).toFixed(1)}" r="2.2" fill="${color}" opacity="${avg ? .45 : .9}"><title>${fmtDate(p[0])}: ${fmtNum(p[1])} ${esc(unit)}</title></circle>`).join('') : '';
    body += `<path d="${path(series, sy)}" fill="none" stroke="${color}" stroke-width="${avg ? 1 : 2}" opacity="${avg ? .35 : 1}"/>` + dots;
    if (avg && series.length > 3) body += `<path d="${path(this.movingAvg(series), sy)}" fill="none" stroke="${color}" stroke-width="2.4"/>`;
    if (trend) body += `<path d="${path(trend, sy)}" fill="none" stroke="var(--warn)" stroke-width="2" stroke-dasharray="6 4"/>`;
    return `<svg viewBox="0 0 ${w} ${h}" width="100%" style="max-width:${w}px;display:block">${g}${body}</svg>`;
  },
};
function fmtNum(v){ if (v == null || isNaN(v)) return '—'; const a = Math.abs(v); return a >= 10000 ? Math.round(v).toLocaleString('ru-RU') : a >= 100 ? String(Math.round(v)) : a >= 10 ? String(round(v,1)).replace('.', ',') : String(round(v, 2)).replace('.', ','); }
