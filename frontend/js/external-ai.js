'use strict';
/* Shared, user-mediated exchange with a web chat. No account tokens, provider API,
   automatic network request or browser scraping. Review before copying. */
const ExternalAI = (() => {
  const providers = Object.freeze({
    chatgpt:{label:'ChatGPT',url:'https://chatgpt.com/'},
    claude:{label:'Claude',url:'https://claude.ai/'},
    gemini:{label:'Gemini',url:'https://gemini.google.com/'},
    deepseek:{label:'DeepSeek',url:'https://chat.deepseek.com/'}
  });
  const key='lgr.externalAI.provider';
  function preferred(){
    try{const p=localStorage.getItem(key);if(Object.hasOwn(providers,p))return p;}catch(e){}
    return 'chatgpt';
  }
  function remember(p){try{localStorage.setItem(key,p);}catch(e){}}
  function source(scope,provider){return 'Ответ внешнего ИИ · '+scope+' · '+provider;}
  function isSource(value,scope){return typeof value==='string' && value.startsWith('Ответ внешнего ИИ · '+(scope?scope+' · ':''));}
  function modeHtml(state){
    return '<label class="fld external-ai-mode"><span>Источник ИИ</span><select class="inp sm" id="workspaceAIMode">'+
      [['auto','Автоматически (локальный, если доступен)'],['local','Локальный ИИ'],['external','Внешний чат — без API']].map(([value,label])=>
        '<option value="'+value+'" '+(state.mode===value?'selected':'')+'>'+label+'</option>').join('')+
      '</select></label>';
  }
  function bindMode(state){const el=$('#workspaceAIMode');if(el)el.onchange=()=>{state.mode=el.value;};}
  function shouldUse(state){return state.mode==='external'||(state.mode!=='local'&&!AI.on);}
  function open({prompt,scope,accept}){
    let provider=preferred();
    UI.open('<h3 data-lg-icon="ai">Запрос во внешний ИИ</h3>'+
      '<p class="small muted">Выберите чат и проверьте текст. Запрос не отправляется автоматически. Удалите сведения, которые не хотите передавать внешнему сервису.</p>'+
      '<label class="fld"><span>Нейросеть</span><select id="externalProvider" class="inp">'+
      Object.entries(providers).map(([id,p])=>'<option value="'+id+'" '+(id===provider?'selected':'')+'>'+esc(p.label)+'</option>').join('')+
      '</select></label><label class="fld"><span>Готовый запрос (можно изменить)</span><textarea id="externalPrompt" class="inp external-ai-prompt" rows="8">'+esc(prompt)+'</textarea></label>'+
      '<div class="row wrap external-ai-actions"><button type="button" class="btn primary" id="externalCopy">Скопировать запрос</button><a class="btn" id="externalOpen" target="_blank" rel="noopener noreferrer" href="'+providers[provider].url+'">Открыть '+providers[provider].label+'</a></div>'+
      '<p class="small muted" id="externalCopyStatus" role="status">Вставьте запрос в открывшийся чат, получите ответ и перенесите его сюда.</p>'+
      '<label class="fld"><span>Ответ нейросети</span><textarea id="externalReply" class="inp" rows="5" maxlength="20000" placeholder="Вставьте полученный ответ"></textarea></label>'+
      '<label class="row small"><input type="checkbox" id="externalSaveHistory" checked> Сохранить ответ в истории как материал ИИ (не как мой вывод)</label>'+
      '<div class="small" role="alert" id="externalError"></div><div class="actions"><button class="btn" data-close>Закрыть</button><button type="button" class="btn primary" id="externalAccept">Принять ответ</button></div>');
    const select=$('#externalProvider'),p=$('#externalPrompt'),reply=$('#externalReply'),err=$('#externalError'),link=$('#externalOpen');
    select.onchange=()=>{if(!Object.hasOwn(providers,select.value))return;provider=select.value;remember(provider);link.href=providers[provider].url;link.textContent='Открыть '+providers[provider].label;};
    $('#externalCopy').onclick=async()=>{
      if(!p.value.trim()){err.textContent='Запрос пуст.';p.focus();return;}
      err.textContent='';
      let ok=false;
      try{if(navigator.clipboard?.writeText){await navigator.clipboard.writeText(p.value);ok=true;}}catch(e){}
      if(!ok){p.focus();p.select();try{ok=document.execCommand('copy');}catch(e){}}
      if(!p.isConnected)return;
      $('#externalCopyStatus').textContent=ok?'Запрос скопирован. Откройте чат и вставьте его (Ctrl+V).':'Запрос выделен. Нажмите Ctrl+C, затем откройте чат.';
    };
    $('#externalAccept').onclick=()=>{
      const text=reply.value.trim();
      if(!text){err.textContent='Вставьте ответ нейросети.';reply.focus();return;}
      if(text.length>20000){err.textContent='Ответ слишком длинный (максимум 20 000 символов).';return;}
      const name=providers[provider].label;
      const result=accept({reply:text,provider:name,source:source(scope,name),save:$('#externalSaveHistory').checked});
      if(result===false){err.textContent='Не удалось сохранить ответ. Текст оставлен в форме.';return;}
      remember(provider);
      UI.close();
    };
  }
  return {open,source,isSource,modeHtml,bindMode,shouldUse};
})();
