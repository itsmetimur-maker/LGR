'use strict';
// Bundled modules; preference is intentionally local to this browser.
const Modules = {
  items:new Map(),prefs:{},
  register(spec){if(this.items.has(spec.id))throw Error('Duplicate module '+spec.id);this.items.set(spec.id,Object.freeze(spec));Views[spec.id]=spec.view;},
  list(){return [...this.items.values()];},
  init(){try{const p=JSON.parse(localStorage.getItem('lgr.modules.v1')||'{}');if(p&&typeof p==='object'&&!Array.isArray(p))this.prefs=p;}catch(e){}this.renderNav();},
  available(m){return !m.serverOnly||(Store.server&&!Store.memoryOnly);},
  enabled(id){const m=this.items.get(id);return !!m&&this.available(m)&&(Object.hasOwn(this.prefs,id)?this.prefs[id]===true:m.defaultEnabled!==false);},
  toggle(id,on){if(!this.items.has(id))return;this.prefs[id]=!!on;try{localStorage.setItem('lgr.modules.v1',JSON.stringify(this.prefs));}catch(e){toast('Настройка действует только до закрытия браузера');}this.renderNav();if(!this.enabled(App.view)&&this.items.has(App.view))App.setView('overview');else App.renderView();},
  renderNav(){const el=$('#moduleItems');if(!el)return;const ms=this.list().filter(m=>this.enabled(m.id));el.hidden=!ms.length;el.innerHTML=ms.length?'<div class="module-nav-label">Модули</div>'+ms.map(m=>'<button class="nav-item '+(App.view===m.id?'active':'')+'" data-act="view" data-v="'+esc(m.id)+'" title="'+esc(I18n.t('module.'+m.id,m.label))+'"><span class="ic">'+LGRIcons.glyph(m.icon)+'</span><span class="lbl">'+esc(I18n.t('module.'+m.id,m.label))+'</span></button>').join(''):'';},
  settingsHtml(){return '<div class="card"><h3 data-lg-icon="settings">Функциональные модули</h3><div class="small muted">Отключение скрывает модуль на этом устройстве. Данные не удаляются.</div>'+this.list().map(m=>'<div class="module-setting"><span>'+LGRIcons.glyph(m.icon)+'</span><div><b>'+esc(m.label)+'</b><div class="muted small">'+esc(m.description)+'</div></div><label class="chk"><input type="checkbox" data-module-toggle="'+esc(m.id)+'" aria-label="Включить '+esc(m.label)+'" '+(this.enabled(m.id)?'checked':'')+' '+(!this.available(m)?'disabled':'')+'></label></div>').join('')+'</div>'+this.list().filter(m=>this.enabled(m.id)&&typeof m.settingsHtml==='function').map(m=>m.settingsHtml()).join('');},
  async search(query){const parts=await Promise.allSettled(this.list().filter(m=>this.enabled(m.id)&&m.search).map(m=>m.search(query)));return parts.flatMap(p=>p.status==='fulfilled'?p.value:[]);}
};
document.addEventListener('change',e=>{const el=e.target.closest('[data-module-toggle]');if(el)Modules.toggle(el.dataset.moduleToggle,el.checked);});
