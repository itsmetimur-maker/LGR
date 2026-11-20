'use strict';

const wait = ms => new Promise(resolve => setTimeout(resolve, ms));
let pending = false;

async function submit({url, prompt, id}) {
  if (location.origin + location.pathname !== url) throw new Error('Открыта другая переписка.');
  const editor = document.querySelector('#prompt-textarea');
  if (!editor) throw new Error('Поле ввода недоступно. Проверьте вход в ChatGPT.');
  if (document.querySelector('[data-testid="stop-button"]') ||
      (editor.value || editor.innerText || '').trim() ||
      document.querySelector('[data-testid*="remove-file"], [data-testid="composer-attachment"]')) {
    throw new Error('Чат занят или содержит черновик. Завершите работу в этой переписке.');
  }
  editor.focus();
  if (!document.execCommand('insertText', false, prompt)) throw new Error('Браузер не вставил промпт.');
  const deadline = Date.now() + 6000;
  let send;
  while (!(send = document.querySelector('[data-testid="send-button"]:enabled')) && Date.now() < deadline) await wait(150);
  if (!send || location.origin + location.pathname !== url ||
      !(editor.value || editor.innerText || '').includes(id)) {
    throw new Error('Промпт не отправлен. Проверьте черновик в чате.');
  }
  send.click();
  const until = Date.now() + 180000;
  while (Date.now() < until) {
    await wait(750);
    if (location.origin + location.pathname !== url) throw new Error('Переписка сменилась во время разбора.');
    const turns = [...document.querySelectorAll('[data-message-author-role]')];
    const index = turns.findIndex(t => t.dataset.messageAuthorRole === 'user' && t.textContent.includes(id));
    if (index < 0) continue;
    for (const turn of turns.slice(index + 1)) {
      if (turn.dataset.messageAuthorRole === 'user') break;
      if (turn.dataset.messageAuthorRole !== 'assistant') continue;
      const code = turn.querySelector('pre code');
      const raw = code?.textContent || turn.innerText;
      try {
        const data = JSON.parse(raw.trim());
        if (data.id === id) return {data};
      } catch {}
    }
  }
  throw new Error('Ответ нужного формата не получен. Проверьте переписку в ChatGPT.');
}

chrome.runtime.onMessage.addListener((message, sender, respond) => {
  if (sender.id !== chrome.runtime.id) return;
  if (message.type === 'ready') { respond(true); return; }
  if (message.type !== 'submit') return;
  if (pending) { respond({error:'Переписка занята.'}); return; }
  pending = true;
  const heartbeat = setInterval(() => chrome.runtime.sendMessage({type:"progress"}).catch(() => {}), 15000);
  submit(message).then(respond, error => respond({error:error.message})).finally(() => { clearInterval(heartbeat); pending = false; });
  return true;
});
