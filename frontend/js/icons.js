'use strict';
/* Shared outline icons. Static section markers use CSS masks; life cards use inline SVG. */
const LGRIcons = (()=>{
  // Monochrome outline pictograms: semantic title matching, no emoji or external assets.
  const LIFE_ICONS={
    // Finance category pictograms (monochrome outline, shared with the rest of the interface).
    child:'<circle cx="12" cy="6" r="3"/><path d="M7 21v-4a5 5 0 0 1 10 0v4M9 13l-3 3m9-3 3 3"/>',
    parents:'<circle cx="8" cy="7" r="3"/><circle cx="17" cy="8" r="2.5"/><path d="M2 21v-3a6 6 0 0 1 12 0v3m1-5a4 4 0 0 1 7 2v3"/>',
    home:'<path d="m3 11 9-8 9 8v10H3zM9 21v-7h6v7M17 5l3 3"/>',
    building:'<path d="M3 21h18M6 21V8l6-5 6 5v13M9 11h2m2 0h2m-6 4h2m2 0h2m-5 6v-4h4v4"/>',
    power:'<path d="M13 2 5 13h6l-1 9 9-12h-6z"/>',
    medical:'<path d="M12 3v18M3 12h18"/><rect x="3" y="3" width="18" height="18" rx="4"/>',
    paw:'<ellipse cx="12" cy="16" rx="5" ry="4"/><circle cx="5" cy="9" r="2"/><circle cx="10" cy="5" r="2"/><circle cx="16" cy="5" r="2"/><circle cx="20" cy="9" r="2"/>',
    wrench:'<path d="M14 6a5 5 0 0 0-6 6L3 17a2 2 0 0 0 3 3l5-5a5 5 0 0 0 6-6l-3 3-3-3z"/>',
    book:'<path d="M4 4h6a3 3 0 0 1 3 3v14a3 3 0 0 0-3-3H4zM20 4h-4a3 3 0 0 0-3 3v14a3 3 0 0 1 3-3h4z"/>',
    phone:'<rect x="6" y="2" width="12" height="20" rx="2"/><path d="M10 5h4m-3 14h2"/>',
    tools:'<path d="m14 7 3-3 4 4-3 3M4 20l9-9m-4-7a5 5 0 0 0 6 6l-8 8a2 2 0 0 1-3-3l8-8a5 5 0 0 0-3-3Z"/>',
    cashout:'<rect x="3" y="5" width="18" height="14" rx="2"/><path d="M12 8v8m-3-3 3 3 3-3"/>',
    adjust:'<path d="M20 7v5h-5M4 17v-5h5M5 9a8 8 0 0 1 13-3l2 2M4 15l2 2a8 8 0 0 0 13-3"/>',
    health:'<path d="M20.8 4.6a5.5 5.5 0 0 0-7.8 0L12 5.7l-1.1-1.1a5.5 5.5 0 0 0-7.8 7.8l1.1 1.1L12 21l7.8-7.5 1-1.1a5.5 5.5 0 0 0 0-7.8Z"/><path d="M3 12h5l2-4 3 8 2-4h6"/>',
    work:'<rect x="3" y="7" width="18" height="14" rx="2"/><path d="M8 7V5a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2M3 12a20 20 0 0 0 18 0M12 12v3"/>',
    family:'<path d="m3 10 9-7 9 7v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2Z"/><path d="M9 21v-7h6v7"/>',
    growth:'<path d="M12 7c-3-3-6-3-10-2v14c4-1 7-1 10 2 3-3 6-3 10-2V5c-4-1-7-1-10 2Zm0 0v14"/>',
    finance:'<rect x="3" y="5" width="18" height="15" rx="2"/><path d="M3 9h18M16 13h5v4h-5a2 2 0 0 1 0-4Z"/><path d="M6 5V3h12"/>',
    social:'<circle cx="9" cy="7" r="3"/><path d="M2 21v-3a5 5 0 0 1 5-5h4a5 5 0 0 1 5 5v3M16 4a3 3 0 0 1 0 6M22 21v-3a5 5 0 0 0-4-5"/>',
    rest:'<path d="M20 3C10 3 4 7 4 14a6 6 0 0 0 6 6c7 0 11-6 10-17ZM3 21l11-11"/>',
    sport:'<path d="M6 8v8M3 10v4M18 8v8M21 10v4M6 12h12"/><rect x="5" y="6" width="4" height="12" rx="1"/><rect x="15" y="6" width="4" height="12" rx="1"/>',
    creativity:'<path d="m14 5 5 5M3 21l5-1 13-13a2.1 2.1 0 0 0-5-5L3 15v6Z"/>',
    goal:'<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="5"/><circle cx="12" cy="12" r="1"/>',
    skill:'<path d="m12 3 2.7 5.5 6.1.9-4.4 4.3 1 6.1-5.4-2.9-5.4 2.9 1-6.1-4.4-4.3 6.1-.9Z"/>',
    element:'<path d="m12 3 9 5-9 5-9-5 9-5Zm-9 5v8l9 5 9-5V8M12 13v8"/>',
    sphere:'<circle cx="12" cy="12" r="9"/><ellipse cx="12" cy="12" rx="4" ry="9"/><path d="M3 12h18"/>',
    overview:'<rect x="3" y="3" width="18" height="18" rx="2"/><path d="M3 9h18M10 9v12"/>',
    reflection:'<path d="M21 11a8 8 0 0 1-8 8h-2l-5 3 1-5a8 8 0 1 1 14-6Z"/><path d="M8 10h8M8 14h5"/>',
    development:'<path d="M3 19h18M5 15l5-5 4 3 6-7M15 6h5v5"/>',
    graph:'<circle cx="5" cy="5" r="2"/><circle cx="19" cy="5" r="2"/><circle cx="12" cy="19" r="2"/><path d="M7 5h10M6 7l5 10M18 7l-5 10"/>',
    journal:'<rect x="5" y="3" width="15" height="18" rx="2"/><path d="M3 7h4M3 12h4M3 17h4M10 8h6M10 12h6M10 16h4"/>',
    metrics:'<path d="M3 12h4l3-7 4 14 3-7h4"/>',
    analytics:'<path d="M4 3v17h17M8 16v-5M13 16V7M18 16V4"/>',
    settings:'<circle cx="12" cy="12" r="3"/><path d="m9 3-.8 2.4-2.4 1-2.2-1.1-1.7 2.9L3.8 10v3l-1.9 1.8 1.7 2.9 2.2-1.1 2.4 1L9 20h4l.8-2.4 2.4-1 2.2 1.1 1.7-2.9-1.9-1.8v-3l1.9-1.8-1.7-2.9-2.2 1.1-2.4-1L13 3Z" transform="translate(1 0)"/>',
    today:'<rect x="3" y="5" width="18" height="16" rx="2"/><path d="M7 3v4M17 3v4M3 10h18m-13 5 3 3 5-5"/>',
    events:'<path d="M6 3v18"/><circle cx="6" cy="6" r="2"/><circle cx="6" cy="12" r="2"/><circle cx="6" cy="18" r="2"/><path d="M11 6h9M11 12h7M11 18h9"/>',
    discovery:'<path d="M9 18h6M10 22h4M8 14a6 6 0 1 1 8 0c-.7.6-1 1.3-1 2H9c0-.7-.3-1.4-1-2Z"/>',
    inbox:'<path d="M4 4h16l2 11v5H2v-5L4 4Z"/><path d="M2 15h6l2 3h4l2-3h6"/>',
    orient:'<circle cx="12" cy="12" r="9"/><path d="m16 8-2 6-6 2 2-6 6-2Z"/>',
    action:'<rect x="4" y="4" width="16" height="16" rx="3"/><path d="m8 12 3 3 5-6"/>',
    habit:'<path d="M20 7v5h-5M4 17v-5h5M4 10a8 8 0 0 1 14-4l2 3M20 14a8 8 0 0 1-14 4l-2-3"/>',
    barrier:'<path d="m12 3 10 18H2L12 3Z"/><path d="M12 9v4m0 4h.01"/>',
    resource:'<rect x="3" y="7" width="18" height="13" rx="2"/><path d="M8 7V4h8v3M3 12h18M10 12v3h4v-3"/>',
    sync:'<path d="M20 4v5h-5M4 20v-5h5M4 10a8 8 0 0 1 14-4l2 3M20 14a8 8 0 0 1-14 4l-2-3"/>',
    server:'<rect x="3" y="4" width="18" height="7" rx="2"/><rect x="3" y="13" width="18" height="7" rx="2"/><path d="M7 7.5h.01M7 16.5h.01M11 7.5h6M11 16.5h6"/>',
    database:'<ellipse cx="12" cy="5" rx="8" ry="3"/><path d="M4 5v14a8 3 0 0 0 16 0V5M4 12a8 3 0 0 0 16 0"/>',
    ai:'<rect x="4" y="7" width="16" height="13" rx="3"/><path d="M12 7V3M9 3h6M2 12v4M22 12v4M8 12h.01M16 12h.01M9 16h6"/>',
    library:'<path d="M4 4h5v16H4zM10 4h5v16h-5zM16 6l4-1 3 14-4 1-3-14Z"/>',
    archive:'<rect x="3" y="4" width="18" height="5" rx="1"/><path d="M5 9v11h14V9M10 13h4"/>',
    info:'<circle cx="12" cy="12" r="9"/><path d="M12 11v6M12 7h.01"/>',
    help:'<circle cx="12" cy="12" r="9"/><path d="M9 9a3 3 0 1 1 5 2c-2 1-2 2-2 3M12 17h.01"/>',
    appearance:'<rect x="3" y="4" width="18" height="14" rx="2"/><path d="M8 22h8M12 18v4"/>',
    backup:'<path d="M12 3v11m-4-4 4 4 4-4M4 15v5h16v-5"/>',
    upload:'<path d="M12 16V5m-4 4 4-4 4 4M4 15v5h16v-5"/>',
    search:'<circle cx="10" cy="10" r="6"/><path d="m15 15 6 6"/>',
    history:'<path d="M3 12a9 9 0 1 1 2 6M3 5v7h7M12 7v5l4 2"/>',
    link:'<path d="M10 13a4 4 0 0 0 6 .5l4-4a4 4 0 0 0-5.7-5.7l-2 2M14 11a4 4 0 0 0-6-.5l-4 4a4 4 0 0 0 5.7 5.7l2-2"/>',
    edit:'<path d="m15 5 4 4M4 20l5-1L21 7a2.8 2.8 0 0 0-4-4L5 15l-1 5Z"/>',
    wand:'<path d="m3 21 3-1 13-13a2.1 2.1 0 0 0-3-3L3 17l-1 3Z M13 7l4 4M5 3v6M2 6h6M20 14v6m-3-3h6M10 2v3m-1.5-1.5h3"/>',
    rocket:'<path d="M12 16l-4-4c2-5 7-9 13-9 0 6-4 11-9 13ZM8 12H4l-2 5 7-1m3 0 1 7 5-2v-7M6 18l-3 3m5-2-2 2"/><circle cx="16" cy="8" r="2"/>',
    quick:'<path d="M12 3 4 13h7l-1 8 10-12h-8l1-6Z"/>',
    balance:'<path d="M12 3v18M6 21h12M3 7h18M6 7l-4 8h8L6 7Zm12 0-4 8h8l-4-8Z"/>',
    queue:'<path d="M4 6h16M4 12h16M4 18h16M4 6h.01"/>',
    food:'<path d="M4 3v7a3 3 0 0 0 6 0V3M7 3v18M17 3v18M17 3c3 2 3 7 0 9"/>',
    fuel:'<path d="M5 21V4a2 2 0 0 1 2-2h7a2 2 0 0 1 2 2v17M3 21h15M8 6h5v5H8zM16 7h2l3 3v7a2 2 0 0 1-4 0v-4"/>',
    construction:'<path d="M3 21h18M5 21V8l7-5 7 5v13M9 21v-7h6v7M8 10h2m4 0h2"/>',
    utilities:'<path d="M13 2 5 13h6l-1 9 9-12h-6l1-8Z"/>',
    clothing:'<path d="m8 4 4 2 4-2 5 4-3 4-2-2v11H8V10l-2 2-3-4 5-4Z"/>',
    pets:'<circle cx="7" cy="8" r="2"/><circle cx="12" cy="5" r="2"/><circle cx="17" cy="8" r="2"/><path d="M5 16c0-3 3-5 7-5s7 2 7 5c0 3-3 5-7 5s-7-2-7-5Z"/>',
    car:'<path d="m5 11 2-5h10l2 5M3 11h18l-1 8H4l-1-8ZM6 15h.01M18 15h.01M7 19v2m10-2v2"/>',
    package:'<path d="m12 3 9 5-9 5-9-5 9-5Zm-9 5v8l9 5 9-5V8M12 13v8"/>',
    gift:'<path d="M3 10h18v11H3zM2 6h20v4H2zM12 6v15M12 6H7a2.5 2.5 0 1 1 2.5-2.5C9.5 5 12 6 12 6Zm0 0h5a2.5 2.5 0 1 0-2.5-2.5C14.5 5 12 6 12 6Z"/>',
    wifi:'<path d="M2 8a16 16 0 0 1 20 0M5 12a11 11 0 0 1 14 0m-11 4a6 6 0 0 1 8 0m-4 4h.01"/>',
    services:'<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2M8 3l-2 3m10-3 2 3"/>',
    cash:'<rect x="2" y="5" width="20" height="14" rx="2"/><circle cx="12" cy="12" r="3"/><path d="M5 9h.01M19 15h.01"/>',
    wallet:'<rect x="3" y="5" width="18" height="15" rx="2"/><path d="M3 8h18M16 14h5"/>',
    tag:'<path d="M20 13 13 20 3 10V4h6l11 9Z"/><circle cx="7.5" cy="7.5" r="1"/>'

  };
  const SPHERE_ICON_RULES=[
    [/финанс|деньг|бюджет|доход|капитал|инвест|finance|money/i,'finance'],
    [/спорт|фитнес|трениров|fitness|sport/i,'sport'],
    [/здоров|самочув|сон|питан|health/i,'health'],
    [/отношен|друз|общен|социал|friends|social/i,'social'],
    [/семь|семей|дом|быт|родн|family|home/i,'family'],
    [/работ|карьер|професс|бизнес|проект|work|career/i,'work'],
    [/развит|обуч|учеб|учёб|образован|мышлен|навык|learning|growth/i,'growth'],
    [/творчеств|искусств|creative|art/i,'creativity'],
    [/отдых|досуг|хобби|восстанов|путешеств|leisure|rest/i,'rest']
  ];

  const aliases={knowledge:'growth',tree:'goal',map:'graph',metric:'metrics'};
  const key=name=>{const k=aliases[name]||name;return Object.hasOwn(LIFE_ICONS,k)?k:'element';};
  const glyph=(name,cls='lg-glyph')=>{const k=key(name);return `<svg class="${cls}" data-icon="${k}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false">${LIFE_ICONS[k]}</svg>`;};
  const node=(n,cls='lg-glyph')=>glyph(n.type==='sphere'?(SPHERE_ICON_RULES.find(([r])=>r.test(n.title||''))?.[1]||'sphere'):n.type,cls);
  // Only trusted, hard-coded artwork is used here. No user text enters CSS or SVG markup.
  const style=document.createElement('style');style.id='lg-icon-registry';
  const mask=name=>{const k=key(name);return 'url("data:image/svg+xml,'+encodeURIComponent('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="black" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round">'+LIFE_ICONS[k]+'</svg>')+'")';};
  const names=[...Object.keys(LIFE_ICONS),...Object.keys(aliases)];
  style.textContent=names.map(n=>`[data-lg-icon="${n}"]{--lg-icon-mask:${mask(n)}}`).join('\n');
  document.head.appendChild(style);
  return Object.freeze({glyph,node});
})();
