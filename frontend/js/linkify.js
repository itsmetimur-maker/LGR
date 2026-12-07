/* Автоматические ссылки в отображаемом тексте LifeGraph.
   Содержимое данных не меняется: преобразуются только текстовые узлы DOM. */
(() => {
  'use strict';

  const URL_PATTERN = /https?:\/\/[^\s<>"'\x60]+/giu;
  const SKIP_TAGS = new Set([
    'A', 'BUTTON', 'CODE', 'PRE', 'KBD', 'SAMP', 'SCRIPT', 'STYLE',
    'TEXTAREA', 'INPUT', 'SELECT', 'OPTION', 'NOSCRIPT', 'SVG',
    'IFRAME', 'CANVAS', 'TEMPLATE'
  ]);

  function splitTrailingPunctuation(candidate) {
    let end = candidate.length;
    while (end && /[.,!?;:…،。»”’]/u.test(candidate[end - 1])) end--;

    const pairs = [['(', ')'], ['[', ']'], ['{', '}']];
    let changed = true;
    while (changed && end) {
      changed = false;
      for (const [open, close] of pairs) {
        if (candidate[end - 1] !== close) continue;
        const value = candidate.slice(0, end);
        const openCount = value.split(open).length - 1;
        const closeCount = value.split(close).length - 1;
        if (closeCount > openCount) {
          end--;
          changed = true;
          break;
        }
      }
    }

    return {
      url: candidate.slice(0, end),
      trailing: candidate.slice(end)
    };
  }

  function safeHref(value) {
    try {
      const parsed = new URL(value);
      if (!['http:', 'https:'].includes(parsed.protocol)) return null;
      if (!parsed.hostname || parsed.username || parsed.password) return null;
      return parsed.href;
    } catch {
      return null;
    }
  }

  function isInsideSkippedElement(node) {
    for (let element = node.parentElement; element; element = element.parentElement) {
      if (SKIP_TAGS.has(element.tagName) || element.isContentEditable ||
          element.hasAttribute('data-no-linkify')) return true;
    }
    return false;
  }

  function linkifyTextNode(node) {
    if (!node || node.nodeType !== Node.TEXT_NODE || isInsideSkippedElement(node)) return;

    const value = node.nodeValue || '';
    URL_PATTERN.lastIndex = 0;
    const matches = [...value.matchAll(URL_PATTERN)];
    if (!matches.length) return;

    const fragment = document.createDocumentFragment();
    let cursor = 0;
    let changed = false;

    for (const match of matches) {
      const start = match.index ?? 0;
      const parts = splitTrailingPunctuation(match[0]);
      const href = safeHref(parts.url);
      if (!href) continue;

      if (start > cursor) fragment.append(document.createTextNode(value.slice(cursor, start)));

      const anchor = document.createElement('a');
      anchor.className = 'auto-link';
      anchor.href = href;
      anchor.target = '_blank';
      anchor.rel = 'noopener noreferrer';
      anchor.textContent = parts.url;
      anchor.title = 'Открыть ссылку в новой вкладке';
      // Не запускаем действие строки журнала, если ссылка находится внутри неё.
      anchor.addEventListener('click', event => event.stopPropagation());
      fragment.append(anchor);

      if (parts.trailing) fragment.append(document.createTextNode(parts.trailing));
      cursor = start + match[0].length;
      changed = true;
    }

    if (!changed) return;
    if (cursor < value.length) fragment.append(document.createTextNode(value.slice(cursor)));
    node.parentNode?.replaceChild(fragment, node);
  }

  function linkifyTree(root) {
    if (root.nodeType === Node.TEXT_NODE) {
      linkifyTextNode(root);
      return;
    }
    if (root.nodeType !== Node.ELEMENT_NODE && root.nodeType !== Node.DOCUMENT_FRAGMENT_NODE) return;

    const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    const nodes = [];
    while (walker.nextNode()) nodes.push(walker.currentNode);
    nodes.forEach(linkifyTextNode);
  }

  function activateCompactRecord(event) {
    if (event.key !== 'Enter' && event.key !== ' ') return;
    const element = event.target;
    if (!(element instanceof HTMLElement) ||
        !element.matches('.record-text[role="button"][data-act]')) return;
    event.preventDefault();
    element.click();
  }

  function start() {
    const root = document.body;
    if (!root) return;

    linkifyTree(root);
    if (typeof MutationObserver !== 'undefined') {
      const observer = new MutationObserver(records => {
        for (const record of records) {
          if (record.type === 'characterData') {
            linkifyTextNode(record.target);
          } else {
            for (const node of record.addedNodes) linkifyTree(node);
          }
        }
      });
      observer.observe(root, {childList: true, subtree: true, characterData: true});
    }
    document.addEventListener('keydown', activateCompactRecord);
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', start, {once: true});
  } else {
    start();
  }
})();