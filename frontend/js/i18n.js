/* Central UI localization. Russian is the source language; missing keys fall back to their Russian text. */
'use strict';
const I18n = (() => {
  const EN = Object.freeze({
    'nav.reflection':'Reflection',
    'nav.development':'Development',
    'nav.overview':'Overview',
    'nav.knowledge':'Knowledge',
    'nav.today':'Today',
    'nav.graph':'Graph',
    'nav.tree':'Goals & skills',
    'nav.journal':'Journal',
    'nav.metrics':'Metrics',
    'nav.analytics':'Analytics',
    'nav.settings':'Settings',
    'module.finance':'Finance',
    'module.finance.description':'Accounts, income, expenses, transfers and categories',
    'view.reflection':'Reflection',
    'view.development':'Development',
    'view.overview':'Overview',
    'view.knowledge':'Knowledge',
    'view.today':'Today',
    'view.graph':'Graph',
    'view.tree':'Goals & skills',
    'view.journal':'Journal',
    'view.metrics':'Metrics',
    'view.analytics':'Analytics',
    'view.settings':'Settings & data',
    'view.finance':'Finance',
    'finance.account.cash':'Cash',
    'finance.account.bank':'Bank account',
    'finance.account.deposit':'Deposit',
    'finance.account.investment':'Investments',
    'finance.account.property':'Property',
    'finance.account.other':'Other',
    'settings.language.title':'Interface language',
    'settings.language.label':'Language',
    'settings.language.help':'The language is saved in your LifeGraph settings and synchronized with the rest of the settings. Your own records, goal names and custom category names are never rewritten.',
    'language.ru':'Русский',
    'language.en':'English',
    'overview.quickEntry':'Quick entry',
    'overview.quickAction':'Quick action',
    'overview.goals':'Long-term goals',
    'overview.inbox':'Incoming thoughts',
    'overview.inboxDescription':'Long-term direction and thoughts worth revisiting.',
    'finance.kind.expense':'Expense',
    'finance.kind.income':'Income',
    'finance.kind.transfer':'Transfer',
    'finance.toolbar.refresh':'Refresh',
    'finance.toolbar.csv':'Operations CSV',
    'finance.toolbar.json':'Finance JSON',
    'finance.toolbar.import':'Import history',
    'finance.section.balance':'Current balance',
    'finance.section.accounts':'Accounts',
    'finance.section.operations':'Operations',
    'finance.section.budget':'Budget for',
    'finance.section.totals':'Financial summary',
    'finance.field.date':'Date',
    'finance.field.amount':'Amount, ₽',
    'finance.field.account':'Account',
    'finance.field.sourceAccount':'Source account',
    'finance.field.targetAccount':'Destination account',
    'finance.field.note':'Comment',
    'finance.field.node':'Link to a graph item (optional)',
    'finance.field.category':'Category',
    'finance.category.all':'All categories',
    'finance.category.choose':'Choose category',
    'finance.category.none':'No category',
    'finance.category.incomeHint':'Categories are not used for income.',
    'finance.category.keepArchived':'Keep the previous archived category:',
    'finance.category.related':'Category',
    'finance.operations.search':'Search operations',
    'finance.operations.allAccounts':'All accounts',
    'finance.operations.allKinds':'All types',
    'finance.operations.empty':'No operations for the selected period',
    'finance.operation.balanceAfter':'Balance after operation:',
    'finance.operation.transferAfter':'After transfer:',
    'finance.validation.categoryRequired':'Choose a category for an expense.',
    'finance.account.main':'Main account',
    'finance.account.setCurrentBalance':'Set current balance',
    'finance.account.notReconciled':'Not reconciled',
    'finance.account.add':'Add account',
    'finance.account.shortAdd':'Account',
    'finance.import.title':'Import history',
    'finance.import.pending':'Need review:',
    'finance.import.review':'Review source rows',
    'finance.summary.incomeMonth':'Recorded income this month',
    'finance.summary.expensesMonth':'Recorded expenses this month',
    'finance.summary.difference':'Net recorded operations',
    'finance.category.settingsHint':'Edit categories in Settings → Finance.',
    'finance.section.expensesByCategory':'Expenses by category',
    'finance.operations.noExpenses':'No expenses',
    'finance.filter.dateFrom':'Date from',
    'finance.filter.dateTo':'Date to',
    'finance.filter.clearPeriod':'Clear period',
    'finance.field.node':'Link to a graph item (optional)',
    'finance.category.food':'Food',
    'finance.category.children':'Children',
    'finance.category.parents':'Parents',
    'finance.category.fuel':'Fuel',
    'finance.category.household':'Household',
    'finance.category.construction':'Construction',
    'finance.category.utilities':'Utilities',
    'finance.category.clothing':'Clothing',
    'finance.category.health':'Beauty & health',
    'finance.category.pets':'Pets',
    'finance.category.car':'Car maintenance',
    'finance.category.ozon':'OZON',
    'finance.category.gifts':'Entertainment & gifts',
    'finance.category.education':'Self-education',
    'finance.category.internet':'Connectivity & internet',
    'finance.category.services':'Services',
    'finance.category.cashWithdrawal':'Cash withdrawal',
    'finance.category.cash':'Cash',
    'finance.category.adjustment':'Adjustment',
    'finance.category.depositInterest':'Deposit interest',
    'finance.depositInterest.action':'+ Record interest',
    'finance.depositInterest.title':'Deposit interest',
    'finance.depositInterest.note':'Deposit interest',
    'finance.depositInterest.hint':'Enter the amount actually credited by the bank and the credit date. Only record interest after it is credited.',
    'finance.depositInterest.categoryUnavailable':'The “Deposit interest” category is unavailable. Check your income categories.',
  });
  const CATEGORY_KEYS = Object.freeze({
    'питание':'finance.category.food',
    'дети':'finance.category.children',
    'родители':'finance.category.parents',
    'бензин':'finance.category.fuel',
    'бытовые расходы':'finance.category.household',
    'строительство':'finance.category.construction',
    'коммунальные расходы':'finance.category.utilities',
    'одежда':'finance.category.clothing',
    'красота и здоровье':'finance.category.health',
    'дом. животные':'finance.category.pets',
    'ремонт и обслуживание машин':'finance.category.car',
    'ozon':'finance.category.ozon',
    'развлечения и праздники, подарки':'finance.category.gifts',
    'самообразование':'finance.category.education',
    'связь и интернет':'finance.category.internet',
    'услуги':'finance.category.services',
    'вывод в наличные':'finance.category.cashWithdrawal',
    'наличные':'finance.category.cash',
    'корректировка':'finance.category.adjustment',
    'проценты по вкладам':'finance.category.depositInterest'
  });
  const language = () => {
    const value = typeof D !== 'undefined' ? D.s?.settings?.language : 'ru';
    return value === 'en' ? 'en' : 'ru';
  };
  const locale = () => language() === 'en' ? 'en-US' : 'ru-RU';
  const t = (key, fallback, values) => {
    const source = language() === 'en' ? EN[key] : null;
    let value = source || fallback || key;
    if (values && typeof values === 'object') {
      value = String(value).replace(/\{([A-Za-z0-9_]+)\}/g, (match, name) =>
        Object.prototype.hasOwnProperty.call(values, name) ? String(values[name]) : match);
    }
    return value;
  };
  const categoryLabel = name => {
    const source = String(name ?? '');
    const key = CATEGORY_KEYS[source.trim().toLocaleLowerCase('ru-RU')];
    return key ? t(key, source) : source;
  };
  const formatDate = (value, options={day:'numeric',month:'short',year:undefined}) => {
    if (!value) return '—';
    const match = String(value).match(/^(\d{4})-(\d{2})-(\d{2})$/);
    const date = match ? new Date(Number(match[1]),Number(match[2])-1,Number(match[3])) : new Date(value);
    return Number.isNaN(date.getTime()) ? String(value) : new Intl.DateTimeFormat(locale(),options).format(date);
  };
  const formatNumber = (value, options={}) => new Intl.NumberFormat(locale(),options).format(value);
  const formatCurrency = (value, currency='RUB') => new Intl.NumberFormat(locale(),{style:'currency',currency}).format(value);
  const apply = (root=document) => {
    if (typeof document !== 'undefined') document.documentElement.lang = language() === 'en' ? 'en' : 'ru';
    root.querySelectorAll?.('[data-i18n]').forEach(el => { el.textContent = t(el.dataset.i18n,el.dataset.i18nFallback||el.textContent); });
    root.querySelectorAll?.('[data-i18n-title]').forEach(el => { el.title = t(el.dataset.i18nTitle,el.title); });
    root.querySelectorAll?.('[data-i18n-placeholder]').forEach(el => { el.placeholder = t(el.dataset.i18nPlaceholder,el.placeholder); });
    root.querySelectorAll?.('[data-i18n-aria-label]').forEach(el => { el.setAttribute('aria-label',t(el.dataset.i18nAriaLabel,el.getAttribute('aria-label')||'')); });
  };
  return Object.freeze({language,locale,t,categoryLabel,formatDate,formatNumber,formatCurrency,apply});
})();
