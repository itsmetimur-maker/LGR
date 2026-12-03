'use strict';
/* Finance is deliberately separate from Store/graph undo/AI prompt context. */
const Finance = (() => {
  const KIND={expense:'Расход',income:'Доход',transfer:'Перевод'};
  const integer=x=>BigInt(x||0);
  const money=(c,sign=false)=>{const n=integer(c),a=n<0n?-n:n;return (n<0n?'−':sign&&n>0n?'+':'')+(a/100n).toLocaleString('ru-RU')+','+String(a%100n).padStart(2,'0')+' ₽';};
  const decimal=c=>{const n=integer(c),a=n<0n?-n:n;return (n<0n?'-':'')+String(a/100n)+'.'+String(a%100n).padStart(2,'0');};
  function cents(value,opening=false){
    const s=String(value).trim().replace(/[\s\u00a0\u202f]/g,'').replace(',','.');
    if(!/^-?\d+(?:\.\d{1,2})?$/.test(s)||(!opening&&s.startsWith('-')))throw Error('Введите сумму с точностью до двух знаков после запятой.');
    const negative=s.startsWith('-'),[whole,part='']=s.replace(/^-/,'').split('.');
    let n=BigInt(whole)*100n+BigInt(part.padEnd(2,'0'));if(negative)n=-n;
    if(n>1000000000000n||n< -1000000000000n||(!opening&&n<=0n))throw Error('Сумма вне допустимого диапазона.');
    return Number(n);
  }
  const id=()=>globalThis.crypto?.randomUUID?.()||uid('fin');
  const empty=()=>({accounts:[],categories:[],operations:[]});
  const get=(rows,key)=>rows.find(x=>x.id===key);
  const sum=(rows)=>rows.reduce((n,x)=>n+integer(x.amount),0n);
  const options=(rows,selected,placeholder='Выберите')=>'<option value="">'+esc(placeholder)+'</option>'+rows.map(x=>'<option value="'+esc(x.id)+'" '+(x.id===selected?'selected':'')+'>'+esc(x.name||x.title)+(x.archived?' · архив':'')+'</option>').join('');
  const api=async(path='',payload)=>{
    const res=await fetch('api/modules/finance'+path,payload===undefined?{cache:'no-store'}:{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});
    const data=await res.json().catch(()=>({}));if(!res.ok)throw Error(data.error||data.detail||('HTTP '+res.status));return data;
  };
  const F={
    data:empty(),loaded:false,busy:null,error:'',month:todayISO().slice(0,7),account:'',kind:'',category:'',query:'',
    view:{title:'Учёт финансов',toolbar(){return '<div class="row wrap"><button class="btn sm" data-fin="reload">Обновить</button><button class="btn sm" data-fin="csv">Операции CSV</button><button class="btn sm" data-fin="json">Финансы JSON</button></div>';},render(){return F.render();},after(){F.bind();}},
    async load(){
      if(this.busy)return this.busy;
      this.busy=api().then(data=>{this.data=data;this.loaded=true;this.error='';return true;}).catch(e=>{this.error=e.message;return false;}).finally(()=>{this.busy=null;if(App.view==='finance')App.renderView();});
      return this.busy;
    },
    balance(key){
      let total=integer(get(this.data.accounts,key)?.opening);
      for(const x of this.data.operations){const n=integer(x.amount);if(x.account_id===key)total+=x.kind==='income'?n:-n;if(x.kind==='transfer'&&x.target_id===key)total+=n;}
      return total;
    },
    accountName(key){return get(this.data.accounts,key)?.name||'—';},
    categoryName(key){return get(this.data.categories,key)?.name||'—';},
    title(x){return x.kind==='transfer'?this.accountName(x.account_id)+' → '+this.accountName(x.target_id):this.categoryName(x.category_id);},
    monthRows(){return this.data.operations.filter(x=>x.date.startsWith(this.month+'-'));},
    filtered(){const q=norm(this.query);return this.monthRows().filter(x=>(!this.kind||x.kind===this.kind)&&(!this.account||x.account_id===this.account||x.target_id===this.account)&&(!this.category||x.category_id===this.category)&&(!q||norm([this.title(x),x.note,KIND[x.kind],x.date,decimal(x.amount),this.accountName(x.account_id),D.node(x.node_id)?.title].join(' ')).includes(q))).sort((a,b)=>b.date.localeCompare(a.date)||b.id.localeCompare(a.id));},
    rows(){return this.filtered().map(x=>'<button type="button" class="fin-op" data-fin="operation" data-id="'+esc(x.id)+'"><time>'+esc(x.date.slice(8)+'.'+x.date.slice(5,7))+'</time><span class="fin-op-name"><b>'+esc(this.title(x))+'</b><small>'+esc(x.kind==='transfer'?'Перевод':this.accountName(x.account_id))+(x.note?' · '+esc(x.note):'')+(x.node_id?' · '+esc(D.node(x.node_id)?.title||'Связанный элемент'):'')+'</small></span><strong class="'+(x.kind==='income'?'fin-positive':x.kind==='expense'?'fin-negative':'')+'">'+esc(x.kind==='transfer'?money(x.amount):money(x.kind==='expense'?-integer(x.amount):integer(x.amount),true))+'</strong>'+LGRIcons.glyph('edit','lg-glyph lg-glyph-small')+'</button>').join('')||'<div class="empty">Нет операций за выбранный период</div>';},
    render(){
      if(!Store.server||Store.memoryOnly)return '<div class="empty">Финансовый модуль доступен только в режиме локального сервера.</div>';
      if(!this.loaded)return '<div class="card"><p>'+esc(this.error||'Загрузка финансов…')+'</p><button class="btn" data-fin="reload">Повторить</button></div>';
      const a=this.data.accounts,c=this.data.categories,rows=this.monthRows();
      const income=sum(rows.filter(x=>x.kind==='income')),expenses=sum(rows.filter(x=>x.kind==='expense'));
      const total=a.reduce((n,x)=>n+this.balance(x.id),0n);
      const expBy=c.filter(x=>x.kind==='expense').map(cat=>({cat,amount:sum(rows.filter(x=>x.kind==='expense'&&x.category_id===cat.id))})).filter(x=>x.amount>0n).sort((a,b)=>a.amount>b.amount?-1:a.amount<b.amount?1:0);
      const accountRows=a.map(x=>'<button type="button" class="fin-account" data-fin="account" data-id="'+esc(x.id)+'"><span>'+esc(x.name)+(x.archived?' <small class="muted">· архив</small>':'')+'</span><b>'+money(this.balance(x.id))+'</b></button>').join('')||'<div class="empty">Добавьте первый счёт с начальным остатком.</div>';
      const categoryRows=['expense','income'].map(k=>'<div class="section-title">'+KIND[k]+'ы</div>'+c.filter(x=>x.kind===k).map(x=>'<button class="btn sm '+(x.archived?'ghost muted':'')+'" data-fin="category" data-id="'+esc(x.id)+'">'+esc(x.name)+(x.archived?' · архив':'')+'</button>').join(' ')).join('');
      return '<div class="fin-workspace">'+(this.error?'<div class="card fin-negative">'+esc(this.error)+' · <button class="btn sm" data-fin="reload">Повторить</button></div>':'')+
        '<div class="card fin-summary"><div class="row wrap"><h3 data-lg-icon="finance" style="flex:1;margin:0">Общий остаток · RUB</h3><input class="inp sm" type="month" id="finMonth" aria-label="Месяц" value="'+esc(this.month)+'"></div><div class="fin-total">'+money(total)+'</div><div class="muted small">По всем счетам, включая архивные. Начальные остатки не входят в доходы.</div><div class="fin-stats"><div><small>Доходы за месяц</small><b class="fin-positive">'+money(income,true)+'</b></div><div><small>Расходы за месяц</small><b class="fin-negative">'+money(-expenses)+'</b></div><div><small>Разница</small><b>'+money(income-expenses,true)+'</b></div></div><div class="row wrap">'+['expense','income','transfer'].map(k=>'<button class="btn '+(k==='expense'?'primary':'')+'" data-fin="new-op" data-kind="'+k+'" '+(!a.some(x=>!x.archived)||(k==='transfer'&&a.filter(x=>!x.archived).length<2)?'disabled':'')+'>+ '+KIND[k]+'</button>').join('')+'</div></div>'+
        '<div class="fin-columns"><div class="card"><h3 data-lg-icon="finance">Счета <button class="btn sm" style="margin-left:auto" data-fin="account">+ Счёт</button></h3>'+accountRows+'<details style="margin-top:12px"><summary>Категории</summary><div class="fin-categories">'+categoryRows+'<div class="row wrap" style="margin-top:10px"><button class="btn sm" data-fin="new-category" data-kind="expense">+ Расход</button><button class="btn sm" data-fin="new-category" data-kind="income">+ Доход</button></div></div></details><div class="section-title">Расходы по категориям</div>'+ (expBy.map(x=>'<div class="fin-breakdown"><div class="row"><span>'+esc(x.cat.name)+'</span><b>'+money(x.amount)+'</b></div><div class="bar"><i style="width:'+Number(x.amount*1000n/expenses)/10+'%;background:var(--bad)"></i></div></div>').join('')||'<div class="muted small">Расходов нет</div>')+'</div>'+
        '<div class="card"><h3 data-lg-icon="history">Операции</h3><div class="fin-filters"><input class="inp" id="finQuery" placeholder="Поиск по операциям" value="'+esc(this.query)+'"><select class="inp sm" id="finAccount" aria-label="Счёт">'+options(a,this.account,'Все счета')+'</select><select class="inp sm" id="finKind" aria-label="Вид операции"><option value="">Все виды</option>'+Object.entries(KIND).map(([k,n])=>'<option value="'+k+'" '+(this.kind===k?'selected':'')+'>'+n+'</option>').join('')+'</select><select class="inp sm" id="finCategory" aria-label="Категория">'+options(c,this.category,'Все категории')+'</select></div><div id="finOperations">'+this.rows()+'</div></div></div></div>';
    },
    bind(){
      const root=$('#view');if(!root)return;
      // Use a single delegate on the persistent view, gated by the module.
      root.onclick=e=>{if(App.view!=='finance')return;const el=e.target.closest('[data-fin]');if(!el)return;this.handle(el.dataset);};
      const controls={finMonth:'month',finAccount:'account',finKind:'kind',finCategory:'category'};
      for(const [key,field] of Object.entries(controls)){const el=$('#'+key);if(el)el.onchange=()=>{if(field==='month'&&!el.value)return;this[field]=el.value;App.renderView();};}
      const q=$('#finQuery');if(q)q.oninput=()=>{this.query=q.value;$('#finOperations').innerHTML=this.rows();};
    },
    handle(d){if(d.fin==='reload')return this.load();if(d.fin==='account')return this.editAccount(get(this.data.accounts,d.id));if(d.fin==='category'||d.fin==='new-category')return this.editCategory(get(this.data.categories,d.id),d.kind);if(d.fin==='new-op'||d.fin==='operation')return this.editOperation(get(this.data.operations,d.id),d.kind);},
    async save(kind,payload,button,error){
      button.disabled=true;error.textContent='';
      try{await api('/'+kind,payload);if(button.isConnected)UI.close();await this.load();toast('Финансовые данные сохранены');}
      catch(e){if(error.isConnected){error.textContent=e.message;button.disabled=false;}else toast(e.message,'bad');}
    },
    modal(title,body,save,remove=null){
      UI.open('<h3 data-lg-icon="finance">'+esc(title)+'</h3>'+body+'<div id="finError" class="small fin-negative" role="alert"></div><div class="actions">'+(remove?'<button class="btn danger" id="finDelete">Удалить</button><span style="flex:1"></span>':'')+'<button class="btn" data-close>Отмена</button><button class="btn primary" id="finSave">Сохранить</button></div>');
      const button=$('#finSave'),err=$('#finError');button.onclick=()=>{try{save(button,err);}catch(e){err.textContent=e.message;}};if(remove)$('#finDelete').onclick=()=>remove(button,err);
    },
    editAccount(item){
      const x=item||{id:id(),name:'',opening:0,archived:0};
      this.modal(item?'Счёт':'Новый счёт','<label class="fld"><span>Название</span><input id="finName" class="inp" maxlength="120" autofocus value="'+esc(x.name)+'"></label><label class="fld"><span>Начальный остаток, ₽ (не доход)</span><input id="finOpening" class="inp" inputmode="decimal" value="'+decimal(x.opening)+'"></label><label class="chk"><input type="checkbox" id="finArchived" '+(x.archived?'checked':'')+'> В архиве</label>',(b,e)=>this.save('accounts',{...x,name:$('#finName').value,opening:cents($('#finOpening').value,true),archived:$('#finArchived').checked},b,e));
    },
    editCategory(item,kind='expense'){
      const x=item||{id:id(),name:'',kind,archived:0};
      this.modal(item?'Категория':'Новая категория','<div class="small muted">'+KIND[x.kind]+'</div><label class="fld"><span>Название</span><input id="finName" class="inp" maxlength="120" autofocus value="'+esc(x.name)+'"></label><label class="chk"><input type="checkbox" id="finArchived" '+(x.archived?'checked':'')+'> В архиве</label>',(b,e)=>this.save('categories',{...x,name:$('#finName').value,archived:$('#finArchived').checked},b,e));
    },
    editOperation(item,kind='expense'){
      const x=item||{id:id(),kind,date:todayISO(),amount:0,account_id:this.data.accounts.find(a=>!a.archived)?.id||'',target_id:null,category_id:null,node_id:null,note:''};
      const a=this.data.accounts.filter(a=>!a.archived||a.id===x.account_id||a.id===x.target_id);
      const cats=this.data.categories.filter(c=>c.kind===x.kind&&(!c.archived||c.id===x.category_id));
      this.modal(KIND[x.kind],'<label class="fld"><span>Дата</span><input class="inp" type="date" id="finDate" value="'+esc(x.date)+'"></label><label class="fld"><span>Сумма, ₽</span><input id="finAmount" class="inp" inputmode="decimal" autofocus placeholder="0,00" value="'+(item?decimal(x.amount):'')+'"></label><label class="fld"><span>Счёт'+(x.kind==='transfer'?' списания':'')+'</span><select class="inp" id="finSource">'+options(a,x.account_id)+'</select></label>'+(x.kind==='transfer'?'<label class="fld"><span>Счёт зачисления</span><select class="inp" id="finTarget">'+options(a,x.target_id)+'</select></label>':'<label class="fld"><span>Категория</span><select class="inp" id="finCat">'+options(cats,x.category_id)+'</select></label>')+'<label class="fld"><span>Комментарий</span><textarea class="inp" id="finNote" rows="2" maxlength="2000">'+esc(x.note)+'</textarea></label><label class="fld"><span>Связать с элементом графа (необязательно)</span><select class="inp" id="finNode">'+options(D.nodes(undefined,true).filter(n=>!n.archived||n.id===x.node_id),x.node_id,'Без привязки')+'</select></label>',
        (b,e)=>this.save('operations',{...x,date:$('#finDate').value,amount:cents($('#finAmount').value),account_id:$('#finSource').value,target_id:$('#finTarget')?.value||null,category_id:$('#finCat')?.value||null,node_id:$('#finNode').value||null,note:$('#finNote').value},b,e),
        item?(b,e)=>{if(!window.confirm('Удалить финансовую операцию? Остатки будут пересчитаны.'))return;this.save('operations',{id:x.id,revision:x.revision,delete:true},b,e);}:null);
    },
    async search(query){
      const d=await api(),q=norm(query);if(!q)return [];
      const match=s=>norm(s).includes(q);
      const aName=id=>get(d.accounts,id)?.name||'',cName=id=>get(d.categories,id)?.name||'';
      const out=[];
      const add=(kind,x,title,detail,fields)=>{if(match([title,detail,...fields].join(' ')))out.push({kind:'Финансы · '+kind,title,detail,icon:'finance',action:async()=>{if(!Modules.enabled('finance'))return;App.setView('finance');if(!await this.load())return;const y=get(this.data[kind==='Счёт'?'accounts':kind==='Категория'?'categories':'operations'],x.id);if(!y)return toast('Запись не найдена');if(kind==='Счёт')this.editAccount(y);else if(kind==='Категория')this.editCategory(y);else this.editOperation(y);}});};
      d.accounts.forEach(x=>add('Счёт',x,x.name,x.archived?'Архив':'Счёт',[]));
      d.categories.forEach(x=>add('Категория',x,x.name,KIND[x.kind],[]));
      d.operations.forEach(x=>add('Операция',x,x.kind==='transfer'?aName(x.account_id)+' → '+aName(x.target_id):cName(x.category_id),x.date+' · '+money(x.amount),[x.note,KIND[x.kind],aName(x.account_id),D.node(x.node_id)?.title]));
      return out.slice(0,15);
    }
  };
  function exportFile(kind){
    if(!F.loaded)return;
    if(kind==='json')return download(JSON.stringify({format:'lifegraph-finance',version:1,currency:'RUB',...F.data},null,2),'lifegraph-finance-'+todayISO()+'.json','application/json');
    const cell=x=>'"'+String(x??'').replace(/^[=+\-@\t\r\n]/,"'$&").replace(/"/g,'""')+'"';
    const rows=[['Дата','Вид','Сумма RUB','Счёт','Счёт зачисления','Категория','Комментарий','Элемент графа'],...F.filtered().map(x=>[x.date,KIND[x.kind],decimal(x.amount),F.accountName(x.account_id),x.target_id?F.accountName(x.target_id):'',x.category_id?F.categoryName(x.category_id):'',x.note,D.node(x.node_id)?.title||''])];
    download('\ufeff'+rows.map(row=>row.map(cell).join(';')).join('\r\n'),'lifegraph-finance-'+F.month+'.csv','text/csv');
  }
  document.addEventListener('click',e=>{const el=e.target.closest('#toolbar [data-fin]');if(!el||App.view!=='finance')return;const kind=el.dataset.fin;if(kind==='reload')F.load();else exportFile(kind);});
  return F;
})();
Modules.register({id:'finance',label:'Учёт финансов',icon:'finance',description:'Счета, доходы, расходы, переводы и категории',serverOnly:true,defaultEnabled:true,view:Finance.view,enter:()=>Finance.load(),search:q=>Finance.search(q)});
