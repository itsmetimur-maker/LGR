'use strict';

/* Локальная парольная защита. Токен живёт только в памяти вкладки:
   после F5 он исчезает, поэтому новая загрузка всегда требует входа. */
const AuthGate = {
  token: null,
  enabled: false,
  locked: false,
  channel: null,
  nativeFetch: window.fetch.bind(window),

  initChannel(){
    if (this.channel || typeof BroadcastChannel === 'undefined') return;
    this.channel = new BroadcastChannel('lifegraph-auth-control');
    this.channel.addEventListener('message', event => {
      const type = event.data?.type;
      if (type === 'enable' || type === 'lock') {
        this.enabled = true;
        this.forceLock(false);
      } else if (type === 'disabled') {
        this.enabled = false;
        this.token = null;
        this.locked = false;
        this.hideGate();
        if (typeof App !== 'undefined' && !App.started) App.start();
      }
    });
  },

  installFetch(){
    const original = this.nativeFetch;
    window.fetch = (input, init = {}) => {
      const rawUrl = typeof input === 'string' ? input : input.url;
      let url;
      try { url = new URL(rawUrl, location.href); } catch(e) { url = null; }
      const isApi = !!url && url.pathname.startsWith('/api/');
      let options = init;
      if (isApi && this.token) {
        const headers = new Headers(input instanceof Request ? input.headers : undefined);
        new Headers(init.headers || {}).forEach((value, key) => headers.set(key, value));
        headers.set('X-LGR-Session', this.token);
        options = {...init, headers};
      }
      return original(input, options).then(async response => {
        if (isApi && response.status === 401 && !url.pathname.startsWith('/api/auth/')) {
          // A different tab may have enabled protection without BroadcastChannel support.
          if (!this.enabled) {
            try {
              const statusResponse = await this.nativeFetch('api/auth/status', {cache:'no-store'});
              const status = statusResponse.ok ? await statusResponse.json() : null;
              this.enabled = status?.enabled === true;
            } catch(e) {}
          }
          if (this.enabled) this.forceLock();
        }
        return response;
      });
    };
  },

  async bootstrap(){
    this.initChannel();
    if (location.protocol === 'file:') return true;
    try {
      const response = await this.nativeFetch('api/auth/status', {cache:'no-store'});
      if (!response.ok) return true;
      const status = await response.json();
      this.enabled = status.enabled === true;
      this.token = null;
      if (!this.enabled) return true;
      this.locked = true;
      this.showGate();
      return false;
    } catch(e) {
      // App.start() will show the usual server connection error.
      return true;
    }
  },

  async status(){
    const response = await fetch('api/auth/status', {cache:'no-store'});
    if (!response.ok) throw new Error('Не удалось получить состояние защиты.');
    return response.json();
  },

  async post(path, payload){
    const response = await fetch(path, {
      method:'POST',
      headers:{'Content-Type':'application/json'},
      body:JSON.stringify(payload || {})
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(data.error || ('Ошибка запроса: HTTP ' + response.status));
    return data;
  },

  async login(){
    const input = document.getElementById('lgrAuthPassword');
    const button = document.getElementById('lgrAuthSubmit');
    const error = document.getElementById('lgrAuthError');
    const password = input?.value || '';
    if (!password) {
      if (error) error.textContent = 'Введите пароль.';
      input?.focus();
      return;
    }
    if (button) button.disabled = true;
    if (error) error.textContent = '';
    try {
      const result = await this.post('api/auth/login', {password});
      this.token = result.token;
      this.enabled = true;
      this.locked = false;
      this.hideGate();
      if (typeof App !== 'undefined') {
        if (!App.started) await App.start();
        else { App.renderView(); App.renderPanel(); App.renderFoot(); }
      }
    } catch(e) {
      if (error) error.textContent = e.message;
      if (input) { input.select(); input.focus(); }
    } finally {
      if (button) button.disabled = false;
    }
  },

  async enable(password, confirmation){
    const result = await this.post('api/auth/setup', {password, confirmation});
    this.token = result.token;
    this.enabled = true;
    this.locked = false;
    this.channel?.postMessage({type:'enable'});
  },

  async changePassword(currentPassword, password, confirmation){
    const result = await this.post('api/auth/change-password', {
      currentPassword, password, confirmation
    });
    this.token = result.token;
    this.enabled = true;
    this.channel?.postMessage({type:'lock'});
  },

  async disable(password){
    await this.post('api/auth/disable', {password});
    this.token = null;
    this.enabled = false;
    this.locked = false;
    this.channel?.postMessage({type:'disabled'});
  },

  lock(){
    if (!this.enabled || !this.token || this.locked) return;
    const token = this.token;
    // Lock the UI immediately; the request revokes every session server-side.
    this.token = null;
    this.locked = true;
    this.showGate();
    this.channel?.postMessage({type:'lock'});
    this.nativeFetch('api/auth/lock', {
      method:'POST',
      headers:{'X-LGR-Session':token},
      keepalive:true
    }).catch(() => {});
  },

  forceLock(broadcast = true){
    if (!this.enabled) return;
    this.token = null;
    this.locked = true;
    this.showGate();
    if (broadcast) this.channel?.postMessage({type:'lock'});
  },

  showGate(){
    let gate = document.getElementById('lgrAuthGate');
    if (!gate) {
      gate = document.createElement('div');
      gate.id = 'lgrAuthGate';
      document.body.appendChild(gate);
    }
    gate.innerHTML = '<section class="auth-gate-panel" role="dialog" aria-modal="true" aria-labelledby="lgrAuthTitle">' +
      '<div class="auth-gate-brand">LifeGraph</div>' +
      '<h1 id="lgrAuthTitle">Вход в систему</h1>' +
      '<p class="muted">Введите пароль, чтобы открыть личную модель LifeGraph.</p>' +
      '<form id="lgrAuthForm">' +
      '<label class="fld"><span>Пароль</span><input id="lgrAuthPassword" class="inp" type="password" autocomplete="current-password" required autofocus></label>' +
      '<div id="lgrAuthError" class="auth-gate-error" role="alert"></div>' +
      '<button id="lgrAuthSubmit" class="btn primary auth-gate-submit" type="submit">Войти</button>' +
      '</form><div class="small muted auth-gate-hint">Ctrl+Shift+U — перейти к вводу пароля</div></section>';
    gate.hidden = false;
    const form = document.getElementById('lgrAuthForm');
    form.addEventListener('submit', event => {
      event.preventDefault();
      this.login();
    });
    setTimeout(() => document.getElementById('lgrAuthPassword')?.focus(), 0);
  },

  hideGate(){
    const gate = document.getElementById('lgrAuthGate');
    if (gate) gate.remove();
  },

  handleShortcut(event){
    const modifier = (event.ctrlKey || event.metaKey) && event.shiftKey && !event.altKey;
    if (!modifier) return false;
    if (event.code === 'KeyL' && this.enabled && this.token && !this.locked) {
      event.preventDefault();
      if (!event.repeat) this.lock();
      return true;
    }
    if (event.code === 'KeyU' && this.locked) {
      event.preventDefault();
      document.getElementById('lgrAuthPassword')?.focus();
      return true;
    }
    return false;
  }
};

AuthGate.installFetch();

// Browser back/forward cache must not restore an already-unlocked view.
window.addEventListener('pagehide', event => {
  if (event.persisted && AuthGate.enabled && AuthGate.token) AuthGate.lock();
});
window.addEventListener('pageshow', event => {
  if (event.persisted && AuthGate.enabled) AuthGate.forceLock();
});
