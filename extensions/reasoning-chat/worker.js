'use strict';

const wait = ms => new Promise(resolve => setTimeout(resolve, ms));
const running = new Set();

async function analyze(message) {
  const url = new URL(message.url);
  const supported = /^https:\/\/(?:chatgpt\.com\/c|chat\.deepseek\.com\/a\/chat\/s)\/[\w-]+$/.test(url.href);
  if (!supported ||
      url.href !== url.origin + url.pathname || typeof message.prompt !== 'string' ||
      !message.prompt.trim() || !/^[a-f0-9-]{36}$/.test(message.id)) {
    throw new Error('Проверьте ссылку на переписку DeepSeek или ChatGPT.');
  }
  if (running.has(url.href)) throw new Error('В этой переписке уже идёт разбор.');
  running.add(url.href);
  try {
    const matches = await chrome.tabs.query({url:url.href});
    const tab = matches[0] || await chrome.tabs.create({url:url.href, active:false});
    for (let i = 0; i < 40; i++) {
      let ready = false;
      try { ready = await chrome.tabs.sendMessage(tab.id, {type:'ready'}); } catch {}
      if (ready) {
        // Never retry delivery after the submit operation has started.
        return await chrome.tabs.sendMessage(tab.id, {...message, type:'submit'});
      }
      await wait(500);
    }
    throw new Error('Откройте указанную переписку, войдите в выбранный чат и обновите вкладку.');
  } finally { running.delete(url.href); }
}

chrome.runtime.onMessageExternal.addListener((message, sender, respond) => {
  if (!sender.url || !['http://127.0.0.1:8774','http://localhost:8774'].includes(new URL(sender.url).origin)
      || sender.frameId !== 0 || message?.type !== 'reasoningChat') return;
  analyze(message).then(respond, error => respond({error:error.message}));
  return true;
});

// Keep the pending extension message alive during a long model response.
chrome.runtime.onMessage.addListener((message, sender, respond) => {
  if (message.type === 'progress' && sender.id === chrome.runtime.id) respond(true);
});
