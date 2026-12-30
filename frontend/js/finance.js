'use strict';
/* Finance is deliberately separate from Store/graph undo/AI prompt context. */
const Finance = (() => {
  const KIND={expense:'Расход',income:'Доход',transfer:'Перевод'};
  const kindLabel=kind=>I18n.t('finance.kind.'+kind,KIND[kind]||String(kind||''));
  const ACCOUNT_TYPE={cash:'Наличные',bank:'Банковский счёт',deposit:'Вклад',investment:'Инвестиции',property:'Имущество',other:'Другое'};
  const accountTypeLabel=type=>I18n.t('finance.account.'+type,ACCOUNT_TYPE[type]||ACCOUNT_TYPE.other);
  const integer=x=>BigInt(x||0);
  const money=(c,sign=false)=>{const n=integer(c),a=n<0n?-n:n;const formatted=new Intl.NumberFormat(I18n.locale(),{minimumFractionDigits:2,maximumFractionDigits:2}).format(Number(a)/100);return (n<0n?'−':sign&&n>0n?'+':'')+formatted+' ₽';};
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
  const empty=()=>({accounts:[],categories:[],operations:[],imports:[],reconciliations:[],budgets:[]});
  const get=(rows,key)=>rows.find(x=>x.id===key);
  const sum=(rows)=>rows.reduce((n,x)=>n+integer(x.amount),0n);
  const options=(rows,selected,placeholder='Выберите')=>'<option value="">'+esc(placeholder)+'</option>'+rows.map(x=>'<option value="'+esc(x.id)+'" '+(x.id===selected?'selected':'')+'>'+esc(x.name||x.title)+(x.archived?' · архив':'')+'</option>').join('');
  const shiftMonth=(key,delta)=>{
    const [year,month]=String(key||'').split('-').map(Number);
    const date=new Date(year||new Date().getFullYear(),(month||1)-1+delta,1);
    return date.getFullYear()+'-'+String(date.getMonth()+1).padStart(2,'0');
  };
  const monthKeys=(from,to)=>{
    if(!from||!to||from>to)return [];
    const result=[];let current=from;
    for(let i=0;i<240&&current<=to;i++,current=shiftMonth(current,1))result.push(current);
    return result;
  };
  const monthShort=key=>['янв','фев','мар','апр','май','июн','июл','авг','сен','окт','ноя','дек'][Number(key.slice(5,7))-1]+' '+key.slice(2,4);
  const api=async(path='',payload)=>{
    const res=await fetch('api/modules/finance'+path,payload===undefined?{cache:'no-store'}:{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});
    const data=await res.json().catch(()=>({}));if(!res.ok)throw Error(data.error||data.detail||('HTTP '+res.status));return data;
  };
  const F={
    data:empty(),loaded:false,busy:null,error:'',month:todayISO().slice(0,7),analyticsPeriod:'all',account:'',allAccounts:false,kind:'',category:'',query:'',dateFrom:'',dateTo:'',
    screen:'dashboard',historyPage:1,historyPageSize:50,
    expenseRange:'12m',expenseFrom:'',expenseTo:'',expenseCategory:'all',expenseShowAllCategories:true,
    showArchivedAccounts:(()=>{try{return localStorage.getItem('lgr.finance.showArchivedAccounts')==='1';}catch(e){return false;}})(),
    view:{title:I18n.t('module.finance','Учёт финансов'),toolbar(){return '<div class="row wrap"><button class="btn sm" data-fin="reload">'+I18n.t('finance.toolbar.refresh','Обновить')+'</button><button class="btn sm" data-fin="csv">'+I18n.t('finance.toolbar.csv','Операции CSV')+'</button><button class="btn sm" data-fin="xlsx">XLSX</button><button class="btn sm" data-fin="pdf">PDF</button><button class="btn sm" data-fin="json">'+I18n.t('finance.toolbar.json','Финансы JSON')+'</button><button class="btn sm" data-fin="import">'+I18n.t('finance.toolbar.import','Импорт истории')+'</button></div>';},render(){return F.render();},after(){F.bind();}},
    async load(){
      if(this.busy)return this.busy;
      this.busy=api().then(data=>{this.data=data;this.loaded=true;this.error='';return true;}).catch(e=>{this.error=e.message;return false;}).finally(()=>{this.busy=null;if(App.view==='finance'||App.view==='settings')App.renderView();});
      return this.busy;
    },
    pending(){return (this.data.imports||[]).filter(x=>!x.operation_id&&x.reason&&!x.reason.startsWith('Исключено: '));},
    pendingIncome(){return this.pending().filter(x=>String(x.raw?.type||'').trim().toLocaleLowerCase('ru-RU')==='доход');},
    hasPendingForAccount(key){
      const name=norm(get(this.data.accounts,key)?.name);
      return !!name&&this.pending().some(x=>norm(x.raw?.account)===name);
    },
    checkpoint(key){return get(this.data.reconciliations||[],key);},
    mainAccount(){
      const accounts=this.data.accounts.filter(a=>!a.archived);
      let preferred='';try{preferred=localStorage.getItem('lgr.finance.mainAccount')||'';}catch(e){}
      return accounts.find(a=>a.id===preferred)||accounts.find(a=>this.checkpoint(a.id))||accounts[0];
    },
    setMain(key){try{localStorage.setItem('lgr.finance.mainAccount',key);}catch(e){}},
    known(key){
      return !!this.checkpoint(key)||(!this.hasPendingForAccount(key)&&get(this.data.accounts,key)?.opening_verified!==0);
    },
    balance(key){return integer(get(this.data.accounts,key)?.current_balance);},
    accountName(key){return get(this.data.accounts,key)?.name||'—';},
    categoryName(key){const item=get(this.data.categories,key);return item?I18n.categoryLabel(item.name):'—';},
    interestCategory(){
      return this.data.categories.find(item=>item.id==='rule_inc_procenty_vklady'&&item.kind==='income')||
        this.data.categories.find(item=>item.kind==='income'&&norm(item.name)==='проценты по вкладам')||null;
    },
    categoryIcon(category){
      const name=norm(category?.name||'');
      const rules=[
        [/питан|еда|food/,'food'],[/дети/,'child'],[/родител/,'parents'],[/животн|питом|pets/,'paw'],
        [/бытов|дом/,'home'],[/бензин|топлив|fuel/,'fuel'],[/строител|стройк|construction/,'building'],
        [/коммунал|электр|utilities/,'power'],[/одежд|clothing/,'clothing'],
        [/красот|здоров|health/,'medical'],
        [/ремонт.*машин|авто|car/,'wrench'],[/ozon|покупк|package/,'package'],
        [/развлеч|праздник|подар|gift/,'gift'],[/самообраз|образован|learning/,'book'],
        [/связь|интернет|wifi/,'phone'],[/услуг|service/,'tools'],
        [/вывод в наличн|cash withdrawal/,'cashout'],[/наличн|cash/,'wallet'],
        [/корректиров|adjustment/,'adjust']
      ];
      return rules.find(([pattern])=>pattern.test(name))?.[1]||'tag';
    },
    categoryPicker(inputId,selected,rows,placeholder,field='operationCategory'){
      const sortedRows=[...rows].sort((a,b)=>
        Number(b.usage_count||0)-Number(a.usage_count||0)||a.name.localeCompare(b.name,'ru'));
      const chosen=get(sortedRows,selected);
      const label=chosen?I18n.categoryLabel(chosen.name):placeholder;
      const icon=chosen?this.categoryIcon(chosen):'tag';
      const menuId=inputId+'Options';
      const option=(item,value,text,ico)=>'<button type="button" class="fin-category-option" role="option" tabindex="-1" aria-selected="'+(selected===value?'true':'false')+'" data-fin-category-option="'+esc(value)+'" data-fin-category-label="'+esc(text)+'" data-fin-category-icon="'+esc(ico)+'">'+LGRIcons.glyph(ico,'fin-category-icon')+'<span>'+esc(text)+'</span></button>';
      return '<div class="fin-category-picker" data-fin-category-field="'+esc(field)+'">'+
        '<input type="hidden" id="'+esc(inputId)+'" value="'+esc(selected||'')+'">'+
        '<button type="button" class="fin-category-trigger" data-fin-category-toggle aria-haspopup="listbox" aria-controls="'+esc(menuId)+'" aria-label="'+esc(label)+'" aria-expanded="false">'+LGRIcons.glyph(icon,'fin-category-icon')+'<span>'+esc(label)+'</span><span class="fin-category-chevron" aria-hidden="true">▾</span></button>'+
        '<div class="fin-category-menu" id="'+esc(menuId)+'" role="listbox" aria-label="Категории" tabindex="-1" hidden>'+
          option(null,'',placeholder,'tag')+
          sortedRows.map(item=>option(item,item.id,I18n.categoryLabel(item.name),this.categoryIcon(item))).join('')+
        '</div></div>';
    },
    title(x){return x.kind==='transfer'?this.accountName(x.account_id)+' → '+this.accountName(x.target_id):x.kind==='income'&&!x.category_id?kindLabel('income'):this.categoryName(x.category_id);},
    operationIcon(x){
      if(x.kind==='transfer')return 'sync';
      const category=get(this.data.categories,x.category_id);
      return category?this.categoryIcon(category):(x.kind==='income'?'wallet':'tag');
    },
    monthRows(){return this.data.operations.filter(x=>x.date.startsWith(this.month+'-'));},
    filtered(){
      if(this.dateFrom&&this.dateTo&&this.dateFrom>this.dateTo)return [];
      const q=norm(this.query);
      return this.data.operations.filter(x=>
        (!this.dateFrom||x.date>=this.dateFrom)&&
        (!this.dateTo||x.date<=this.dateTo)&&
        (!this.kind||x.kind===this.kind)&&
        (this.allAccounts||!this.account||x.account_id===this.account||x.target_id===this.account)&&
        (!this.category||x.category_id===this.category)&&
        (!q||norm([this.title(x),x.note,kindLabel(x.kind),x.date,decimal(x.amount),this.accountName(x.account_id),D.node(x.node_id)?.title].join(' ')).includes(q))
      ).sort((a,b)=>b.date.localeCompare(a.date)||b.sequence-a.sequence||b.id.localeCompare(a.id));
    },
    rows(items=this.filtered()){
      return items.map(x=>{
        const after=value=>value==null?'—':money(value);
        const sourceAfter=this.known(x.account_id)?x.balance_after:null;
        const targetAfter=x.kind==='transfer'&&this.known(x.target_id)?x.target_balance_after:null;
        const balanceLine=x.kind==='transfer'
          ?'<small class="fin-op-balance">После перевода: '+esc(this.accountName(x.account_id))+' — '+esc(after(sourceAfter))+' · '+esc(this.accountName(x.target_id))+' — '+esc(after(targetAfter))+'</small>'
          :'<small class="fin-op-balance">Остаток после операции: '+esc(after(sourceAfter))+'</small>';
        return '<button type="button" class="fin-op" data-fin="operation" data-id="'+esc(x.id)+'"><time>'+esc(x.date.slice(8)+'.'+x.date.slice(5,7))+'</time><span class="fin-op-name"><span class="fin-op-title">'+LGRIcons.glyph(this.operationIcon(x),'fin-category-icon')+'<b>'+esc(this.title(x))+'</b></span><small>'+esc(x.kind==='transfer'?'Перевод':this.accountName(x.account_id))+(x.note?' · '+esc(x.note):'')+(x.node_id?' · '+esc(D.node(x.node_id)?.title||'Связанный элемент'):'')+'</small>'+balanceLine+'</span><strong class="'+(x.kind==='income'?'fin-positive':x.kind==='expense'?'fin-negative':'')+'">'+esc(x.kind==='transfer'?money(x.amount):money(x.kind==='expense'?-integer(x.amount):integer(x.amount),true))+'</strong>'+LGRIcons.glyph('edit','lg-glyph lg-glyph-small')+'</button>';
      }).join('')||'<div class="empty">Нет операций за выбранный период</div>';
    },
    operationsPreviewHtml(){
      const all=[...this.data.operations].sort((a,b)=>
        b.date.localeCompare(a.date)||b.sequence-a.sequence||b.id.localeCompare(a.id)
      );
      const recent=all.slice(0,8);
      return '<section class="card fin-operations-preview"><div class="fin-operations-preview-head"><div><h3 data-lg-icon="history">Операции</h3><div class="muted small">Последние '+recent.length+' из '+all.length+'</div></div><button type="button" class="btn sm" data-fin="show-history">Все операции <span aria-hidden="true">→</span></button></div><div id="finOperations">'+this.rows(recent)+'</div></section>';
    },
    historyPaginationHtml(total,pages,page){
      const first=total?((page-1)*this.historyPageSize+1):0;
      const last=Math.min(total,page*this.historyPageSize);
      return '<div class="fin-history-pagination"><span class="muted small">Показано '+first+'–'+last+' из '+total+'</span><div class="row wrap"><button type="button" class="btn sm" data-fin="history-page" data-page="'+(page-1)+'" '+(page<=1?'disabled':'')+'>Назад</button><span class="muted small">Страница '+page+' из '+pages+'</span><button type="button" class="btn sm" data-fin="history-page" data-page="'+(page+1)+'" '+(page>=pages?'disabled':'')+'>Далее</button></div></div>';
    },
    historyTotalsHtml(items){
      const income=sum(items.filter(x=>x.kind==='income')),expenses=sum(items.filter(x=>x.kind==='expense')),transfers=sum(items.filter(x=>x.kind==='transfer'));
      const primary=this.kind==='income'?income:this.kind==='expense'?expenses:this.kind==='transfer'?transfers:this.category?sum(items.filter(x=>x.category_id===this.category)):income-expenses;
      const label=this.kind==='income'?'Доходы':this.kind==='expense'?'Расходы':this.kind==='transfer'?'Переводы':this.category?'Итого по категории':'Сальдо (доходы − расходы)';
      return '<div class="fin-history-totals"><div class="fin-history-total-primary"><small>'+esc(label)+' · за выбранный период</small><strong>'+esc(money(primary,true))+'</strong></div><div class="fin-history-total-grid"><div><small>Доходы</small><b class="fin-positive">'+esc(money(income,true))+'</b></div><div><small>Расходы</small><b class="fin-negative">'+esc(money(-expenses))+'</b></div><div><small>Переводы</small><b>'+esc(money(transfers))+'</b></div></div></div>';
    },
    historyHtml(){
      const all=this.filtered();
      const total=all.length;
      const pages=Math.max(1,Math.ceil(total/this.historyPageSize));
      this.historyPage=Math.max(1,Math.min(this.historyPage,pages));
      const start=(this.historyPage-1)*this.historyPageSize;
      const invalid=this.dateFrom&&this.dateTo&&this.dateFrom>this.dateTo;
      const pageRows=all.slice(start,start+this.historyPageSize);
      return '<div class="fin-history-page"><header class="fin-history-header"><div><button type="button" class="btn sm" data-fin="back-dashboard">← К финансам</button><h2>Все операции</h2><p class="muted small">Полная история операций с поиском и фильтрами.</p></div></header>'+
        '<section class="card fin-history-card"><div class="fin-filters"><input class="inp" id="finQuery" placeholder="'+I18n.t('finance.operations.search','Поиск по операциям')+'" value="'+esc(this.query)+'"><select class="inp sm" id="finAccount" aria-label="Счёт" '+(this.allAccounts?'disabled':'')+'>'+options(this.data.accounts,this.account,I18n.t('finance.operations.allAccounts','Все счета'))+'</select><label class="chk fin-all-accounts"><input type="checkbox" id="finAllAccounts" '+(this.allAccounts?'checked':'')+'> Все счета вперемешку</label><select class="inp sm" id="finKind" aria-label="Вид операции"><option value="">'+I18n.t('finance.operations.allKinds','Все виды')+'</option>'+Object.keys(KIND).map(k=>'<option value="'+k+'" '+(this.kind===k?'selected':'')+'>'+kindLabel(k)+'</option>').join('')+'</select>'+this.categoryPicker('finCategory',this.category,this.data.categories.filter(x=>!x.archived||x.id===this.category),I18n.t('finance.category.all','Все категории'),'filterCategory')+'</div>'+
        '<div class="fin-period-filter"><label class="fld"><span>'+I18n.t('finance.filter.dateFrom','Дата с')+'</span><input class="inp sm" type="date" id="finDateFrom" value="'+esc(this.dateFrom)+'"></label><label class="fld"><span>'+I18n.t('finance.filter.dateTo','Дата по')+'</span><input class="inp sm" type="date" id="finDateTo" value="'+esc(this.dateTo)+'"></label><button type="button" class="btn sm" data-fin="clear-period" '+(!this.dateFrom&&!this.dateTo?'disabled':'')+'>'+I18n.t('finance.filter.clearPeriod','Сбросить период')+'</button></div>'+
        '<div id="finHistoryTotals">'+this.historyTotalsHtml(all)+'</div><div id="finHistorySummary" class="fin-history-summary">'+this.historyPaginationHtml(total,pages,this.historyPage)+'</div>'+
        '<div id="finOperations">'+(invalid?'<div class="empty">Начальная дата периода позже конечной. Исправьте границы периода.</div>':this.rows(pageRows))+'</div>'+
        '<div id="finHistoryPagination">'+this.historyPaginationHtml(total,pages,this.historyPage)+'</div></section></div>';
    },
    updateHistoryResults(){
      const all=this.filtered();
      const total=all.length;
      const pages=Math.max(1,Math.ceil(total/this.historyPageSize));
      this.historyPage=Math.max(1,Math.min(this.historyPage,pages));
      const start=(this.historyPage-1)*this.historyPageSize;
      const invalid=this.dateFrom&&this.dateTo&&this.dateFrom>this.dateTo;
      const operations=$('#finOperations');
      const summary=$('#finHistorySummary');
      const totals=$('#finHistoryTotals');
      const pagination=$('#finHistoryPagination');
      if(totals)totals.innerHTML=this.historyTotalsHtml(all);
      if(operations)operations.innerHTML=invalid
        ?'<div class="empty">Начальная дата периода позже конечной. Исправьте границы периода.</div>'
        :this.rows(all.slice(start,start+this.historyPageSize));
      if(summary)summary.innerHTML=this.historyPaginationHtml(total,pages,this.historyPage);
      if(pagination)pagination.innerHTML=this.historyPaginationHtml(total,pages,this.historyPage);
    },
    budgetHtml(){
      const categories=this.data.categories.filter(x=>x.kind==='expense'&&(!x.archived||(this.data.budgets||[]).some(b=>b.period===this.month&&b.category_id===x.id)));
      if(!categories.length)return '';
      const rows=this.monthRows().filter(x=>x.kind==='expense');
      const plans=categories.map(category=>{
        const budget=(this.data.budgets||[]).find(x=>x.period===this.month&&x.category_id===category.id);
        const fact=sum(rows.filter(x=>x.category_id===category.id));
        const plan=budget?integer(budget.amount):0n;
        const percent=plan?Number(fact*10000n/plan)/100:0;
        return {category,budget,fact,plan,percent};
      });
      const totalPlan=plans.reduce((n,x)=>n+x.plan,0n);
      const totalFact=plans.reduce((n,x)=>n+x.fact,0n);
      return '<section class="card fin-budget"><h3 data-lg-icon="finance">Бюджет на '+esc(this.month)+'</h3>'+
        '<div class="fin-stats"><div><small>План по заданным категориям</small><b>'+money(totalPlan)+'</b></div>'+
        '<div><small>Фактические расходы по ним</small><b class="fin-negative">'+money(-totalFact)+'</b></div>'+
        '<div><small>Остаток бюджета</small><b>'+money(totalPlan-totalFact,true)+'</b></div></div>'+
        plans.map(x=>'<div class="fin-breakdown"><div class="row"><span>'+esc(I18n.categoryLabel(x.category.name))+'</span><b>'+money(x.fact)+' / '+(x.budget?money(x.plan):'план не задан')+'</b><button class="btn sm" data-fin="budget" data-id="'+esc(x.category.id)+'">'+(x.budget?'Изменить':'Задать план')+'</button></div>'+(x.budget?'<div class="bar"><i style="width:'+Math.min(100,Math.max(0,x.percent))+'%;background:'+(x.percent>100?'var(--bad)':'var(--accent)')+'"></i></div><small class="muted">'+x.percent.toFixed(1)+'% от плана</small>':'')+'</div>').join('')+
        '<div class="muted small">Бюджет задаётся отдельно на каждый месяц и категорию расходов. Категории без заданного плана не входят в общий план.</div></section>';
    },
    settingsHtml(){
      if(!this.loaded){
        if(!this.busy&&!this.error)this.load();
        return '<div class="card fin-settings"><h3 data-lg-icon="finance">Учёт финансов</h3><div class="muted small">'+esc(this.error||'Загрузка счетов и категорий…')+'</div>'+(this.error?'<button class="btn sm" data-fin-setting="retry-load">Повторить</button>':'')+'</div>';
      }
      const sortCategories=(a,b)=>Number(a.archived)-Number(b.archived)||
        Number(b.usage_count||0)-Number(a.usage_count||0)||a.name.localeCompare(b.name,'ru');
      const categoryGroup=(kind,title)=>{
        const categories=this.data.categories.filter(x=>x.kind===kind).sort(sortCategories);
        const active=categories.filter(x=>!x.archived).length;
        const rows=categories.map(x=>{
          const used=Number(x.usage_count||0),budgets=Number(x.budget_count||0),refs=used+budgets;
          return '<div class="fin-setting-category'+(x.archived?' archived':'')+'" data-kind="'+x.kind+'"><div class="fin-setting-category-info"><span class="fin-category-setting-name">'+LGRIcons.glyph(this.categoryIcon(x),'fin-category-icon')+'<b>'+esc(I18n.categoryLabel(x.name))+'</b></span>'+(x.archived?'<span class="muted small">Архив</span>':'')+
            '<span class="muted small">'+(used?'Операций: '+used:'Операции: нет')+(budgets?' · Бюджетов: '+budgets:'')+'</span></div>'+
            '<div class="row wrap"><button class="btn sm" data-fin-setting="edit-category" data-id="'+esc(x.id)+'">Изменить</button>'+
            (!refs?'<button class="btn sm danger" data-fin-setting="delete-category" data-id="'+esc(x.id)+'">Удалить</button>':'')+'</div></div>';
        }).join('');
        return '<div class="section-title">Категории '+title+' · '+active+' активных</div>'+
          '<div class="row wrap"><button class="btn primary sm" data-fin-setting="add-category" data-kind="'+kind+'">Добавить категорию '+(kind==='income'?'дохода':'расхода')+'</button></div>'+
          '<div class="fin-setting-categories">'+(rows||'<div class="muted small">Категории ещё не созданы.</div>')+'</div>';
      };
      const accountRows=[...this.data.accounts].sort((a,b)=>
        Number(a.archived)-Number(b.archived)||Number(a.hidden)-Number(b.hidden)||a.name.localeCompare(b.name,'ru')
      ).map(x=>{
        const operationCount=this.data.operations.filter(o=>o.account_id===x.id||o.target_id===x.id).length;
        const hasReconciliation=!!this.checkpoint(x.id);
        const canDelete=operationCount===0&&!hasReconciliation;
        const usage=[operationCount?'Операций: '+operationCount:'Операций нет',hasReconciliation?'Есть сверка остатка':''].filter(Boolean).join(' · ');
        return '<div class="fin-setting-account'+(x.archived?' archived':'')+'"><div class="fin-setting-account-info"><b>'+esc(x.name)+'</b><span class="muted small">'+esc(accountTypeLabel(x.account_type||'bank'))+' · '+(x.hidden?'Скрытый':'Показывается на панели')+(x.archived?' · Архив':'')+'</span><span class="muted small">'+usage+'</span></div><div class="row wrap"><button class="btn sm" data-fin-setting="edit-account" data-id="'+esc(x.id)+'">Изменить</button>'+(canDelete?'<button class="btn sm danger" data-fin-setting="delete-account" data-id="'+esc(x.id)+'">Удалить</button>':'')+'</div></div>';
      }).join('');
      return '<div class="card fin-settings"><h3 data-lg-icon="finance">Учёт финансов</h3><div class="small muted">Справочники доходов и расходов независимы. Категории расходов используются в бюджетах. Здесь также можно управлять видимостью счетов.</div>'+
        '<div class="row wrap" style="align-items:center;justify-content:space-between"><div class="section-title">Счета · '+this.data.accounts.length+'</div><button class="btn primary sm" data-fin-setting="add-account">+ Добавить счёт</button></div><div class="small muted">Скрытый счёт не отображается на панели счетов, но сохраняется в истории, остатках и списках выбора операций. Физически удалить можно только счёт без операций и сверок; используемые счета следует архивировать.</div>'+
        '<div class="fin-setting-accounts">'+(accountRows||'<div class="muted small">Счета ещё не созданы.</div>')+'</div>'+
        '<label class="chk"><input type="checkbox" id="finShowArchivedAccounts" '+(this.showArchivedAccounts?'checked':'')+'> Показывать архивные счета</label><div class="small muted">Архивные счета скрыты в основном списке. Включите показ, чтобы открыть или восстановить счёт.</div>'+
        categoryGroup('expense','расходов')+categoryGroup('income','доходов')+
        '<div class="muted small">Категорию, которая уже используется в операциях или бюджетах, можно архивировать, но нельзя удалить. Архивирование не меняет историю. Внутри каждого списка сначала отображаются часто используемые категории; при равной частоте — по названию.</div></div>';
    },
    analyticsHtml(){
      const all=this.data.operations,year=this.month.slice(0,4);
      const rows=this.analyticsPeriod==='month'?all.filter(x=>x.date.startsWith(this.month+'-')):
        this.analyticsPeriod==='year'?all.filter(x=>x.date.startsWith(year+'-')):all;
      const income=sum(rows.filter(x=>x.kind==='income'));
      const expenses=sum(rows.filter(x=>x.kind==='expense'));
      const transfers=rows.filter(x=>x.kind==='transfer');
      const result=income-expenses;
      const accounts=this.data.accounts.filter(x=>!x.archived);
      const known=accounts.filter(x=>this.known(x.id));
      const unknown=accounts.length-known.length;
      const balances=known.reduce((n,x)=>n+this.balance(x.id),0n);
      const byType=Object.keys(ACCOUNT_TYPE).map(type=>({
        label:accountTypeLabel(type),amount:known.filter(x=>(x.account_type||'bank')===type).reduce((n,x)=>n+this.balance(x.id),0n)
      })).filter(x=>x.amount!==0n);
      const period=this.analyticsPeriod==='month'?'за '+this.month:this.analyticsPeriod==='year'?'за '+year+' год':'за всю историю';
      const selected=p=>this.analyticsPeriod===p?'primary':'';
      return '<section class="card fin-analytics"><h3 data-lg-icon="finance"><span>Финансовые итоги</span><button type="button" class="btn sm fin-expense-open" data-fin="expense-charts">Динамика расходов</button></h3>'+
        '<div class="row wrap fin-analytics-period"><span class="muted small">Период отчёта:</span>'+
        '<button class="btn sm '+selected('month')+'" data-fin="analytics-period" data-period="month">Месяц</button>'+
        '<button class="btn sm '+selected('year')+'" data-fin="analytics-period" data-period="year">Год</button>'+
        '<button class="btn sm '+selected('all')+'" data-fin="analytics-period" data-period="all">Вся история</button>'+
        (this.analyticsPeriod==='month'?'<span class="muted small">'+esc(this.month)+'</span>':'')+
        (this.analyticsPeriod==='year'?'<span class="muted small">'+esc(year)+'</span>':'')+'</div>'+
        '<div class="small muted" style="margin:8px 0 12px">Отчёт показывает результат операций за выбранный период. Переводы между собственными счетами не являются доходом или расходом и в финансовый результат не входят.</div>'+
        '<div class="section-title">Финансовый результат · '+period+'</div><div class="fin-stats">'+
        '<div><small>Доходы</small><b class="fin-positive">'+money(income,true)+'</b></div>'+
        '<div><small>Расходы</small><b class="fin-negative">'+money(-expenses)+'</b></div>'+
        '<div><small>Доходы минус расходы</small><b>'+money(result,true)+'</b></div></div>'+
        '<div class="section-title">Перемещения между своими счетами</div><div class="fin-stats">'+
        '<div><small>Количество переводов</small><b>'+transfers.length+'</b></div>'+
        '<div><small>Сумма переводов</small><b>'+money(sum(transfers))+'</b></div></div>'+
        '<div class="small muted">Этот показатель помогает контролировать перемещение денег, но не прибавляется к доходам и не вычитается из расходов.</div>'+
        '<div class="section-title">Остатки по активным счетам · на текущий момент</div><div class="row wrap"><b class="fin-total">'+money(balances)+'</b><span class="small muted">Сумма подтверждённых остатков по счетам. Это не чистый капитал: долги и оценка имущества учитываются отдельно.</span></div>'+
        (byType.length?'<div class="fin-stats">'+byType.map(x=>'<div><small>'+esc(x.label)+'</small><b>'+money(x.amount)+'</b></div>').join('')+'</div>':'')+
        (unknown?'<div class="muted small">Баланс неполный: остаток не подтверждён или есть незавершённый импорт по '+unknown+' активному счёту(ам).</div>':'')+
        '</section>';
    },
    expenseBounds(){
      const end=this.month||todayISO().slice(0,7);
      let from=end,to=end;
      if(this.expenseRange==='all'){
        const first=this.data.operations.filter(x=>x.kind==='expense').map(x=>x.date.slice(0,7)).sort()[0];
        from=first||end;
      }else if(this.expenseRange==='year'){
        from=end.slice(0,4)+'-01';
      }else if(this.expenseRange==='custom'){
        from=this.expenseFrom||shiftMonth(end,-11);
        to=this.expenseTo||end;
      }else{
        const count=Number(this.expenseRange.replace('m',''))||12;
        from=shiftMonth(end,1-count);
      }
      return {from,to};
    },
    expenseSum(categoryId,from,to){
      return this.data.operations.reduce((total,item)=>{
        if(item.kind!=='expense'||item.date.slice(0,7)<from||item.date.slice(0,7)>to)return total;
        if(categoryId!=='all'&&(item.category_id||'uncategorized')!==categoryId)return total;
        return total+integer(item.amount);
      },0n);
    },
    expenseLineChart(points){
      if(!points.length)return '<div class="empty">Нет расходов за выбранный период</div>';
      const width=1000,height=330,pad={left:94,right:22,top:22,bottom:48};
      const plotW=width-pad.left-pad.right,plotH=height-pad.top-pad.bottom;
      const values=points.map(point=>Number(point.amount));
      const maxValue=Math.max(0,...values);
      const rawStep=Math.max(1,maxValue/4);
      const magnitude=Math.pow(10,Math.floor(Math.log10(rawStep)));
      const step=Math.ceil(rawStep/magnitude)*magnitude;
      const axisMax=step*4;
      const x=index=>pad.left+(points.length===1?plotW/2:index*plotW/(points.length-1));
      const y=value=>pad.top+plotH-(Number(value)/axisMax)*plotH;
      const grid=Array.from({length:5},(_,index)=>{
        const value=step*index,position=y(value);
        return '<line x1="'+pad.left+'" x2="'+(pad.left+plotW)+'" y1="'+position.toFixed(1)+'" y2="'+position.toFixed(1)+'" class="fin-chart-grid"/>'+
          '<text x="'+(pad.left-12)+'" y="'+(position+4).toFixed(1)+'" text-anchor="end" class="fin-chart-label">'+esc(new Intl.NumberFormat(I18n.locale(),{maximumFractionDigits:0}).format(Math.round(value/100)) )+' ₽</text>';
      }).join('');
      const stride=Math.max(1,Math.ceil(points.length/12));
      const labels=points.map((point,index)=>(index%stride===0||index===points.length-1)
        ?'<text x="'+x(index).toFixed(1)+'" y="'+(height-13)+'" text-anchor="middle" class="fin-chart-label">'+esc(monthShort(point.month))+'</text>':'').join('');
      const line=points.map((point,index)=>(index?'L':'M')+x(index).toFixed(1)+' '+y(point.amount).toFixed(1)).join(' ');
      const area=line+' L '+x(points.length-1).toFixed(1)+' '+(pad.top+plotH)+' L '+x(0).toFixed(1)+' '+(pad.top+plotH)+' Z';
      const dots=points.map((point,index)=>'<circle cx="'+x(index).toFixed(1)+'" cy="'+y(point.amount).toFixed(1)+'" r="4" class="fin-chart-dot"><title>'+esc(point.month)+' · '+esc(money(point.amount))+'</title></circle>').join('');
      return '<svg class="fin-expense-line-chart" role="img" aria-label="Помесячная динамика расходов" viewBox="0 0 '+width+' '+height+'" preserveAspectRatio="xMidYMid meet">'+
        '<defs><linearGradient id="finExpenseArea" x1="0" x2="0" y1="0" y2="1"><stop offset="0%" stop-color="var(--bad)" stop-opacity=".24"/><stop offset="100%" stop-color="var(--bad)" stop-opacity="0"/></linearGradient></defs>'+
        grid+labels+'<path d="'+area+'" fill="url(#finExpenseArea)"/><path d="'+line+'" class="fin-chart-line"/>'+dots+'</svg>';
    },
    expenseAnalyticsHtml(){
      const bounds=this.expenseBounds();
      const months=monthKeys(bounds.from,bounds.to);
      const invalid=!months.length||months.length>240;
      const categories=this.data.categories.filter(item=>item.kind==='expense');
      const totals=categories.map(category=>({category,amount:this.expenseSum(category.id,bounds.from,bounds.to)}))
        .sort((a,b)=>a.amount>b.amount?-1:a.amount<b.amount?1:a.category.name.localeCompare(b.category.name,'ru'));
      const uncategorized=this.expenseSum('uncategorized',bounds.from,bounds.to);
      if(uncategorized>0n)totals.push({category:{id:'uncategorized',name:'Без категории'},amount:uncategorized});
      const visible=this.expenseShowAllCategories?totals:totals.filter(item=>item.amount>0n);
      const selected=this.expenseCategory==='all'?null:categories.find(item=>item.id===this.expenseCategory)||
        (this.expenseCategory==='uncategorized'?{id:'uncategorized',name:'Без категории'}:null);
      const selectedId=selected?.id||'all';
      const categoryTotal=selectedId==='all'?this.expenseSum('all',bounds.from,bounds.to):this.expenseSum(selectedId,bounds.from,bounds.to);
      const points=months.map(month=>({month,amount:this.data.operations.reduce((total,item)=>{
        if(item.kind!=='expense'||item.date.slice(0,7)!==month)return total;
        if(selectedId!=='all'&&(item.category_id||'uncategorized')!==selectedId)return total;
        return total+integer(item.amount);
      },0n)}));
      const previousFrom=months.length?shiftMonth(bounds.from,-months.length):bounds.from;
      const previousTo=months.length?shiftMonth(bounds.from,-1):bounds.from;
      const previousTotal=this.expenseSum(selectedId,previousFrom,previousTo);
      let change='—',changeClass='fin-chart-neutral',changeIcon='•';
      if(previousTotal===0n&&categoryTotal>0n){change='Новые расходы';changeClass='fin-chart-negative';changeIcon='↑';}
      else if(previousTotal>0n){
        const deltaTenths=(categoryTotal-previousTotal)*1000n/previousTotal;
        const percent=Number(deltaTenths)/10;
        change=(percent>0?'+':'')+percent.toFixed(1).replace('.',',')+'%';
        changeClass=percent>0?'fin-chart-negative':percent<0?'fin-chart-positive':'fin-chart-neutral';
        changeIcon=percent>0?'↑':percent<0?'↓':'•';
      }
      const average=months.length?categoryTotal/BigInt(months.length):0n;
      const title=selected?I18n.categoryLabel(selected.name):'Все расходы';
      const icon=selected?this.categoryIcon(selected):'finance';
      const categoryRows=visible.map(item=>{
        const active=item.category.id===selectedId;
        return '<button type="button" class="fin-expense-category'+(active?' active':'')+'" data-exp-category="'+esc(item.category.id)+'" aria-pressed="'+(active?'true':'false')+'">'+
          LGRIcons.glyph(item.category.id==='uncategorized'?'tag':this.categoryIcon(item.category),'fin-category-icon')+
          '<span>'+esc(I18n.categoryLabel(item.category.name))+'</span><b>'+esc(money(item.amount))+'</b></button>';
      }).join('');
      const comparison=totals.filter(item=>item.amount>0n).slice(0,8);
      const comparisonMax=comparison.reduce((max,item)=>item.amount>max?item.amount:max,0n);
      const comparisonHtml=comparison.map(item=>{
        const percent=comparisonMax?Number(item.amount*10000n/comparisonMax)/100:0;
        return '<button type="button" class="fin-expense-compare-row" data-exp-category="'+esc(item.category.id)+'">'+
          '<span class="fin-expense-compare-name">'+esc(I18n.categoryLabel(item.category.name))+'</span>'+
          '<span class="fin-expense-compare-track"><i style="width:'+Math.min(100,percent).toFixed(2)+'%"></i></span>'+
          '<b>'+esc(money(item.amount))+'</b></button>';
      }).join('')||'<div class="empty">Нет расходов по категориям за период</div>';
      const periodOptions=[['3m','3 месяца'],['6m','6 месяцев'],['12m','12 месяцев'],['24m','24 месяца'],['year','Текущий год'],['all','Вся история'],['custom','Произвольный период']];
      const startValue=this.expenseRange==='custom'?(this.expenseFrom||bounds.from):bounds.from;
      const endValue=this.expenseRange==='custom'?(this.expenseTo||bounds.to):bounds.to;
      return '<div class="fin-expense-shell">'+
        '<header class="fin-expense-header"><div><h2>Динамика расходов по категориям</h2><p>Помесячный анализ расходов</p></div><button type="button" class="btn ghost fin-expense-close" data-exp-close aria-label="Закрыть окно">×</button></header>'+
        '<div class="fin-expense-toolbar"><label class="fin-expense-range"><span>Период</span><select class="inp sm" id="finExpenseRange">'+periodOptions.map(([value,label])=>'<option value="'+value+'" '+(this.expenseRange===value?'selected':'')+'>'+label+'</option>').join('')+'</select></label>'+
        '<label class="fin-expense-date"><span>С</span><input class="inp sm" type="month" id="finExpenseFrom" value="'+esc(startValue)+'"></label>'+
        '<label class="fin-expense-date"><span>По</span><input class="inp sm" type="month" id="finExpenseTo" value="'+esc(endValue)+'"></label>'+
        '<label class="chk fin-expense-all"><input type="checkbox" id="finExpenseShowAll" '+(this.expenseShowAllCategories?'checked':'')+'> Показывать все категории</label>'+
        '<span class="fin-expense-period-label">'+esc(bounds.from)+' — '+esc(bounds.to)+'</span></div>'+
        (invalid?'<div class="empty">Укажите корректный период не более 240 месяцев.</div>':
        '<div class="fin-expense-body"><aside class="fin-expense-category-panel"><h3>Категории расходов</h3><button type="button" class="fin-expense-category fin-expense-category-all'+(selectedId==='all'?' active':'')+'" data-exp-category="all" aria-pressed="'+(selectedId==='all'?'true':'false')+'">'+LGRIcons.glyph('analytics','fin-category-icon')+'<span>Все расходы</span><b>'+esc(money(this.expenseSum('all',bounds.from,bounds.to)))+'</b></button><div class="fin-expense-category-list">'+(categoryRows||'<div class="empty">Категории за период не найдены</div>')+'</div></aside>'+
        '<main class="fin-expense-main"><section class="fin-expense-chart-card"><div class="fin-expense-category-title">'+LGRIcons.glyph(icon,'fin-category-icon')+'<div><h3>'+esc(title)+'</h3><span class="muted small">Расходы по месяцам · RUB</span></div></div>'+
        '<div class="fin-expense-stats"><div><small>Итого за период</small><b>'+esc(money(categoryTotal))+'</b></div><div><small>Среднее в месяц</small><b>'+esc(money(average))+'</b></div><div><small>Изменение к предыдущему периоду</small><b class="'+changeClass+'">'+changeIcon+' '+esc(change)+'</b></div></div>'+
        '<div class="fin-expense-chart-wrap">'+this.expenseLineChart(points)+'</div></section>'+
        '<section class="fin-expense-comparison"><h3>Сравнение категорий · топ '+comparison.length+'</h3><div class="fin-expense-comparison-list">'+comparisonHtml+'</div></section></main></div>')+
        '</div>';
    },
    openExpenseAnalytics(){
      this.expenseCategory='all';
      UI.open(this.expenseAnalyticsHtml());
      const modal=$('#modal'),dlg=$('#modal .dlg');
      if(!modal||!dlg)return;
      dlg.classList.add('fin-expense-dialog');
      dlg.innerHTML=this.expenseAnalyticsHtml();
      dlg.addEventListener('click',event=>{
        if(event.target.closest('[data-exp-close]')){UI.close();return;}
        const category=event.target.closest('[data-exp-category]');
        if(category){this.expenseCategory=category.dataset.expCategory||'all';dlg.innerHTML=this.expenseAnalyticsHtml();}
      });
      dlg.addEventListener('change',event=>{
        const target=event.target;
        if(target.id==='finExpenseRange'){
          this.expenseRange=target.value;
          const bounds=this.expenseBounds();
          this.expenseFrom=bounds.from;this.expenseTo=bounds.to;
        }else if(target.id==='finExpenseFrom'){
          this.expenseRange='custom';this.expenseFrom=target.value||this.expenseBounds().from;
        }else if(target.id==='finExpenseTo'){
          this.expenseRange='custom';this.expenseTo=target.value||this.expenseBounds().to;
        }else if(target.id==='finExpenseShowAll'){
          this.expenseShowAllCategories=target.checked;
        }else return;
        dlg.innerHTML=this.expenseAnalyticsHtml();
      });
    },
    render(){
      if(!Store.server||Store.memoryOnly)return '<div class="empty">Финансовый модуль доступен только в режиме локального сервера.</div>';
      if(!this.loaded)return '<div class="card"><p>'+esc(this.error||'Загрузка финансов…')+'</p><button class="btn" data-fin="reload">Повторить</button></div>';
      if(this.screen==='history')return this.historyHtml();
      const a=this.data.accounts,c=this.data.categories,rows=this.monthRows();
      const income=sum(rows.filter(x=>x.kind==='income')),expenses=sum(rows.filter(x=>x.kind==='expense'));
      const main=this.mainAccount(),checkpoint=main&&this.checkpoint(main.id),verified=main&&this.known(main.id);
      const pending=this.pending();
      const summary=main?'<label class="fld" style="margin:8px 0"><span>'+I18n.t('finance.account.main','Основной счёт')+'</span><select class="inp sm" id="finMainAccount">'+options(a.filter(x=>!x.archived),main.id)+'</select></label><div class="row wrap"><div class="fin-total">'+(verified?money(this.balance(main.id)):I18n.t('finance.account.notReconciled','Не сверено'))+'</div><button type="button" class="fin-inline-link" data-fin="reconcile" data-id="'+esc(main.id)+'">'+I18n.t('finance.account.setCurrentBalance','Указать текущий остаток')+'</button></div><div class="muted small">'+(checkpoint?'Сверка '+esc(checkpoint.date)+' · последующие операции учитываются автоматически.':verified?'Расчёт по начальному остатку и операциям.':'Введите сумму, которую сейчас показывает банк. История сохранится.')+'</div>':'<div class="fin-total">—</div><button class="btn primary" data-fin="account">'+I18n.t('finance.account.add','Добавить счёт')+'</button>';
      const review=(this.data.imports||[]).length?'<div class="card fin-import-review"><h3 data-lg-icon="history">'+I18n.t('finance.import.title','История импорта')+' <span class="sub">'+(this.data.imports||[]).length+' исходных строк</span></h3><div class="row wrap"><span>'+I18n.t('finance.import.pending','Требуют сверки:')+' <b>'+pending.length+'</b></span><button class="btn sm" data-fin="review">'+I18n.t('finance.import.review','Открыть исходные строки')+'</button></div><div class="muted small" style="margin-top:7px">Исходные значения сохранены. Отложенные строки не входят в доходы, расходы и остатки.</div></div>':'';

      const expBy=c.map(cat=>({cat,amount:sum(rows.filter(x=>x.kind==='expense'&&x.category_id===cat.id))})).filter(x=>x.amount>0n).sort((a,b)=>a.amount>b.amount?-1:a.amount<b.amount?1:0);
      const visibleAccounts=a.filter(x=>(this.showArchivedAccounts||!x.archived)&&!x.hidden);
      const accountEmpty=a.length
        ?'<div class="empty">'+(a.some(x=>x.hidden&&!x.archived)?'Скрытые счета можно вернуть в Настройки → Учёт финансов.':'Архивные счета скрыты. Покажите их в Настройках → Учёт финансов.')+'</div>'
        :'<div class="empty">Добавьте первый счёт с начальным остатком.</div>';
      const interestCategory=this.interestCategory();
      const accountRows=visibleAccounts.map(x=>{
        const interestAction=!x.archived&&x.account_type==='deposit'&&interestCategory&&!interestCategory.archived
          ?'<div class="fin-account-actions"><button type="button" class="fin-inline-link" data-fin="interest" data-id="'+esc(x.id)+'">'+I18n.t('finance.depositInterest.action','+ Начислить проценты')+'</button></div>'
          :'';
        return '<div class="fin-account-entry"><button type="button" class="fin-account" data-fin="account" data-id="'+esc(x.id)+'"><span>'+esc(x.name)+' <small class="muted">· '+esc(accountTypeLabel(x.account_type||'bank'))+(x.archived?' · архив':'')+'</small>'+'</span><b>'+(this.known(x.id)?money(this.balance(x.id)):'—')+'</b></button>'+interestAction+'</div>';
      }).join('')||accountEmpty;

      return '<div class="fin-workspace">'+(this.error?'<div class="card fin-negative">'+esc(this.error)+' · <button class="btn sm" data-fin="reload">Повторить</button></div>':'')+
        '<div class="card fin-summary"><div class="row wrap"><h3 data-lg-icon="finance" style="flex:1;margin:0">'+I18n.t('finance.section.balance','Текущий остаток · RUB')+'</h3><input class="inp sm" type="month" id="finMonth" aria-label="Месяц" value="'+esc(this.month)+'"></div>'+summary+'<div class="fin-stats"><div><small>'+I18n.t('finance.summary.incomeMonth','Учтённые доходы за месяц')+'</small><b class="fin-positive">'+money(income,true)+'</b></div><div><small>'+I18n.t('finance.summary.expensesMonth','Учтённые расходы за месяц')+'</small><b class="fin-negative">'+money(-expenses)+'</b></div><div><small>'+I18n.t('finance.summary.difference','Разница учтённых операций')+'</small><b>'+money(income-expenses,true)+'</b></div></div><div class="row wrap">'+['expense','income','transfer'].map(k=>'<button class="btn '+(k==='expense'?'primary':'')+'" data-fin="new-op" data-kind="'+k+'" '+(!a.some(x=>!x.archived)||(k==='transfer'&&a.filter(x=>!x.archived).length<2)?'disabled':'')+'>+ '+kindLabel(k)+'</button>').join('')+'</div></div>'+
        '<div class="fin-columns"><div class="card"><h3 data-lg-icon="finance">'+I18n.t('finance.section.accounts','Счета')+' <button class="btn sm" style="margin-left:auto" data-fin="account">+ '+I18n.t('finance.account.shortAdd','Счёт')+'</button></h3>'+accountRows+'<div class="muted small" style="margin:12px 0">'+I18n.t('finance.category.settingsHint','Категории редактируются в разделе «Настройки» → «Учёт финансов».')+'</div><div class="section-title">'+I18n.t('finance.section.expensesByCategory','Расходы по категориям')+'</div>'+ (expBy.map(x=>'<div class="fin-breakdown"><div class="row"><span>'+esc(I18n.categoryLabel(x.cat.name))+'</span><b>'+money(x.amount)+'</b></div><div class="bar"><i style="width:'+Number(x.amount*1000n/expenses)/10+'%;background:var(--bad)"></i></div></div>').join('')||'<div class="muted small">'+I18n.t('finance.operations.noExpenses','Расходов нет')+'</div>')+'</div>'+
        this.operationsPreviewHtml()+'</div>'+this.budgetHtml()+this.analyticsHtml()+review+'</div>';
    },
    categoryPickerClick(e){
      const scope=e.currentTarget;
      const picker=e.target.closest('[data-fin-category-field]');
      if(!picker){
        scope.querySelectorAll('[data-fin-category-field]').forEach(x=>{
          const menu=x.querySelector('.fin-category-menu');
          const trigger=x.querySelector('[data-fin-category-toggle]');
          if(menu)menu.hidden=true;
          if(trigger)trigger.setAttribute('aria-expanded','false');
        });
        return false;
      }
      const toggle=e.target.closest('[data-fin-category-toggle]');
      if(toggle){
        const menu=picker.querySelector('.fin-category-menu');
        const open=menu.hidden;
        scope.querySelectorAll('[data-fin-category-field]').forEach(x=>{
          const otherMenu=x.querySelector('.fin-category-menu');
          const otherTrigger=x.querySelector('[data-fin-category-toggle]');
          if(otherMenu)otherMenu.hidden=true;
          if(otherTrigger)otherTrigger.setAttribute('aria-expanded','false');
        });
        menu.hidden=!open;
        toggle.setAttribute('aria-expanded',String(open));
        if(open)(menu.querySelector('[aria-selected="true"]')||menu.querySelector('[data-fin-category-option]'))?.focus();
        return true;
      }
      const option=e.target.closest('[data-fin-category-option]');
      if(option){
        const input=picker.querySelector('input[type="hidden"]');
        const menu=picker.querySelector('.fin-category-menu');
        const trigger=picker.querySelector('[data-fin-category-toggle]');
        const value=option.dataset.finCategoryOption||'';
        const label=option.dataset.finCategoryLabel||option.textContent.trim();
        const icon=option.dataset.finCategoryIcon||'tag';
        input.value=value;
        picker.querySelectorAll('[data-fin-category-option]').forEach(x=>x.setAttribute('aria-selected',String(x===option)));
        trigger.querySelector('span').textContent=label;
        trigger.setAttribute('aria-label',label);
        const currentIcon=trigger.querySelector('svg.fin-category-icon');
        if(currentIcon)currentIcon.outerHTML=LGRIcons.glyph(icon,'fin-category-icon');
        menu.hidden=true;
        trigger.setAttribute('aria-expanded','false');
        input.dispatchEvent(new Event('change',{bubbles:true}));
        trigger.focus();
        return true;
      }
      return false;
    },
    categoryPickerKeydown(e){
      const trigger=e.target.closest('[data-fin-category-toggle]');
      const option=e.target.closest('[data-fin-category-option]');
      if(!trigger&&!option)return false;
      const picker=e.target.closest('[data-fin-category-field]');
      const menu=picker.querySelector('.fin-category-menu');
      const toggle=picker.querySelector('[data-fin-category-toggle]');
      const items=[...menu.querySelectorAll('[data-fin-category-option]')];
      const focusAt=index=>{
        if(!items.length)return;
        items[Math.max(0,Math.min(items.length-1,index))].focus();
      };
      if(trigger){
        if(!['ArrowDown','ArrowUp','Enter',' '].includes(e.key))return false;
        e.preventDefault();
        if(menu.hidden){
          menu.hidden=false;
          toggle.setAttribute('aria-expanded','true');
          const selected=items.findIndex(x=>x.getAttribute('aria-selected')==='true');
          focusAt(selected>=0?selected:(e.key==='ArrowUp'?items.length-1:0));
        }else{
          const selected=items.findIndex(x=>x.getAttribute('aria-selected')==='true');
          focusAt(selected>=0?selected:0);
        }
        return true;
      }
      const index=items.indexOf(option);
      if(e.key==='ArrowDown'){e.preventDefault();focusAt(index+1);}
      else if(e.key==='ArrowUp'){e.preventDefault();focusAt(index-1);}
      else if(e.key==='Home'){e.preventDefault();focusAt(0);}
      else if(e.key==='End'){e.preventDefault();focusAt(items.length-1);}
      else if(e.key==='Escape'){
        e.preventDefault();
        e.stopPropagation();
        e.stopImmediatePropagation();
        menu.hidden=true;
        toggle.setAttribute('aria-expanded','false');
        toggle.focus();
      }else if(e.key==='Enter'||e.key===' '){e.preventDefault();option.click();}
      else if(e.key==='Tab'){
        menu.hidden=true;
        toggle.setAttribute('aria-expanded','false');
      }else return false;
      return true;
    },
    bind(){
      const root=$('#view');if(!root)return;
      // Category pickers work in both the finance page and the operation dialog.
      root.onclick=e=>{
        if(App.view!=='finance')return;
        const el=e.target.closest('[data-fin]');
        if(!el)return;
        this.handle(el.dataset);
      };
      root.onkeydown=e=>{
        if(App.view==='finance')this.categoryPickerKeydown(e);
      };
      const controls={finMonth:'month',finAccount:'account',finKind:'kind',finCategory:'category',finDateFrom:'dateFrom',finDateTo:'dateTo'};
      for(const [key,field] of Object.entries(controls)){
        const el=$('#'+key);
        if(el)el.onchange=()=>{
          if(field==='month'&&!el.value)return;
          this[field]=el.value;
          if(field==='account'&&el.value)this.allAccounts=false;
          if(this.screen==='history')this.historyPage=1;
          App.renderView();
        };
      }
      const allAccounts=$('#finAllAccounts');
      if(allAccounts)allAccounts.onchange=()=>{this.allAccounts=allAccounts.checked;if(this.allAccounts)this.account='';else if(!this.account)this.account=this.mainAccount()?.id||this.data.accounts.find(x=>!x.archived)?.id||'';this.historyPage=1;App.renderView();};
      const main=$('#finMainAccount');
      if(main)main.onchange=()=>{if(main.value){this.setMain(main.value);App.renderView();}};
      const q=$('#finQuery');
      if(q)q.oninput=()=>{this.query=q.value;this.historyPage=1;this.updateHistoryResults();};
    },
    handle(d){if(d.fin==='show-history'){this.screen='history';if(!this.allAccounts&&!this.account)this.account=this.mainAccount()?.id||this.data.accounts.find(x=>!x.archived)?.id||'';this.historyPage=1;return App.renderView();}if(d.fin==='back-dashboard'){this.screen='dashboard';return App.renderView();}if(d.fin==='history-page'){const page=Number(d.page);if(Number.isInteger(page)&&page>=1){this.historyPage=page;return App.renderView();}return;}if(d.fin==='expense-charts')return this.openExpenseAnalytics();if(d.fin==='xlsx'||d.fin==='pdf')return this.exportReport(d.fin);if(d.fin==='analytics-period'){if(['month','year','all'].includes(d.period)){this.analyticsPeriod=d.period;App.renderView();}return;}if(d.fin==='reconcile')return this.editBalance(get(this.data.accounts,d.id));if(d.fin==='review')return this.review();if(d.fin==='reload')return this.load();if(d.fin==='clear-period'){this.dateFrom='';this.dateTo='';this.historyPage=1;return App.renderView();}if(d.fin==='account')return this.editAccount(get(this.data.accounts,d.id));if(d.fin==='interest'){const account=get(this.data.accounts,d.id),category=this.interestCategory();if(!account||account.archived||account.account_type!=='deposit')return;if(!category||category.archived){toast(I18n.t('finance.depositInterest.categoryUnavailable','Категория «Проценты по вкладам» недоступна. Проверьте настройки категорий доходов.'),'bad');return;}return this.editOperation(null,'income',null,{account_id:account.id,category_id:category.id,note:I18n.t('finance.depositInterest.note','Проценты по вкладу'),title:I18n.t('finance.depositInterest.title','Проценты по вкладу'),hint:I18n.t('finance.depositInterest.hint','Введите сумму, фактически зачисленную банком, и дату зачисления. Не вводите расчётные проценты до их фактического поступления.')});}if(d.fin==='budget'){const category=get(this.data.categories,d.id);if(category)return this.editBudget(category,(this.data.budgets||[]).find(x=>x.period===this.month&&x.category_id===category.id));}if(d.fin==='new-op'||d.fin==='operation')return this.editOperation(get(this.data.operations,d.id),d.kind);},
    async save(kind,payload,button,error){
      button.disabled=true;error.textContent='';
      try{await api('/'+kind,payload);if(button.isConnected)UI.close();if(this.busy)await this.busy;await this.load();toast('Финансовые данные сохранены');}
      catch(e){if(error.isConnected){error.textContent=e.message;button.disabled=false;}else toast(e.message,'bad');}
    },
    modal(title,body,save,remove=null){
      UI.open('<h3 data-lg-icon="finance">'+esc(title)+'</h3>'+body+'<div id="finError" class="small fin-negative" role="alert"></div><div class="actions">'+(remove?'<button class="btn danger" id="finDelete">Удалить</button><span style="flex:1"></span>':'')+'<button class="btn" data-close>Отмена</button><button class="btn primary" id="finSave">Сохранить</button></div>');
      const dlg=$('#modal .dlg');
      if(dlg)dlg.addEventListener('keydown',e=>this.categoryPickerKeydown(e),true);
      const button=$('#finSave'),err=$('#finError');button.onclick=()=>{try{save(button,err);}catch(e){err.textContent=e.message;}};if(remove)$('#finDelete').onclick=()=>remove(button,err);
    },
    editBalance(item){
      if(!item||item.archived)return;
      const cp=this.checkpoint(item.id);
      this.modal('Текущий остаток · '+item.name,'<label class="fld"><span>Фактический остаток на карте сейчас, ₽</span><input id="finActualBalance" class="inp" inputmode="decimal" autofocus placeholder="Введите сумму из банка" value="'+(cp?decimal(this.balance(item.id)):'')+'"></label><p class="muted small">Дата сверки: '+esc(todayISO())+'. Укажите остаток с учётом уже совершённых сегодня платежей. Предыдущая история не изменится, сверка не считается доходом или расходом. Перед сверкой завершите синхронизацию на другом ПК.</p>',(b,e)=>{const amount=cents($('#finActualBalance').value,true);this.setMain(item.id);return this.save('reconcile',{id:item.id,date:todayISO(),amount,revision:cp?.revision},b,e);});
    },
    editAccount(item){
      const x=item||{id:id(),name:'',opening:0,opening_verified:1,account_type:'bank',hidden:0,archived:0};
      const operationCount=item?this.data.operations.filter(o=>o.account_id===x.id||o.target_id===x.id).length:0;
      const hasReconciliation=!!(item&&this.checkpoint(x.id));
      const canDelete=!!item&&operationCount===0&&!hasReconciliation;
      const links=[];
      if(operationCount)links.push('операции: '+operationCount);
      if(hasReconciliation)links.push('сверка фактического остатка');
      const deleteInfo=item?(canDelete?'<div class="muted small">Счёт не используется в операциях и не имеет сверок. Его можно удалить окончательно; начальный остаток также будет удалён.</div>':'<div class="muted small">Физическое удаление недоступно: счёт связан с '+links.join(', ')+'. Чтобы убрать его из рабочего списка, отметьте «В архиве».</div>'):'';
      this.modal(item?'Счёт':'Новый счёт','<label class="fld"><span>Название</span><input id="finName" class="inp" maxlength="120" autofocus value="'+esc(x.name)+'"></label><label class="fld"><span>Назначение счёта</span><select id="finAccountType" class="inp">'+Object.keys(ACCOUNT_TYPE).map(k=>'<option value="'+k+'" '+((x.account_type||'bank')===k?'selected':'')+'>'+accountTypeLabel(k)+'</option>').join('')+'</select></label><label class="fld"><span>Начальный остаток, ₽ (не доход)</span><input id="finOpening" class="inp" inputmode="decimal" value="'+decimal(x.opening)+'"></label><label class="chk"><input type="checkbox" id="finOpeningVerified" '+(x.opening_verified!==0?'checked':'')+'> Начальный остаток подтверждён</label><div class="muted small">Остаток непосредственно перед первой операцией этого счёта, а не текущий банковский остаток.</div><label class="chk"><input type="checkbox" id="finHidden" '+(x.hidden?'checked':'')+'> Скрытый — не показывать на панели счетов</label><label class="chk"><input type="checkbox" id="finArchived" '+(x.archived?'checked':'')+'> В архиве</label>'+deleteInfo,(b,e)=>this.save('accounts',{...x,name:$('#finName').value,opening:cents($('#finOpening').value,true),opening_verified:$('#finOpeningVerified').checked,account_type:$('#finAccountType').value,hidden:$('#finHidden').checked,archived:$('#finArchived').checked},b,e),canDelete?(b,e)=>{if(!window.confirm('Удалить счёт «'+x.name+'» безвозвратно? Его начальный остаток также будет удалён.'))return;this.save('accounts',{id:x.id,revision:x.revision,delete:true},b,e);}:null);
    },
    editBudget(category,item=null){
      const x=item||{id:id(),period:this.month,category_id:category.id,amount:0};
      this.modal('Бюджет · '+category.name,'<div class="muted small">План расходов на '+esc(this.month)+'</div><label class="fld"><span>Плановая сумма, ₽</span><input id="finBudgetAmount" class="inp" inputmode="decimal" autofocus placeholder="0,00" value="'+(item?decimal(x.amount):'')+'"></label><div class="muted small">Фактические расходы будут автоматически сравниваться с этим планом.</div>',
        (b,e)=>this.save('budgets',{...x,period:this.month,category_id:category.id,amount:cents($('#finBudgetAmount').value)},b,e),
        item?(b,e)=>{if(!window.confirm('Удалить план для категории «'+category.name+'» за '+this.month+'?'))return;this.save('budgets',{id:x.id,revision:x.revision,delete:true},b,e);}:null);
    },
    editCategory(item,kind='expense'){
      const x=item||{id:id(),name:'',kind,archived:0};
      const refs=Number(x.usage_count||0)+Number(x.budget_count||0);
      const typeLabel=x.kind==='income'?'Доход':'Расход';
      const info=item?'<div class="muted small">Тип: '+typeLabel+'. '+(Number(x.usage_count||0)?'Операций: '+x.usage_count+'. ':'')+(Number(x.budget_count||0)?'Бюджетов: '+x.budget_count+'. ':'')+(refs?'Используемую категорию можно архивировать, но нельзя удалить.':'Категория пока не используется.')+'</div>':'<div class="muted small">Тип: '+typeLabel+'. Категория будет доступна только для '+(x.kind==='income'?'доходов':'расходов')+'.</div>';
      this.modal(item?'Изменить категорию':'Новая категория',
        '<label class="fld"><span>Название</span><input id="finName" class="inp" maxlength="120" autofocus value="'+esc(x.name)+'"></label>'+info+
        '<label class="chk"><input type="checkbox" id="finArchived" '+(x.archived?'checked':'')+'> В архиве</label>',
        (b,e)=>this.save('categories',{id:x.id,revision:x.revision,name:$('#finName').value,kind:x.kind,archived:$('#finArchived').checked},b,e),
        item&&!refs?(b,e)=>{if(!window.confirm('Удалить категорию «'+x.name+'» безвозвратно?'))return;this.save('categories',{id:x.id,revision:x.revision,delete:true},b,e);}:null);
    },
    editOperation(item,kind='expense',rawRow=null,defaults={}){
      const raw=rawRow?.raw;
      const x=item||{id:id(),kind,date:raw?.date||todayISO(),amount:raw?.amount||0,account_id:defaults.account_id||(raw?this.data.accounts.find(a=>!a.archived&&a.name===raw.account):this.mainAccount())?.id||'',target_id:null,category_id:defaults.category_id||null,node_id:null,note:defaults.note||raw?.note||''};
      const a=this.data.accounts.filter(a=>!a.archived||a.id===x.account_id||a.id===x.target_id);
      const currentCategory=x.category_id?get(this.data.categories,x.category_id):null;
      const legacyCategory=currentCategory&&(currentCategory.archived||currentCategory.kind!==x.kind)?currentCategory:null;
      const cats=this.data.categories.filter(c=>c.kind===x.kind&&!c.archived);
            this.modal(defaults.title||kindLabel(x.kind),(defaults.hint?'<p class="muted small">'+esc(defaults.hint)+'</p>':'')+'<label class="fld"><span>'+I18n.t('finance.field.date','Дата')+'</span><input class="inp" type="date" id="finDate" value="'+esc(x.date)+'"></label><label class="fld"><span>'+I18n.t('finance.field.amount','Сумма, ₽')+'</span><input id="finAmount" class="inp" inputmode="decimal" autofocus placeholder="0,00" value="'+(item||raw?.amount!=null?decimal(x.amount):'')+'"></label><label class="fld"><span>Счёт'+(x.kind==='transfer'?' списания':'')+'</span><select class="inp" id="finSource">'+options(a,x.account_id)+'</select></label>'+(x.kind==='transfer'?'<label class="fld"><span>'+I18n.t('finance.field.targetAccount','Счёт зачисления')+'</span><select class="inp" id="finTarget">'+options(a,x.target_id)+'</select></label>':'<label class="fld"><span>'+I18n.t('finance.field.category','Категория')+'</span>'+(legacyCategory?'<div class="muted small">'+I18n.t('finance.category.keepArchived','Сохранить прежнюю категорию: ')+'«'+esc(legacyCategory.name)+'»</div>':'')+this.categoryPicker('finCat',legacyCategory?'':x.category_id,cats,I18n.t('finance.category.choose','Выберите категорию'))+'</label>')+'<label class="fld"><span>'+I18n.t('finance.field.note','Комментарий')+'</span><textarea class="inp" id="finNote" rows="2" maxlength="2000">'+esc(x.note)+'</textarea></label><label class="fld"><span>'+I18n.t('finance.field.node','Связать с элементом графа (необязательно)')+'</span><select class="inp" id="finNode">'+options(D.nodes(undefined,true).filter(n=>!n.archived||n.id===x.node_id),x.node_id,'Без привязки')+'</select></label>',
        (b,e)=>{const selectedCategory=$('#finCat')?.value||x.category_id||null;if(x.kind==='expense'&&!selectedCategory)throw Error(I18n.t('finance.validation.categoryRequired','Для расхода выберите категорию.'));const op={...x,date:$('#finDate').value,amount:cents($('#finAmount').value),account_id:$('#finSource').value,target_id:$('#finTarget')?.value||null,category_id:x.kind==='transfer'?null:selectedCategory,node_id:$('#finNode').value||null,note:$('#finNote').value};return this.save(rawRow?'resolve':'operations',rawRow?{id:rawRow.id,operation:op}:op,b,e);},
        item?(b,e)=>{if(!window.confirm('Удалить финансовую операцию? Остатки будут пересчитаны.'))return;this.save('operations',{id:x.id,revision:x.revision,delete:true},b,e);}:null);
    },
    importHistory(){
      UI.open('<h3>Импорт финансовой истории</h3><p class="muted small">Выберите подготовленный JSON-пакет импорта LGR. Перед записью создаётся резервная копия. Повторный импорт тех же исходных строк не создаёт дубликаты.</p><input type="file" id="finImportFile" accept=".json,application/json"><div id="finImportPreview" class="small" style="margin-top:10px"></div><div id="finError" class="fin-negative small" role="alert"></div><div class="actions"><button class="btn" data-close>Отмена</button><button id="finImportGo" class="btn primary" disabled>Импортировать</button></div>');
      const file=$('#finImportFile'),go=$('#finImportGo'),preview=$('#finImportPreview'),err=$('#finError');let payload=null,seq=0;
      file.onchange=async()=>{const token=++seq;payload=null;go.disabled=true;err.textContent='';preview.textContent='';
        try{const source=file.files[0];if(!source)return;if(source.size>25*1024*1024)throw Error('Файл слишком большой');const d=JSON.parse(await source.text());if(token!==seq||!go.isConnected)return;if(d.format!=='lifegraph-finance-import'||d.currency!=='RUB'||!Array.isArray(d.rows)||!Array.isArray(d.categories)||!Array.isArray(d.accounts))throw Error('Нужен подготовленный пакет финансового импорта LGR.');
          const n=d.rows.filter(x=>x.operation).length;payload=d;preview.textContent=d.rows.length+' исходных строк · '+n+' операций · '+(d.rows.length-n)+' для сверки · '+d.categories.length+' категорий. Суммы начальных остатков новых счетов не подтверждены.';go.disabled=false;
        }catch(e){if(token===seq)err.textContent=e.message;}};
      go.onclick=async()=>{if(!payload)return;go.disabled=true;file.disabled=true;try{const result=await api('/import',payload);if(go.isConnected)UI.close();if(this.busy)await this.busy;await this.load();toast('Импорт: '+result.added+' операций, '+result.pending+' для сверки, '+result.skipped+' уже сохранено.');}catch(e){if(err.isConnected){err.textContent=e.message;go.disabled=false;file.disabled=false;}else toast(e.message,'bad');}};
    },
    incomeSourceGroups(){
      const pending=this.pendingIncome(),groups=new Map();
      for(const item of pending){
        const label=String(item.raw?.account||'').trim()||'(счёт не указан)';
        const key=norm(label);
        if(!groups.has(key))groups.set(key,{label,count:0,amount:0n,suggestion:''});
        const group=groups.get(key);group.count++;group.amount+=integer(item.raw?.amount);
      }
      for(const group of groups.values()){
        const linked=this.data.imports.filter(x=>x.operation_id&&norm(x.raw?.account)===norm(group.label))
          .map(x=>get(this.data.operations,x.operation_id)?.account_id).filter(Boolean);
        const unique=[...new Set(linked)];
        if(unique.length===1)group.suggestion=unique[0];
        else{
          const direct=this.data.accounts.filter(a=>!a.archived&&norm(a.name)===norm(group.label));
          if(direct.length===1)group.suggestion=direct[0].id;
        }
      }
      return [...groups.values()].sort((a,b)=>a.label.localeCompare(b.label,'ru'));
    },
    mapAndPostIncome(){
      const pending=this.pendingIncome(),groups=this.incomeSourceGroups();
      if(!pending.length)return;
      const fields=groups.map((g,i)=>'<label class="fld"><span>'+esc(g.label)+' · '+g.count+' строк · '+money(g.amount)+'</span><select class="inp" data-income-account="'+i+'">'+options(this.data.accounts.filter(a=>!a.archived),g.suggestion,'Выберите счёт LifeGraph')+'</select></label>').join('');
      UI.open('<h3>Сопоставление счетов для доходов</h3><p class="muted small">В исходном файле тип «Доход» указан у '+(this.data.imports||[]).filter(x=>String(x.raw?.type||'').trim().toLocaleLowerCase('ru-RU')==='доход').length+' строк. Ниже выберите, на какой счёт LifeGraph зачислять каждую группу исходных записей. Предложенные значения основаны на уже проведённых строках; проверьте их перед проведением.</p>'+fields+'<div id="finIncomeMapError" class="fin-negative small" role="alert"></div><div class="actions"><button class="btn" data-close>Отмена</button><button class="btn primary" id="finIncomeMapConfirm">Провести '+pending.length+' доходных строк</button></div>');
      const confirm=$('#finIncomeMapConfirm'),error=$('#finIncomeMapError');
      confirm.onclick=async()=>{
        const account_map={};
        for(let i=0;i<groups.length;i++){
          const select=$('#modal [data-income-account="'+i+'"]');
          if(!select?.value){error.textContent='Не выбран счёт для «'+groups[i].label+'».';return;}
          account_map[groups[i].label]=select.value;
        }
        confirm.disabled=true;error.textContent='';
        try{
          const result=await api('/resolve_income',{account_map});
          if(!await this.load())throw Error(this.error||'Не удалось обновить финансовые данные.');
          this.review();
          const skippedParts=[...Object.entries(result.skipped_by_account||{}).map(([k,v])=>k+': '+v+' (счёт)'),...Object.entries(result.skipped_by_category||{}).map(([k,v])=>k+': '+v+' (категория)')];
          const skippedText=result.skipped?'; осталось без проведения: '+result.skipped+(skippedParts.length?' ('+skippedParts.join(', ')+')':''):'';
          toast('Проведено доходных поступлений: '+result.processed+skippedText+'.');
        }catch(e){error.textContent=e.message;confirm.disabled=false;}
      };
    },
    review(){
      const pending=this.pending(),incomeRows=(this.data.imports||[]).filter(x=>String(x.raw?.type||'').trim().toLocaleLowerCase('ru-RU')==='доход');
      const pendingIncome=this.pendingIncome().length,postedIncome=incomeRows.filter(x=>x.operation_id).length;
      UI.open('<h3>Исходные строки финансового импорта</h3><p class="muted small">Все исходные строки сохранены. Доходные строки можно провести группами после явного сопоставления исходных счетов со счетами LifeGraph.</p><div class="card" style="margin:8px 0"><b>Доходы из импорта</b><div class="fin-stats"><div><small>Всего в источнике</small><b>'+incomeRows.length+'</b></div><div><small>Уже проведено</small><b>'+postedIncome+'</b></div><div><small>Ожидает проведения</small><b>'+pendingIncome+'</b></div></div><button class="btn primary sm" id="finResolveIncome" '+(!pendingIncome?'disabled':'')+'>Сопоставить счета и провести доходы ('+pendingIncome+')</button></div><label class="fld"><span>Показать</span><select id="finReviewMode" class="inp"><option value="pending">Требуют сверки ('+pending.length+')</option><option value="all">Все исходные строки ('+(this.data.imports||[]).length+')</option></select></label><input id="finReviewQuery" class="inp" placeholder="Поиск по дате, категории, сумме или описанию"><div id="finReviewList" class="fin-review-list"></div><div class="actions"><button class="btn" data-close>Закрыть</button></div>');
      const mode=$('#finReviewMode'),query=$('#finReviewQuery'),list=$('#finReviewList');
      const resolveIncome=$('#finResolveIncome');
      if(resolveIncome)resolveIncome.onclick=()=>this.mapAndPostIncome();
      const render=()=>{const q=norm(query.value);const rows=(mode.value==='all'?this.data.imports:pending).filter(x=>!q||norm([x.row_number,x.raw.date,x.raw.category,x.raw.note,x.raw.type,x.raw.account,x.raw.amount==null?'':decimal(x.raw.amount)].join(' ')).includes(q));
        list.innerHTML=rows.map(x=>'<button class="fin-op" type="button" data-row-id="'+esc(x.id)+'"><span class="fin-op-name"><b>Строка '+x.row_number+' · '+esc(x.raw.date||'без даты')+' · '+esc(x.raw.type||'без типа')+'</b><small>'+esc([x.raw.account,x.raw.category,x.raw.note].filter(Boolean).join(' · '))+'</small><small>'+esc(x.reason||(this.data.operations.some(o=>o.id===x.operation_id)?'Проведено':'Операция удалена, источник сохранён'))+'</small></span><strong>'+esc(x.raw.amount==null?'—':money(x.raw.amount))+'</strong></button>').join('')||'<p class="muted small">Нет строк</p>';};
      mode.onchange=render;query.oninput=render;list.onclick=e=>{const el=e.target.closest('[data-row-id]');if(!el)return;const x=get(this.data.imports,el.dataset.rowId);if(!x)return;const op=get(this.data.operations,x.operation_id);if(op)return this.editOperation(op);if(pending.includes(x))this.chooseResolution(x);};render();
    },
    chooseResolution(x){
      UI.open('<h3>Уточнение исходной строки '+x.row_number+'</h3><p>'+esc([x.raw.date,x.raw.type,x.raw.account,x.raw.category,x.raw.note].filter(Boolean).join(' · '))+'</p><p><b>'+esc(x.raw.amount==null?'Сумма не указана':money(x.raw.amount))+'</b></p><p class="muted small">'+esc(x.reason)+'</p><div class="row wrap">'+Object.entries(KIND).map(([k,label])=>'<button class="btn primary" data-resolution="'+k+'">'+label+'</button>').join('')+'</div><label class="fld" style="margin-top:12px"><span>Если это не самостоятельная операция, укажите причину исключения из расчётов</span><input id="finExcludeReason" class="inp" maxlength="400"></label><div id="finError" class="fin-negative small"></div><div class="actions"><button class="btn" id="finReviewBack">Назад</button><button class="btn" id="finExclude">Исключить из расчётов</button></div>');
      $('#modal').querySelectorAll('[data-resolution]').forEach(b=>b.onclick=()=>this.editOperation(null,b.dataset.resolution,x));$('#finReviewBack').onclick=()=>this.review();$('#finExclude').onclick=()=>{const reason=$('#finExcludeReason').value.trim();if(!reason){$('#finError').textContent='Укажите причину';return;}this.save('resolve',{id:x.id,exclude:reason},$('#finExclude'),$('#finError'));};
    },
    async exportReport(format){
      if(!['xlsx','pdf'].includes(format)||!this.loaded)return;
      const params=new URLSearchParams({from:this.dateFrom,to:this.dateTo,account:this.account,all_accounts:this.allAccounts?'1':'0',kind:this.kind,category:this.category,query:this.query});
      try{const response=await fetch('api/finance/report/'+format+'?'+params.toString(),{cache:'no-store'});if(!response.ok){const detail=await response.json().catch(()=>({}));throw Error(detail.error||detail.detail||('HTTP '+response.status));}const blob=await response.blob(),url=URL.createObjectURL(blob),link=document.createElement('a');link.href=url;link.download='lifegraph-finance-'+(this.dateFrom||'start')+'-'+(this.dateTo||'end')+'.'+format;document.body.appendChild(link);link.click();link.remove();setTimeout(()=>URL.revokeObjectURL(url),1000);}catch(error){toast('Не удалось сформировать отчёт: '+error.message,'bad');}
    },
    async search(query){
      const d=await api(),q=norm(query);if(!q)return [];
      const match=s=>norm(s).includes(q);
      const aName=id=>get(d.accounts,id)?.name||'',cName=id=>get(d.categories,id)?.name||'';
      const out=[];
      const add=(kind,x,title,detail,fields)=>{if(match([title,detail,...fields].join(' ')))out.push({kind:'Финансы · '+kind,title,detail,icon:'finance',action:async()=>{if(!Modules.enabled('finance'))return;App.setView('finance');if(!await this.load())return;const y=get(this.data[kind==='Счёт'?'accounts':kind==='Категория'?'categories':'operations'],x.id);if(!y)return toast('Запись не найдена');if(kind==='Счёт')this.editAccount(y);else if(kind==='Категория')this.editCategory(y);else this.editOperation(y);}});};
      d.accounts.forEach(x=>add('Счёт',x,x.name,x.archived?'Архив':'Счёт',[]));
      d.operations.forEach(x=>add('Операция',x,x.kind==='transfer'?aName(x.account_id)+' → '+aName(x.target_id):cName(x.category_id),x.date+' · '+money(x.amount),[x.note,kindLabel(x.kind),aName(x.account_id),D.node(x.node_id)?.title]));
      return out.slice(0,15);
    }
  };
  function exportFile(kind){
    if(!F.loaded)return;
    if(kind==='json')return download(JSON.stringify({format:'lifegraph-finance',version:1,currency:'RUB',...F.data},null,2),'lifegraph-finance-'+todayISO()+'.json','application/json');
    const cell=x=>'"'+String(x??'').replace(/^[=+\-@\t\r\n]/,"'$&").replace(/"/g,'""')+'"';
    const rows=[['Дата','Вид','Сумма RUB','Счёт','Счёт зачисления','Категория','Комментарий','Элемент графа'],...F.filtered().map(x=>[x.date,kindLabel(x.kind),decimal(x.amount),F.accountName(x.account_id),x.target_id?F.accountName(x.target_id):'',x.category_id?F.categoryName(x.category_id):'',x.note,D.node(x.node_id)?.title||''])];
    download('\ufeff'+rows.map(row=>row.map(cell).join(';')).join('\r\n'),'lifegraph-finance-'+F.month+'.csv','text/csv');
  }
  document.addEventListener('click',e=>{
    const pickerToggle=e.target.closest('[data-fin-category-toggle]');
    if(pickerToggle){
      const picker=pickerToggle.closest('.fin-category-picker');
      const menu=picker?.querySelector('.fin-category-menu');
      const opening=!!menu?.hidden;
      document.querySelectorAll('.fin-category-menu').forEach(item=>{
        item.hidden=true;
        item.closest('.fin-category-picker')?.querySelector('[data-fin-category-toggle]')?.setAttribute('aria-expanded','false');
      });
      if(menu&&opening){menu.hidden=false;pickerToggle.setAttribute('aria-expanded','true');}
      return;
    }
    const pickerOption=e.target.closest('[data-fin-category-option]');
    if(pickerOption){
      const picker=pickerOption.closest('.fin-category-picker');
      const selected=picker?.querySelector('input[type="hidden"]');
      const trigger=picker?.querySelector('[data-fin-category-toggle]');
      if(!picker||!selected||!trigger)return;
      selected.value=pickerOption.dataset.finCategoryOption||'';
      const label=pickerOption.dataset.finCategoryLabel||'';
      const icon=pickerOption.dataset.finCategoryIcon||'tag';
      trigger.innerHTML=LGRIcons.glyph(icon,'fin-category-icon')+'<span>'+esc(label)+'</span><span class="fin-category-chevron" aria-hidden="true">▾</span>';
      picker.querySelectorAll('[data-fin-category-option]').forEach(option=>{
        option.setAttribute('aria-selected',option===pickerOption?'true':'false');
      });
      const menu=picker.querySelector('.fin-category-menu');if(menu)menu.hidden=true;
      trigger.setAttribute('aria-expanded','false');
      if(picker.dataset.finCategoryField==='filterCategory'){
        Finance.category=selected.value;
        App.renderView();
      }
      return;
    }
    if(!e.target.closest('.fin-category-picker')){
      document.querySelectorAll('.fin-category-menu').forEach(item=>{
        item.hidden=true;
        item.closest('.fin-category-picker')?.querySelector('[data-fin-category-toggle]')?.setAttribute('aria-expanded','false');
      });
    }
    const setting=e.target.closest('[data-fin-setting]');
    if(setting){
      const item=get(F.data.categories,setting.dataset.id);
      const account=get(F.data.accounts,setting.dataset.id);
      if(setting.dataset.finSetting==='retry-load'){F.error='';F.load();}
      else if(setting.dataset.finSetting==='add-account')F.editAccount(null);
      else if(setting.dataset.finSetting==='edit-account'&&account)F.editAccount(account);
      else if(setting.dataset.finSetting==='delete-account'&&account){
        const operationCount=F.data.operations.filter(o=>o.account_id===account.id||o.target_id===account.id).length;
        const hasReconciliation=!!F.checkpoint(account.id);
        if(operationCount||hasReconciliation){
          toast('Счёт используется в истории или сверках. Переведите его в архив вместо удаления.','bad');
        }else if(window.confirm('Удалить счёт «'+account.name+'» безвозвратно? Начальный остаток также будет удалён.')){
          api('/accounts',{id:account.id,revision:account.revision,delete:true})
            .then(()=>{toast('Счёт удалён');return F.load();})
            .catch(err=>toast(err.message,'bad'));
        }
      }
      else if(setting.dataset.finSetting==='add-category')F.editCategory(null,setting.dataset.kind||'expense');
      else if(setting.dataset.finSetting==='edit-category'&&item)F.editCategory(item);
      else if(setting.dataset.finSetting==='delete-category'&&item&&!Number(item.usage_count||0)&&!Number(item.budget_count||0)){
        if(window.confirm('Удалить категорию «'+item.name+'» безвозвратно?')){
          api('/categories',{id:item.id,revision:item.revision,delete:true}).then(()=>F.load()).then(()=>toast('Категория удалена')).catch(err=>toast(err.message,'bad'));
        }
      }
      return;
    }
    const el=e.target.closest('#toolbar [data-fin]');if(!el||App.view!=='finance')return;
    const kind=el.dataset.fin;if(kind==='reload')F.load();else if(kind==='import')F.importHistory();else exportFile(kind);
  });
  return F;
})();
Modules.register({id:'finance',label:'Учёт финансов',icon:'finance',description:'Счета, доходы, расходы, переводы и категории',serverOnly:true,defaultEnabled:true,view:Finance.view,enter:()=>Finance.load(),settingsHtml:()=>Finance.settingsHtml(),search:q=>Finance.search(q)});
document.addEventListener('keydown',e=>{
  if(e.key==='ArrowDown'&&e.target.closest('[data-fin-category-toggle]')){
    const picker=e.target.closest('.fin-category-picker');
    const menu=picker?.querySelector('.fin-category-menu');
    if(menu){menu.hidden=false;e.target.setAttribute('aria-expanded','true');menu.querySelector('[data-fin-category-option]')?.focus();e.preventDefault();}
    return;
  }
  if(e.key!=='Escape')return;
  const picker=document.activeElement?.closest?.('.fin-category-picker')||document.querySelector('.fin-category-menu:not([hidden])')?.closest('.fin-category-picker');
  if(!picker)return;
  const menu=picker.querySelector('.fin-category-menu');if(menu)menu.hidden=true;
  const trigger=picker.querySelector('[data-fin-category-toggle]');trigger?.setAttribute('aria-expanded','false');trigger?.focus();
});
document.addEventListener('change',e=>{
  const accounts=e.target.closest('#finShowArchivedAccounts');
  if(!accounts)return;
  Finance.showArchivedAccounts=accounts.checked;
  try{localStorage.setItem('lgr.finance.showArchivedAccounts',accounts.checked?'1':'0');}
  catch(err){toast('Настройка действует только до закрытия браузера');}
  if(App.view==='finance')App.renderView();
});
