/* Thought Development: durable, single-parent branching history for Reflection. */
(function () {
  'use strict';

  const FORK_KINDS = new Set(['hypothesis', 'conclusion', 'result', 'merge']);
  const EVENT_TYPES = [
    ['reflection', 'Размышление'],
    ['question', 'Вопрос'],
    ['hypothesis', 'Гипотеза'],
    ['conclusion', 'Вывод'],
    ['experiment', 'Эксперимент'],
    ['result', 'Результат'],
  ];
  const EVENT_LABELS = {
    origin: 'Исходная мысль', reflection: 'Размышление', question: 'Вопрос',
    hypothesis: 'Гипотеза', conclusion: 'Вывод', experiment: 'Эксперимент',
    result: 'Результат', merge: 'Слияние', ai_suggestion: 'Предложение ИИ'
  };
  // Original semantic palette for thought-development event cards.
  const EVENT_PALETTE = {
    origin:        {background:'#EAF1FB', border:'#668DC6'},
    reflection:    {background:'#F0F2F5', border:'#8B97A5'},
    question:      {background:'#E9F5F5', border:'#54A0A2'},
    hypothesis:    {background:'#FFF4DF', border:'#D4A04A'},
    experiment:    {background:'#F1ECF8', border:'#977CBE'},
    result:        {background:'#EAF4EA', border:'#75A578'},
    conclusion:    {background:'#E8F4F0', border:'#479B89'},
    merge:         {background:'#EAF0F7', border:'#8095B1'},
    ai_suggestion: {background:'#F2EDF7', border:'#A08AB8'}
  };
  const EVENT_ICONS = {
    origin: 'discovery',
    reflection: 'reflection',
    question: 'help',
    hypothesis: 'discovery',
    experiment: 'analytics',
    result: 'action',
    conclusion: 'goal',
    merge: 'graph',
    ai_suggestion: 'ai'
  };
  const EVENT_NODE_TYPES = {
    origin: 'origin', reflection: 'reflection', question: 'question',
    hypothesis: 'hypothesis', conclusion: 'conclusion', experiment: 'experiment',
    result: 'result', merge: 'merge', ai_suggestion: 'ai'
  };
  const eventNodeClass = kind => 'td-node-type-' + (EVENT_NODE_TYPES[kind] || 'other');
  const STATUS_LABELS = {
    active: 'Активна', paused: 'Приостановлена',
    archived: 'В архиве', deleted: 'Удалена'
  };
  const clip = (value, limit = 64) => {
    const s = String(value || '').trim().replace(/\s+/g, ' ');
    return s.length > limit ? s.slice(0, limit - 1).trimEnd() + '…' : s;
  };
  const escape = value => esc(String(value ?? ''));
  const now = () => Date.now();
  const id = prefix => uid(prefix);
  const ownBranches = thoughtId => (D.s.thoughtBranches || []).filter(x => x.thoughtId === thoughtId);
  const ownEvents = thoughtId => (D.s.thoughtEvents || []).filter(x => x.thoughtId === thoughtId);

  const TD = {
    thoughtId: null,
    branchId: null,
    eventId: null,
    mode: 'graph',
    zoom: 1,

    currentItem() {
      return thoughtLibraryItems().find(x => x.id === Views.reflection.selected) || null;
    },

    branch(thoughtId, branchId) {
      return ownBranches(thoughtId).find(x => x.id === branchId) || null;
    },

    // Hide deleted branches and all descendants under a deleted ancestor.
    // Persistent branch and event records are retained.
    visibleBranches(thoughtId) {
      const branches = ownBranches(thoughtId);
      const byId = new Map(branches.map(branch => [branch.id, branch]));
      return branches.filter(branch => {
        if (branch.status === 'deleted') return false;
        let parentId = branch.parentBranchId || null;
        const seen = new Set([branch.id]);
        while (parentId) {
          if (seen.has(parentId)) return false;
          seen.add(parentId);
          const parent = byId.get(parentId);
          if (!parent || parent.status === 'deleted') return false;
          parentId = parent.parentBranchId || null;
        }
        return true;
      });
    },

    deletedBranchesPanel(item, deletedBranches) {
      if (!deletedBranches.length) return '';
      const rows = [...deletedBranches]
        .sort((a, b) => (b.updated || b.created || 0) - (a.updated || a.created || 0))
        .map(branch => {
          const count = ownEvents(item.id).filter(x => x.branchId === branch.id).length;
          return '<div class="td-deleted-branch-row">' +
            '<div class="td-deleted-branch-info"><strong>' + escape(branch.title) + '</strong>' +
            '<div class="small muted">' + (branch.parentBranchId ? 'Дочерняя ветка' : 'Основная линия') +
            ' · ' + count + ' этапов · удалена</div></div>' +
            '<button type="button" class="btn sm" data-td-restore="' + escape(branch.id) + '">Восстановить</button>' +
          '</div>';
        }).join('');
      return '<section class="card td-deleted-branches">' +
        '<h3>Удалённые ветки · ' + deletedBranches.length + '</h3>' +
        '<p class="small muted">История сохранена. Восстановление вернёт ветку и необходимые родительские ветки в граф и дерево.</p>' +
        rows +
      '</section>';
    },

    restoreBranch(item, branch) {
      if (!item || !branch) return;
      const all = ownBranches(item.id);
      if (!all.some(x => x.id === branch.id)) return;
      const byId = new Map(all.map(x => [x.id, x]));
      const restoreIds = new Set();
      const seen = new Set();
      let current = branch;
      while (current && !seen.has(current.id)) {
        seen.add(current.id);
        if (current.status === 'deleted') restoreIds.add(current.id);
        current = current.parentBranchId ? byId.get(current.parentBranchId) : null;
      }
      if (!restoreIds.size) return;
      const stamp = now();
      Store.change('Восстановлена ветка «' + branch.title + '»', s => {
        for (const candidate of s.thoughtBranches) {
          if (candidate.thoughtId === item.id && restoreIds.has(candidate.id)) {
            candidate.status = 'active';
            candidate.updated = stamp;
          }
        }
      }, {kind:'thoughtDevelopment'});
      this.branchId = branch.id;
      this.eventId = null;
      App.renderView();
      toast('Ветка восстановлена. История сохранена.', null, true);
    },

    thoughtSelector(item) {
      const options = [...thoughtLibraryItems()]
        .sort((a, b) => (b.t || 0) - (a.t || 0))
        .map(x => '<option value="' + escape(x.id) + '" ' + (x.id === item.id ? 'selected' : '') + '>' +
          escape(clip(x.text, 72)) + '</option>').join('');
      return '<label class="td-thought-picker"><span>Мысль</span><select id="td-thought-select" class="inp">' +
        options + '</select></label>';
    },

    branchEvents(thoughtId, branch) {
      if (!branch) return [];
      const events = ownEvents(thoughtId).filter(x => x.branchId === branch.id);
      let parentId = branch.parentBranchId ? branch.forkEventId : null;
      const chain = [];
      const seen = new Set();
      while (true) {
        const next = events.find(x => (x.parentEventId ?? null) === parentId);
        if (!next || seen.has(next.id)) break;
        chain.push(next);
        seen.add(next.id);
        parentId = next.id;
      }
      return chain;
    },

    // Full chronological path of a branch: inherited history through the fork point,
    // followed by the events authored inside the selected branch.
    branchLineageEvents(thoughtId, branch, seen = new Set()) {
      if (!branch || seen.has(branch.id)) return [];
      const nextSeen = new Set(seen);
      nextSeen.add(branch.id);
      const own = this.branchEvents(thoughtId, branch);
      if (!branch.parentBranchId) return own;
      const parent = this.branch(thoughtId, branch.parentBranchId);
      if (!parent || parent.status === 'deleted') return own;
      const parentHistory = this.branchLineageEvents(thoughtId, parent, nextSeen);
      const forkIndex = parentHistory.findIndex(event => event.id === branch.forkEventId);
      const inherited = forkIndex >= 0 ? parentHistory.slice(0, forkIndex + 1) : [];
      return inherited.concat(own);
    },

    branchReader(item, branch) {
      if (!item || !branch) return '';
      const ownChain = this.branchEvents(item.id, branch);
      const ownIds = new Set(ownChain.map(event => event.id));
      const history = this.branchLineageEvents(item.id, branch);
      const inheritedCount = history.filter(event => !ownIds.has(event.id)).length;
      const forkEvent = branch.parentBranchId
        ? ownEvents(item.id).find(event => event.id === branch.forkEventId)
        : null;
      const parent = branch.parentBranchId
        ? this.branch(item.id, branch.parentBranchId)
        : null;
      const rows = history.map(event => {
        const inherited = !ownIds.has(event.id);
        const palette = EVENT_PALETTE[event.kind] || EVENT_PALETTE.reflection;
        const source = event.sourceBranchId ? this.branch(item.id, event.sourceBranchId) : null;
        return '<article class="td-reader-event' + (inherited ? ' is-inherited' : '') +
          '" style="border-left-color:' + palette.border + '">' +
          '<div class="td-reader-event-meta">' +
            '<span class="td-reader-event-kind" style="color:' + palette.border + '">' +
              escape(EVENT_LABELS[event.kind] || event.kind) + '</span>' +
            '<span class="td-reader-event-origin">' +
              (inherited ? 'Унаследовано' : (branch.parentBranchId ? 'Этап этой ветки' : 'Этап основной линии')) +
            '</span>' +
            '<time>' + escape(new Date(event.created || 0).toLocaleString('ru-RU')) + '</time>' +
          '</div>' +
          '<strong class="td-reader-event-title">' + escape(event.title) + '</strong>' +
          '<div class="td-reader-event-text">' + escape(event.text) + '</div>' +
          (source ? '<div class="td-reader-event-source">Источник слияния: ' + escape(source.title) + '</div>' : '') +
        '</article>';
      }).join('');
      const forkDescription = forkEvent
        ? 'Ответвление от «' + escape(parent?.title || 'родительская ветка') +
          '» · точка: «' + escape(forkEvent.title) + '»'
        : 'Основная линия';
      return '<aside class="td-branch-reader" aria-label="Содержание выбранной ветки">' +
        '<header class="td-branch-reader-heading">' +
          '<div><div class="small muted">Содержание выбранной ветки</div>' +
            '<h3>' + escape(branch.title) + '</h3>' +
            '<div class="small muted">' + forkDescription + '</div></div>' +
          '<span class="td-branch-reader-count">' + inheritedCount + ' унаследовано · ' +
            ownChain.length + ' собственных</span>' +
        '</header>' +
        '<div class="td-branch-reader-list">' +
          (rows || '<p class="muted small">В этой ветке пока нет записанных этапов.</p>') +
        '</div></aside>';
    },

    head(thoughtId, branch) {
      const chain = this.branchEvents(thoughtId, branch);
      return chain.length ? chain[chain.length - 1].id : (branch?.forkEventId || null);
    },

    ensureSelection(item) {
      if (!item) return;
      if (this.thoughtId !== item.id) {
        this.thoughtId = item.id;
        this.branchId = null;
        this.eventId = null;
      }
      const branches = this.visibleBranches(item.id);
      if (!branches.length) {
        this.branchId = null;
        this.eventId = null;
        return;
      }
      let selected = this.branch(item.id, this.branchId);
      if (!selected || !branches.some(x => x.id === selected.id)) {
        selected = branches.find(x => !x.parentBranchId && x.status === 'active')
          || branches.find(x => x.status === 'active')
          || branches.find(x => !x.parentBranchId)
          || branches[0];
        this.branchId = selected.id;
      }
      const chain = this.branchEvents(item.id, selected);
      if (!chain.some(x => x.id === this.eventId)) {
        this.eventId = chain.at(-1)?.id || selected.forkEventId || null;
      }
    },

    createRoot(item) {
      if (!item || ownBranches(item.id).some(x => !x.parentBranchId)) return;
      const stamp = now(), branchId = id('tbr'), eventId = id('tev');
      const marker = 'Рефлексия · Inbox ' + item.id;
      const historical = (D.s.discoveries || [])
        .filter(x => x.source === marker || ExternalAI.isSource(x.source, marker))
        .sort((a, b) => (a.t || 0) - (b.t || 0));
      Store.change('Начато развитие мысли', s => {
        s.thoughtBranches.push({
          id: branchId, thoughtId: item.id, parentBranchId: null, forkEventId: null,
          title: 'Основная линия', description: '', status: 'active', created: stamp, updated: stamp
        });
        const originTime = item.t || stamp;
        s.thoughtEvents.push({
          id: eventId, thoughtId: item.id, branchId, parentEventId: null,
          kind: 'origin', title: 'Исходная мысль', text: item.text,
          author: 'user', sourceBranchId: null, sourceEventId: null,
          created: originTime, updated: originTime
        });
        let previous = eventId, eventTime = originTime;
        historical.forEach(saved => {
          eventTime = Math.max(eventTime + 1, saved.t || 0);
          const savedText = saved.text + (saved.application ? '\n\nПрименение: ' + saved.application : '');
          s.thoughtEvents.push({
            id: id('tev'), thoughtId: item.id, branchId, parentEventId: previous,
            kind: ExternalAI.isSource(saved.source, marker) ? 'ai_suggestion' : 'conclusion',
            title: clip(saved.text, 64), text: savedText,
            author: ExternalAI.isSource(saved.source, marker) ? 'ai' : 'user',
            sourceBranchId: null, sourceEventId: null,
            created: eventTime, updated: Math.max(eventTime, saved.updated || eventTime)
          });
          previous = s.thoughtEvents[s.thoughtEvents.length - 1].id;
        });
      }, {kind: 'thoughtDevelopment'});
      this.branchId = branchId;
      this.eventId = eventId;
      this.thoughtId = item.id;
    },

    addBranch(item, parentBranch, forkEventId, title, description = '') {
      if (!item || !parentBranch || !forkEventId || !title.trim()) return false;
      const fork = ownEvents(item.id).find(x => x.id === forkEventId);
      if (!fork || fork.branchId !== parentBranch.id || !FORK_KINDS.has(fork.kind)) {
        toast('Ответвление разрешено от гипотезы, вывода или результата', 'bad');
        return false;
      }
      const stamp = now(), branchId = id('tbr');
      Store.change('Создана ветка мысли', s => {
        s.thoughtBranches.push({
          id: branchId, thoughtId: item.id, parentBranchId: parentBranch.id,
          forkEventId, title: clip(title, 64), description: String(description || '').trim().slice(0, 1000), status: 'active',
          created: stamp, updated: stamp
        });
      }, {kind: 'thoughtDevelopment'});
      this.branchId = branchId;
      this.eventId = forkEventId;
      return true;
    },

    appendEvent(item, branch, kind, title, text, extra = {}) {
      if (!item || !branch || !title.trim() || !text.trim()) return null;
      if (text.trim().length > 20000) {
        toast('Содержание этапа не должно превышать 20 000 символов', 'bad');
        return null;
      }
      if (branch.status !== 'active') {
        toast('Продолжение доступно только в активной ветке. Сначала возобновите её.', 'bad');
        return null;
      }
      const chain = this.branchEvents(item.id, branch);
      const parentEventId = chain.length ? chain[chain.length - 1].id : branch.forkEventId;
      if (!parentEventId && kind !== 'origin') {
        toast('Сначала зафиксируйте исходную мысль', 'bad');
        return null;
      }
      const stamp = now(), eventId = id('tev');
      const event = {
        id: eventId, thoughtId: item.id, branchId: branch.id,
        parentEventId: parentEventId || null, kind, title: clip(title, 64),
        text: text.trim(), author: extra.author || 'user',
        sourceBranchId: extra.sourceBranchId || null,
        sourceEventId: extra.sourceEventId || null,
        created: stamp, updated: stamp
      };
      Store.change('Добавлен этап развития мысли: ' + event.title, s => {
        s.thoughtEvents.push(event);
        const b = s.thoughtBranches.find(x => x.id === branch.id);
        if (b) b.updated = stamp;
      }, {kind: 'thoughtDevelopment'});
      this.branchId = branch.id;
      this.eventId = eventId;
      return event;
    },

    setBranchStatus(branch, status) {
      if (!branch || !['active', 'paused', 'archived', 'deleted'].includes(status)) return;
      const stamp = now();
      Store.change('Изменён статус ветки «' + branch.title + '»', s => {
        const b = s.thoughtBranches.find(x => x.id === branch.id);
        if (b) { b.status = status; b.updated = stamp; }
      }, {kind: 'thoughtDevelopment'});
    },

    merge(item, target, source, title, text) {
      if (!item || !target || !source || target.id === source.id) return null;
      const sourceChain = this.branchEvents(item.id, source);
      const sourceHead = sourceChain.at(-1);
      if (!sourceHead) {
        toast('В ветке-источнике пока нет собственных этапов для слияния', 'bad');
        return null;
      }
      return this.appendEvent(item, target, 'merge', title, text, {
        sourceBranchId: source.id, sourceEventId: sourceHead.id
      });
    },

    branchTree(branches, parentId, thoughtId, depth = 0) {
      return branches.filter(x => (x.parentBranchId || null) === parentId)
        .sort((a, b) => a.created - b.created || a.id.localeCompare(b.id))
        .map(branch => {
          const chain = this.branchEvents(thoughtId, branch);
          const events = chain.map(event => {
            const palette = EVENT_PALETTE[event.kind] || EVENT_PALETTE.reflection;
            const icon = LGRIcons.glyph(EVENT_ICONS[event.kind] || 'element', 'td-tree-kind-icon')
              .replace('<svg ', '<svg width="16" height="16" style="width:16px;height:16px;flex:0 0 16px" ');
            return '<button type="button" class="td-tree-event ' + eventNodeClass(event.kind) + ' td-tree-kind-' +
              escape(event.kind) + ' ' + (event.id === this.eventId ? 'selected' : '') +
              '" style="background:' + palette.background + ';border-color:' + palette.border +
              ';border-left:4px solid ' + palette.border + ';color:#263447" data-td-event="' + escape(event.id) + '">' +
              '<span class="td-tree-event-kind" style="color:' + palette.border + '">' + icon +
                '<span>' + escape(EVENT_LABELS[event.kind] || event.kind) + '</span></span>' +
              '<strong>' + escape(clip(event.title, 46)) + '</strong></button>';
          }).join('') || '<span class="td-tree-empty">Пока нет собственных этапов</span>';
          return '<section class="td-tree-branch" style="--td-depth:' + depth + '">' +
            '<button class="td-tree-branch-title ' + (branch.id === this.branchId ? 'selected' : '') +
              '" type="button" data-td-branch="' + escape(branch.id) + '" aria-label="Выбрать ветку ' + escape(branch.title) + '">' +
            '<span class="td-status-dot td-status-' + escape(branch.status) + '"></span>' +
            escape(clip(branch.title, 64)) + '<small>' + escape(STATUS_LABELS[branch.status] || branch.status) + '</small>' +
            (branch.description ? '<span class="td-tree-branch-description">' + escape(clip(branch.description, 120)) + '</span>' : '') + '</button>' +
            '<div class="td-tree-events">' + events + '</div>' +
            this.branchTree(branches, branch.id, thoughtId, depth + 1) + '</section>';
        }).join('');
    },

    graphSvg(item, branches) {
      const byId = new Map(branches.map(x => [x.id, x]));
      const ordered = [];
      const visit = parentId => {
        branches.filter(x => (x.parentBranchId || null) === parentId)
          .sort((a, b) => a.created - b.created || a.id.localeCompare(b.id))
          .forEach(b => { ordered.push(b); visit(b.id); });
      };
      visit(null);
      const layouts = ordered.map((branch, lane) => ({
        branch, lane, y: 52 + lane * 132, chain: this.branchEvents(item.id, branch), nodes: []
      }));
      let positions = new Map(), maxX = 0;
      // Reflow a few times so a merge node is placed after its source result,
      // even when that source lives on a lower branch lane.
      for (let pass = 0; pass < 3; pass++) {
        const previousPositions = positions;
        positions = new Map();
        maxX = 0;
        layouts.forEach(layout => {
          const {branch, chain, y} = layout;
          const forkPosition = branch.forkEventId
            ? positions.get(branch.forkEventId) || previousPositions.get(branch.forkEventId)
            : null;
          let x = branch.parentBranchId ? (forkPosition ? forkPosition.x + 205 : 210) : 205;
          const nodes = [];
          chain.forEach(event => {
            if (event.kind === 'merge') {
              const sourcePosition = positions.get(event.sourceEventId) || previousPositions.get(event.sourceEventId);
              if (sourcePosition) x = Math.max(x, sourcePosition.x + sourcePosition.w + 45);
            }
            const point = {x, y, w: 154, h: 72};
            positions.set(event.id, point);
            nodes.push({event, point});
            maxX = Math.max(maxX, point.x + point.w);
            x += 190;
          });
          if (!nodes.length) maxX = Math.max(maxX, x + 160);
          layout.startX = branch.parentBranchId ? (forkPosition ? forkPosition.x + 205 : 210) : 205;
          layout.nodes = nodes;
        });
      }

      const line = (a, b, dashed = false) => {
        if (!a || !b) return '';
        const x1 = a.x + a.w, y1 = a.y + a.h / 2;
        const x2 = b.x, y2 = b.y + b.h / 2;
        const bend = Math.max(32, (x2 - x1) * 0.48);
        return '<path class="td-edge' + (dashed ? ' td-edge-merge' : '') +
          '" d="M' + x1 + ' ' + y1 + ' C' + (x1 + bend) + ' ' + y1 + ' ' +
          (x2 - bend) + ' ' + y2 + ' ' + x2 + ' ' + y2 + '"/>';
      };
      const lines = [];
      layouts.forEach(({branch, nodes}) => {
        let previous = branch.parentBranchId ? positions.get(branch.forkEventId) : null;
        nodes.forEach(({event, point}) => {
          if (previous) lines.push(line(previous, point));
          previous = point;
          if (event.kind === 'merge' && event.sourceEventId) {
            lines.push(line(positions.get(event.sourceEventId), point, true));
          }
        });
        if (!nodes.length && branch.parentBranchId) {
          const fork = positions.get(branch.forkEventId);
          if (fork) lines.push(line(fork, {x: branch === null ? 0 : (fork.x + 205), y: 52 + layouts.find(x => x.branch.id === branch.id).lane * 132, w: 0, h: 0}));
        }
      });

      const branchLabels = layouts.map(({branch, y}) => {
        const ownChain = this.branchEvents(item.id, branch);
        const forkEvent = branch.parentBranchId
          ? ownEvents(item.id).find(event => event.id === branch.forkEventId)
          : null;
        const descriptor = forkEvent
          ? 'От: ' + clip(forkEvent.text || forkEvent.title, 30)
          : (ownChain[0] ? clip(ownChain[0].text || ownChain[0].title, 30) : 'Основная линия');
        return '<g class="td-lane-label' + (branch.id === this.branchId ? ' selected' : '') +
          '" data-td-branch="' + escape(branch.id) + '" role="button" tabindex="0" aria-label="Выбрать ветку ' +
          escape(branch.title) + '"><title>' + escape(branch.title) + '</title><rect x="8" y="' + (y - 5) +
          '" width="178" height="82" rx="10"/><circle cx="23" cy="' + (y + 13) +
          '" r="4" class="td-status-dot td-status-' + escape(branch.status) +
          '"/><text x="35" y="' + (y + 17) + '">' + escape(clip(branch.title, 18)) +
          '</text><text class="td-lane-meta" x="20" y="' + (y + 43) + '">' +
          escape(STATUS_LABELS[branch.status] || branch.status) +
          '</text><text class="td-lane-preview" x="20" y="' + (y + 64) + '">' +
          escape(clip(descriptor, 22)) + '</text></g>';
      }).join('');

      const nodesHtml = layouts.map(({branch, nodes, startX, y}) => {
        if (!nodes.length) {
          return '<g class="td-empty-node"><rect x="' + startX + '" y="' + (y + 4) +
            '" width="154" height="62" rx="10"/><text x="' + (startX + 77) +
            '" y="' + (y + 40) + '">Добавьте этап</text></g>';
        }
        return nodes.map(({event, point}) => {
          const title = clip(event.title, 38);
          const first = title.slice(0, 18);
          const second = title.length > 18 ? clip(title.slice(18), 18) : '';
          const palette = EVENT_PALETTE[event.kind] || EVENT_PALETTE.reflection;
          const selected = event.id === this.eventId;
          const icon = LGRIcons.glyph(EVENT_ICONS[event.kind] || 'element', 'td-node-icon')
            .replace('<svg ', '<svg x="' + (point.x + 10) + '" y="' + (point.y + 9) +
              '" width="16" height="16" style="width:16px;height:16px;color:' + palette.border +
              ';pointer-events:none" ');
          return '<g class="td-node ' + eventNodeClass(event.kind) + ' td-node-' + escape(event.kind) + ' ' +
            (selected ? 'selected' : '') +
            (branch.status === 'archived' || branch.status === 'deleted' ? ' td-node-muted' : '') +
            '" data-td-event="' + escape(event.id) + '" role="button" tabindex="0" aria-label="' +
            escape(EVENT_LABELS[event.kind] + ': ' + event.title) + '">' +
            '<rect x="' + point.x + '" y="' + (point.y + 3) + '" width="' + point.w +
            '" height="' + point.h + '" rx="10" style="fill:' + palette.background +
            ';stroke:' + palette.border + ';stroke-width:' + (selected ? '3' : '1.6') + '"/>' +
            '<rect x="' + point.x + '" y="' + (point.y + 3) + '" width="5" height="' +
            point.h + '" rx="2" style="fill:' + palette.border + ';stroke:none"/>' +
            icon +
            '<text class="td-node-kind" style="fill:#66758A" x="' +
            (point.x + 34) + '" y="' + (point.y + 19) + '">' +
            escape(EVENT_LABELS[event.kind] || event.kind) + '</text><text class="td-node-title" style="fill:#263447" x="' +
            (point.x + 12) + '" y="' + (point.y + 41) + '">' + escape(first) +
            (second ? '</text><text class="td-node-title" style="fill:#263447" x="' + (point.x + 12) +
            '" y="' + (point.y + 58) + '">' + escape(second) : '') +
            '</text></g>';
        }).join('');
      }).join('');

      const svgWidth = Math.max(1160, maxX + 80);
      const svgHeight = Math.max(540, 100 + ordered.length * 132);
      const scale = this.zoom;
      return '<div class="td-graph-scroll"><svg class="td-graph-svg" xmlns="http://www.w3.org/2000/svg" ' +
        'viewBox="0 0 ' + svgWidth + ' ' + svgHeight + '" width="' + Math.round(svgWidth * scale) +
        '" height="' + Math.round(svgHeight * scale) + '" role="group" aria-label="Граф развития мысли">' +
        layouts.map(x => '<path class="td-lane-line" d="M8 ' + (x.y + 86) + ' H' + (svgWidth - 12) + '"/>').join('') +
        lines.join('') + branchLabels + nodesHtml + '</svg></div>';
    },

    libraryPanel() {
      const view = Views.reflection;
      const all = thoughtLibraryItems().sort((a, b) => (b.t || 0) - (a.t || 0));
      const items = all.filter(x => !view.search || norm(x.text).includes(norm(view.search)));
      const rows = items.map(item => {
        const liveBranches = this.visibleBranches(item.id);
        const events = ownEvents(item.id);
        const node = Ops.thoughtElement(item.id);
        const label = node ? (node.archived ? 'Открыть архивный элемент' : 'Открыть элемент на графе') : 'Преобразовать мысль в элемент графа';
        return '<article class="td-library-row">' +
          '<button type="button" class="td-library-open" data-act="reflectNote" data-id="' + escape(item.id) + '">' +
            '<span class="td-library-row-head"><span class="td-library-date">' + escape(fmtTime(item.t)) + '</span>' +
            '<span class="td-library-meta">' + (liveBranches.length ? liveBranches.length + ' веток · ' : '') +
            events.length + ' этапов</span></span>' +
            '<span class="td-library-thought">' + escape(clip(item.text, 360)) + '</span>' +
          '</button>' +
          '<button type="button" class="btn sm td-library-network" data-td-network="' + escape(item.id) +
            '" title="Открыть карту связей этой мысли">Связи</button>' +
          '<button type="button" class="btn ghost td-library-wand' + (node ? ' converted' : '') +
            '" data-act="convertThought" data-id="' + escape(item.id) + '" title="' + escape(label) +
            '" aria-label="' + escape(label) + '">' + LGRIcons.glyph('wand') +
            (node ? '<span aria-hidden="true">✓</span>' : '') + '</button>' +
        '</article>';
      }).join('');
      return '<div class="td-library-page">' +
        '<header class="td-library-heading"><div><h2>Мои мысли</h2>' +
          '<p>Рефлексия, мысли, идеи и инсайты. Выберите запись, чтобы перейти к её осмыслению и развитию. Состав списка настраивается в «Настройках».</p></div>' +
          '<span class="td-library-count">' + all.length + ' записей</span></header>' +
        '<section class="td-library-composer card"><label class="fld"><span>Новая мысль</span>' +
          '<textarea class="inp" id="reflectionNew" rows="2" maxlength="20000" placeholder="Что я заметил, понял или хочу исследовать?">' +
          escape(view.draft) + '</textarea></label>' +
          '<div class="td-library-composer-foot"><span class="small muted">Запись сохраняется отдельно от истории её развития.</span>' +
          '<button class="btn primary" id="reflectionAdd">Записать мысль</button></div></section>' +
        '<section class="td-library-list-area"><div class="td-library-search"><input class="inp" id="reflectionSearch" ' +
          'placeholder="Поиск по мыслям" value="' + escape(view.search) + '"></div>' +
          '<div class="td-library-list" id="reflectionItems">' + (rows || '<div class="empty">Мысли не найдены. Добавьте первую запись выше.</div>') + '</div></section>' +
      '</div>';
    },

    reflectionPanel(item) {
      const view = Views.reflection;
      const state = view.states.get(item.id) || {busy:false,reply:'',sources:[],error:'',conclusion:'',application:'',input:'',mode:'auto',replyProvider:''};
      const visibleBranches = this.visibleBranches(item.id);
      const activeBranch = visibleBranches.find(x => x.id === this.branchId && x.status === 'active') ||
        visibleBranches.find(x => !x.parentBranchId && x.status === 'active') ||
        visibleBranches.find(x => x.status === 'active');
      const aiAlreadySaved = !!(activeBranch && ownEvents(item.id).some(x =>
        x.branchId === activeBranch.id && x.kind === 'ai_suggestion' && x.text === state.reply
      ));
      const aiSaveButton = state.reply && activeBranch && activeBranch.status === 'active' && !aiAlreadySaved
        ? '<button class="btn sm" id="td-ai-save-open">Сохранить ответ ИИ в историю</button>' : '';
      const questionSaveButton = state.input.trim()
        ? '<button class="btn sm" id="td-question-save-open">Сохранить вопрос в историю</button>' : '';
      const marker = 'Рефлексия · Inbox ' + item.id;
      const saved = (D.s.discoveries || []).filter(x =>
        x.source === marker || ExternalAI.isSource(x.source, marker)
      ).sort((a,b) => (b.t || 0) - (a.t || 0));
      const history = saved.map(x =>
        '<article class="td-knowledge-entry"><div class="small muted">' + escape(fmtDateY(x.date)) +
        (ExternalAI.isSource(x.source) ? ' · ' + escape(x.source) : '') + '</div>' +
        '<div class="lg-preserve">' + escape(x.text) + '</div>' +
        (x.application ? '<div class="small muted">Применение: ' + escape(x.application) + '</div>' : '') +
        '<button class="btn sm ghost" data-act="discoveryEdit" data-id="' + escape(x.id) + '">Открыть / изменить</button></article>'
      ).join('') || '<div class="muted small">Пока нет сохранённых выводов по этой мысли.</div>';
      const answer = state.busy ? '<div class="muted small">ИИ анализирует запрос…</div>' :
        state.error ? '<div class="td-ai-error" role="alert">' + escape(state.error) + '</div>' :
        state.reply ? (state.replyProvider ? '<div class="small muted">Внешний ИИ · ' + escape(state.replyProvider) + '</div>' : '') +
          '<div class="lg-ai-reply">' + AI.md(state.reply) + '</div>' +
          ((state.sources || []).length ? '<div class="small muted">Источники: ' +
            state.sources.map(s => '<div>[' + escape(s.key) + '] ' + AI.srcLink(s) + '</div>').join('') + '</div>' : '') :
          '<div class="muted small">Ответ появится здесь после запроса. Он не станет вашим выводом автоматически.</div>';
      return '<div class="td-reflection-tab">' +
        '<section class="card td-reflection-thought"><div class="small muted">Исходная мысль</div>' +
          '<div class="lg-preserve">' + escape(item.text) + '</div></section>' +
        '<div class="td-reflection-columns">' +
          '<section class="card"><h3>Осмысление с ИИ</h3>' +
            '<label class="fld"><span>Что хотелось бы понять? (необязательно)</span>' +
              '<textarea id="reflectionQuestion" class="inp" rows="3" maxlength="4000">' + escape(state.input) + '</textarea></label>' +
            '<div class="row wrap">' + questionSaveButton + '</div>' +
            ExternalAI.modeHtml(state) +
            '<div class="row wrap"><button class="btn primary" id="reflectionAsk" ' + (state.busy ? 'disabled' : '') +
              '>Обсудить с ИИ</button><button class="btn" id="reflectionWeb" ' +
              (state.busy || !AI.status?.web ? 'disabled' : '') + '>С внешним поиском</button></div>' +
            '<div class="td-ai-response">' + answer + '</div>' + aiSaveButton + '</section>' +
          '<section class="card"><h3>Мой вывод</h3>' +
            '<p class="muted small">Сформулируйте собственный вывод и, при необходимости, способ его применения. Он сохранится в знаниях и станет отдельным этапом истории мысли.</p>' +
            '<button class="btn primary" id="td-conclusion-open">Оформить вывод</button></section>' +
        '</div><section class="card"><h3>Сохранённые выводы</h3>' + history + '</section></div>';
    },

    desiredOutcomePanel(item) {
      const goals = D.s.settings?.thoughtGoals || {};
      const goal = goals[item.id] || {};
      const enabled = goal.enabled === true;
      const savedText = String(goal.text || '');

      if (enabled && savedText.trim() && this.goalEditingItemId !== item.id) {
        return '<section class="card td-goal-panel td-goal-panel-compact" aria-label="Желаемый результат">' +
          '<div class="td-goal-compact-line">' +
            '<strong class="td-goal-compact-label">Желаемый результат:</strong>' +
            '<span class="td-goal-compact-text">' + escape(savedText) + '</span>' +
            '<button type="button" class="td-goal-edit-link" id="td-goal-edit">Изменить</button>' +
          '</div></section>';
      }

      return '<section class="card td-goal-panel" aria-label="Желаемый результат">' +
        '<div class="td-goal-panel-head"><div>' +
          '<div class="td-goal-panel-title">Желаемый результат</div>' +
          '<div class="small muted">' + (enabled ? 'Ориентир развития этой мысли' : 'Свободное развитие мысли') + '</div>' +
        '</div>' +
        '<button type="button" class="btn sm ' + (enabled ? '' : 'primary') + '" id="td-goal-toggle">' +
          (enabled ? 'Отключить ориентир' : 'Задать результат') +
        '</button></div>' +
        (enabled
          ? '<label class="fld td-goal-field"><span>К чему мы хотим прийти?</span>' +
              '<textarea id="td-goal-text" class="inp" rows="3" maxlength="4000" ' +
              'placeholder="Опиши полезный результат, которого хотелось бы достичь...">' +
                escape(savedText) +
              '</textarea></label>' +
              '<div class="td-goal-actions">' +
                '<button type="button" class="btn primary" id="td-goal-save">Зафиксировать результат</button>' +
              '</div>'
          : '<div class="td-goal-saved">' +
              (savedText
                ? '<div class="small muted">Сохранённый ориентир (сейчас отключён)</div>' +
                  '<div class="td-goal-saved-text">' + escape(savedText) + '</div>'
                : '<div class="small muted">Цель не задана. Мысль может развиваться свободно.</div>') +
            '</div>') +
      '</section>';
    },
    bindDesiredOutcome(item) {
      const toggle = $('#td-goal-toggle');
      const save = $('#td-goal-save');
      const edit = $('#td-goal-edit');

      if (edit) {
        edit.onclick = () => {
          this.goalEditingItemId = item.id;
          App.renderView();
        };
      }

      if (toggle) {
        toggle.onclick = () => {
          const previous = D.s.settings?.thoughtGoals?.[item.id] || {};
          const input = $('#td-goal-text');
          const text = input ? input.value : String(previous.text || '');
          const stamp = now();
          const enabled = previous.enabled !== true;

          Store.change(
            enabled ? 'Включён желаемый результат мысли' : 'Отключён желаемый результат мысли',
            s => {
              s.settings = s.settings || {};
              const goals = Object.assign({}, s.settings.thoughtGoals || {});
              const old = goals[item.id] || {};

              goals[item.id] = {
                enabled,
                text,
                created: old.created || stamp,
                updated: stamp
              };

              s.settings = Object.assign({}, s.settings, {thoughtGoals: goals});
            },
            {kind:'thoughtDevelopment'}
          );

          this.goalEditingItemId = enabled ? item.id : null;
          App.renderView();
        };
      }

      if (save) {
        save.onclick = () => {
          const input = $('#td-goal-text');
          const text = String(input?.value || '').trim();

          if (!text) {
            toast('Сначала сформулируй желаемый результат.', 'bad');
            input?.focus();
            return;
          }

          if (text.length > 4000) {
            toast('Текст не должен превышать 4000 символов.', 'bad');
            return;
          }

          const stamp = now();

          Store.change('Зафиксирован желаемый результат мысли', s => {
            s.settings = s.settings || {};
            const goals = Object.assign({}, s.settings.thoughtGoals || {});
            const old = goals[item.id] || {};

            goals[item.id] = {
              enabled: true,
              text,
              created: old.created || stamp,
              updated: stamp
            };

            s.settings = Object.assign({}, s.settings, {thoughtGoals: goals});
          }, {kind:'thoughtDevelopment'});

          this.goalEditingItemId = null;
          App.renderView();
          toast('Желаемый результат зафиксирован.', null, true);
        };
      }
    },
    workspacePanel(item) {
      if (!item) return '<div class="td-workspace-empty"><button class="btn" data-act="thoughtBack">← Все мысли</button>' +
        '<div class="empty">Эта мысль больше не найдена.</div></div>';
      this.ensureSelection(item);
      const view = Views.reflection;
      const allBranches = ownBranches(item.id);
      const branches = this.visibleBranches(item.id);
      const deletedBranches = allBranches.filter(x => x.status === 'deleted');
      const events = ownEvents(item.id);
      const branch = this.branch(item.id, this.branchId) || branches[0] || null;
      const tab = view.tab === 'reflection' ? 'reflection' : 'development';
      const tabBar = '<nav class="td-workspace-tabs" aria-label="Рабочие режимы">' +
        '<button type="button" class="' + (tab === 'development' ? 'active' : '') + '" data-td-tab="development">' +
          LGRIcons.glyph('development') + ' Развитие</button>' +
        '<button type="button" class="' + (tab === 'reflection' ? 'active' : '') + '" data-td-tab="reflection">' +
          LGRIcons.glyph('ai') + ' Осмысление</button></nav>';
      const header = '<header class="td-workspace-header"><button type="button" class="btn sm td-back-button" data-act="thoughtBack">← Все мысли</button>' +
        '<div class="td-workspace-source"><span class="small muted">Рабочее пространство мысли</span>' +
          '<div class="td-workspace-thought">' + escape(clip(item.text, 260)) + '</div></div>' +
        '<button type="button" class="btn sm td-workspace-network" id="td-workspace-network">Карта связей</button>' +
         '<button type="button" class="btn sm" data-act="inboxEdit" data-id="' + escape(item.id) + '">Изменить мысль</button></header>';
      if (tab === 'reflection') {
        return '<div class="td-workspace-page">' + header + tabBar + this.desiredOutcomePanel(item) + this.reflectionPanel(item) + '</div>';
      }
      if (!branches.length) {
        if (allBranches.length) {
          return '<div class="td-workspace-page">' + header + tabBar +
            this.desiredOutcomePanel(item) +
            '<section class="card td-no-visible-branches"><h3>Нет видимых веток</h3>' +
            '<p class="muted">Все ветки этой мысли удалены или находятся внутри удалённой ветки. История не потеряна.</p></section>' +
            this.deletedBranchesPanel(item, deletedBranches) + '</div>';
        }
        return '<div class="td-workspace-page">' + header + tabBar +
          this.desiredOutcomePanel(item) +
          '<section class="td-start-development"><div class="td-start-icon">' + LGRIcons.glyph('development') + '</div>' +
          '<h3>История развития ещё не начата</h3><p>Создайте основную линию. Исходная мысль станет первым неизменяемым этапом истории.</p>' +
          '<button class="btn primary" id="td-root-open">Начать развитие мысли</button></section></div>';
      }
      const chain = this.branchEvents(item.id, branch);
      const selectedEvent = chain.find(x => x.id === this.eventId) ||
        chain.at(-1) || (branch.parentBranchId ? events.find(x => x.id === branch.forkEventId) : null);
      const forkAllowed = !!(selectedEvent && selectedEvent.branchId === branch.id &&
        FORK_KINDS.has(selectedEvent.kind) && branch.status === 'active');
      const otherBranches = branches.filter(x => x.id !== branch.id);
      const sourceBranches = otherBranches.filter(x => this.branchEvents(item.id, x).length > 0);
      const modeTools = '<div class="td-mode-tools">' +
        '<button type="button" class="btn sm ' + (this.mode === 'graph' ? 'primary' : '') + '" data-td-mode="graph">Граф</button>' +
        '<button type="button" class="btn sm ' + (this.mode === 'tree' ? 'primary' : '') + '" data-td-mode="tree">Дерево</button></div>';
      const zoomTools = this.mode === 'graph'
        ? '<div class="td-zoom-tools"><button class="btn sm" id="td-zoom-out" aria-label="Уменьшить">−</button>' +
          '<button class="btn sm" id="td-zoom-in" aria-label="Увеличить">+</button>' +
          '<button class="btn sm" id="td-fit">Обзор</button></div>' : '';
      const actions = '<div class="td-branch-toolbar">' +
        '<button class="btn primary" id="td-add-event" ' + (branch.status !== 'active' ? 'disabled' : '') + '>+ Добавить этап</button>' +
        '<button class="btn" id="td-fork-open" ' + (!forkAllowed ? 'disabled' : '') + '>Ответвить</button>' +
        '<button class="btn" id="td-merge-open" ' + (!sourceBranches.length || branch.status !== 'active' ? 'disabled' : '') + '>Слить ветку</button>' +
        '<button class="btn" id="td-branch-manage">Управление веткой</button></div>';
      const selected = selectedEvent
        ? '<div class="td-selection-summary" id="td-selection-summary"><span class="td-selection-kind">' + escape(EVENT_LABELS[selectedEvent.kind] || selectedEvent.kind) +
          '</span><strong>' + escape(selectedEvent.title) + '</strong><button class="btn sm ghost" id="td-event-details">Подробнее</button></div>'
        : '<div class="td-selection-summary muted">Выберите узел графа, чтобы открыть его содержание.</div>';
      const map = this.mode === 'graph'
        ? this.graphSvg(item, branches)
        : '<div class="td-tree-view">' + this.branchTree(branches, null, item.id) + '</div>';
      return '<div class="td-workspace-page">' + header + tabBar + this.desiredOutcomePanel(item) +
        '<section class="td-development-workspace"><div class="td-development-toolbar">' +
          '<div class="td-active-branch"><span class="td-status-dot td-status-' + escape(branch.status) + '"></span>' +
            '<strong>' + escape(branch.title) + '</strong><span class="td-status-chip td-status-' + escape(branch.status) + '">' +
            escape(STATUS_LABELS[branch.status] || branch.status) + '</span>' +
            '<span class="small muted">' + branches.length + ' видимых веток · ' + events.length + ' этапов</span></div>' +
          modeTools + zoomTools + actions + '</div>' + selected +
          '<div class="td-development-content"><div class="td-workspace-map">' + map +
          '</div></div></section>' +
          this.deletedBranchesPanel(item, deletedBranches) + '</div>';
    },

    openEditEventModal(item, event) {
      if (!item || !event) return;
      const options = Object.entries(EVENT_LABELS).map(([value,label]) =>
        '<option value="' + escape(value) + '"' + (event.kind === value ? ' selected' : '') + '>' + escape(label) + '</option>'
      ).join('');
      UI.open('<div class="td-modal-body"><h3>Редактировать узел</h3>' +
        '<p class="muted small">Изменения затронут только этот узел. Его место в последовательности и связи с другими ветками сохранятся.</p>' +
        '<form id="td-edit-event-form" class="td-modal-form">' +
          '<label class="fld"><span>Тип узла</span><select id="td-edit-event-kind" class="inp">' + options + '</select></label>' +
          '<label class="fld"><span>Краткий тезис (до 64 символов)</span><input id="td-edit-event-title" class="inp" maxlength="64" required value="' + escape(event.title) + '"></label>' +
          '<label class="fld"><span>Полный текст</span><textarea id="td-edit-event-text" class="inp" rows="8" maxlength="20000" required>' + escape(event.text) + '</textarea></label>' +
          '<div class="actions"><button type="button" class="btn" id="td-edit-event-cancel">Отмена</button><button type="submit" class="btn primary">Сохранить изменения</button></div></form></div>');
      $('#td-edit-event-cancel').onclick = () => UI.close();
      $('#td-edit-event-form').onsubmit = e => {
        e.preventDefault();
        const kind = $('#td-edit-event-kind').value;
        const title = $('#td-edit-event-title').value.trim();
        const text = $('#td-edit-event-text').value.trim();
        if (!title || !text) return;
        const stamp = now();
        Store.change('Изменён узел «' + event.title + '»', state => {
          const target = state.thoughtEvents.find(x => x.id === event.id && x.thoughtId === item.id);
          if (!target) return;
          target.kind = kind;
          target.title = clip(title, 64);
          target.text = text;
          target.updated = stamp;
        }, {kind:'thoughtDevelopment'});
        this.branchId = event.branchId;
        this.eventId = event.id;
        UI.close();
        App.renderView();
        toast('Узел обновлён. Связи и история ветвления сохранены.', null, true);
      };
    },

    openEditBranchModal(item, branch) {
      if (!item || !branch || branch.status === 'deleted') return;
      UI.open('<div class="td-modal-body"><h3>Редактировать ответвление</h3>' +
        '<p class="muted small">Изменяются только название и описание. Точка ответвления и история остаются прежними.</p>' +
        '<form id="td-edit-branch-form" class="td-modal-form">' +
          '<label class="fld"><span>Название ветки</span><input id="td-edit-branch-title" class="inp" maxlength="64" required value="' + escape(branch.title) + '"></label>' +
          '<label class="fld"><span>Описание направления</span><textarea id="td-edit-branch-description" class="inp" rows="4" maxlength="1000">' + escape(branch.description || '') + '</textarea></label>' +
          '<div class="actions"><button type="button" class="btn" id="td-edit-branch-cancel">Отмена</button><button type="submit" class="btn primary">Сохранить</button></div></form></div>');
      $('#td-edit-branch-cancel').onclick = () => UI.close();
      $('#td-edit-branch-form').onsubmit = e => {
        e.preventDefault();
        const title = $('#td-edit-branch-title').value.trim();
        const description = $('#td-edit-branch-description').value.trim();
        if (!title) return;
        const stamp = now();
        Store.change('Изменено ответвление «' + branch.title + '»', state => {
          const target = state.thoughtBranches.find(x => x.id === branch.id && x.thoughtId === item.id);
          if (!target) return;
          target.title = clip(title, 64);
          target.description = description.slice(0, 1000);
          target.updated = stamp;
        }, {kind:'thoughtDevelopment'});
        this.branchId = branch.id;
        UI.close();
        App.renderView();
        toast('Название и описание ветки обновлены.', null, true);
      };
    },

    openBranchReaderModal(item, branch) {
      if (!item || !branch) return;
      const body = this.branchReader(item, branch);
      UI.open('<div class="td-modal-body td-branch-reader-modal"><div class="td-modal-kicker">Двойной щелчок · полная история ветки</div>' +
        body + '<div class="actions"><button class="btn" id="td-reader-close">Закрыть</button>' +
        '<button class="btn primary" id="td-reader-edit-branch">Редактировать ветку</button></div></div>');
      $('#td-reader-close').onclick = () => UI.close();
      $('#td-reader-edit-branch').onclick = () => { UI.close(); this.openEditBranchModal(item, branch); };
    },

    eventModal(item, event) {
      if (!event) return;
      const branch = this.branch(item.id, event.branchId);
      const canFork = !!(branch && branch.status === 'active' && FORK_KINDS.has(event.kind));
      UI.open('<div class="td-modal-body"><div class="td-modal-kicker">' +
        escape(EVENT_LABELS[event.kind] || event.kind) + ' · ' + escape(new Date(event.created).toLocaleString('ru-RU')) +
        '</div><h3>' + escape(event.title) + '</h3><div class="td-modal-content">' + escape(event.text) + '</div>' +
        '<div class="actions"><button class="btn" id="td-event-close">Закрыть</button>' +
        '<button class="btn" id="td-event-edit">Редактировать узел</button>' +
        (canFork ? '<button class="btn primary" id="td-event-fork">Ответвить от этого этапа</button>' : '') +
        '</div></div>');
      $('#td-event-close').onclick = () => UI.close();
      $('#td-event-edit')?.addEventListener('click', () => { UI.close(); this.openEditEventModal(item, event); });
      $('#td-event-fork')?.addEventListener('click', () => {
        UI.close();
        this.openForkModal(item, branch, event);
      });
    },

    openRootModal(item) {
      UI.open('<div class="td-modal-body"><h3>Начать развитие мысли</h3>' +
        '<p class="muted">Создать основную линию и зафиксировать исходную мысль как первый этап? Исходная запись останется неизменной.</p>' +
        '<div class="actions"><button class="btn" id="td-modal-cancel">Отмена</button><button class="btn primary" id="td-root-create">Создать основную линию</button></div></div>');
      $('#td-modal-cancel').onclick = () => UI.close();
      $('#td-root-create').onclick = () => {
        this.createRoot(item);
        UI.close();
        App.renderView();
      };
    },

    openAddEventModal(item, branch) {
      if (!branch || branch.status !== 'active') return toast('Сначала возобновите выбранную ветку.', 'bad');
      const options = EVENT_TYPES.map(([value, label]) => '<option value="' + value + '">' + label + '</option>').join('');
      UI.open('<div class="td-modal-body"><h3>Добавить этап в «' + escape(branch.title) + '»</h3>' +
        '<form id="td-event-form" class="td-modal-form">' +
          '<label class="fld"><span>Тип этапа</span><select id="td-event-kind" class="inp">' + options + '</select></label>' +
          '<label class="fld"><span>Тезис для узла (до 64 символов)</span>' +
            '<input id="td-event-title" class="inp" maxlength="64" required autofocus placeholder="Например: Переутомление снижает концентрацию"></label>' +
          '<label class="fld"><span>Содержание</span><textarea id="td-event-text" class="inp" rows="6" maxlength="20000" required ' +
            'placeholder="Полное содержание останется в истории."></textarea></label>' +
          '<div class="actions"><button type="button" class="btn" id="td-modal-cancel">Отмена</button>' +
            '<button type="submit" class="btn primary">Добавить в ветку</button></div></form></div>');
      $('#td-modal-cancel').onclick = () => UI.close();
      $('#td-event-form').onsubmit = e => {
        e.preventDefault();
        const kind = $('#td-event-kind').value;
        const title = $('#td-event-title').value.trim();
        const text = $('#td-event-text').value.trim();
        if (!title || !text) return;
        const event = this.appendEvent(item, branch, kind, title, text);
        if (event) {
          UI.close();
          App.renderView();
        }
      };
    },

    openConclusionModal(item, state) {
      UI.open('<div class="td-modal-body"><h3>Зафиксировать собственный вывод</h3>' +
        '<p class="muted">Вывод будет сохранён в «Знаниях» и добавлен отдельным этапом в активную ветку мысли.</p>' +
        '<form id="td-conclusion-form" class="td-modal-form">' +
          '<label class="fld"><span>Что я сам понял?</span><textarea id="td-conclusion-text" class="inp" rows="6" maxlength="20000" required autofocus>' +
            escape(state.conclusion) + '</textarea></label>' +
          '<label class="fld"><span>Как применить в жизни? (необязательно)</span>' +
            '<textarea id="td-conclusion-application" class="inp" rows="3" maxlength="4000">' +
            escape(state.application) + '</textarea></label>' +
          '<div class="actions"><button type="button" class="btn" id="td-modal-cancel">Отмена</button>' +
          '<button type="submit" class="btn primary">Сохранить вывод</button></div></form></div>');
      $('#td-modal-cancel').onclick = () => UI.close();
      $('#td-conclusion-form').onsubmit = e => {
        e.preventDefault();
        const text = $('#td-conclusion-text').value.trim();
        const application = $('#td-conclusion-application').value.trim();
        if (!text) return;
        const visibleBranches = this.visibleBranches(item.id);
        let target = visibleBranches.find(x => x.id === this.branchId && x.status === 'active') ||
          visibleBranches.find(x => !x.parentBranchId && x.status === 'active') ||
          visibleBranches.find(x => x.status === 'active');
        if (!target) {
          this.createRoot(item);
          target = this.branch(item.id,this.branchId);
        }
        if (!target || target.status !== 'active') {
          toast('Чтобы сохранить вывод в историю, сначала возобновите активную ветку.', 'bad');
          return;
        }
        if (!Ops.saveDiscovery({date:todayISO(),text,source:'Рефлексия · Inbox ' + item.id,application})) {
          toast('Не удалось сохранить вывод', 'bad');
          return;
        }
        const savedText = text + (application ? '\n\nПрименение: ' + application : '');
        const saved = this.appendEvent(item,target,'conclusion',clip(text,64),savedText);
        if (!saved) {
          toast('Вывод сохранён в знаниях, но не удалось добавить этап в ветку.', 'bad');
          return;
        }
        state.conclusion = '';
        state.application = '';
        UI.close();
        App.renderView();
        toast('Вывод сохранён в знаниях и истории мысли', null, true);
      };
    },

    openPreparedEventModal(item, branch, kind, title, text, heading) {
      if (!branch || branch.status !== 'active') return toast('Сначала возобновите выбранную ветку.', 'bad');
      const options = EVENT_TYPES.map(([value,label]) =>
        '<option value="' + value + '"' + (value === kind ? ' selected' : '') + '>' + label + '</option>'
      ).join('') + (kind === 'ai_suggestion' ? '<option value="ai_suggestion" selected>Предложение ИИ</option>' : '');
      UI.open('<div class="td-modal-body"><h3>' + escape(heading) + '</h3>' +
        '<form id="td-prepared-event-form" class="td-modal-form">' +
          '<label class="fld"><span>Тип этапа</span><select id="td-prepared-kind" class="inp">' + options + '</select></label>' +
          '<label class="fld"><span>Тезис для узла (до 64 символов)</span>' +
            '<input id="td-prepared-title" class="inp" maxlength="64" required autofocus value="' + escape(title) + '"></label>' +
          '<label class="fld"><span>Содержание</span><textarea id="td-prepared-text" class="inp" rows="6" maxlength="20000" required>' +
            escape(text) + '</textarea></label>' +
          '<div class="actions"><button type="button" class="btn" id="td-modal-cancel">Отмена</button>' +
          '<button type="submit" class="btn primary">Добавить в историю</button></div></form></div>');
      $('#td-modal-cancel').onclick = () => UI.close();
      $('#td-prepared-event-form').onsubmit = e => {
        e.preventDefault();
        const eventKind = $('#td-prepared-kind').value;
        const eventTitle = $('#td-prepared-title').value.trim();
        const eventText = $('#td-prepared-text').value.trim();
        if (!eventTitle || !eventText) return;
        const event = this.appendEvent(item,branch,eventKind,eventTitle,eventText,{
          author:eventKind === 'ai_suggestion' ? 'ai' : 'user'
        });
        if (event) {
          UI.close();
          App.renderView();
        }
      };
    },

    openForkModal(item, branch, event) {
      if (!branch || !event || branch.status !== 'active' || event.branchId !== branch.id || !FORK_KINDS.has(event.kind)) {
        return toast('Ответвление разрешено от гипотезы, вывода, результата или слияния в активной ветке.', 'bad');
      }
      UI.open('<div class="td-modal-body"><h3>Создать ответвление</h3>' +
        '<p class="muted">Новая ветка начнётся от выбранного этапа. Предшествующая история будет унаследована до этой точки.</p>' +
        '<div class="td-fork-point"><span class="small muted">Точка ответвления</span><strong>' +
          escape(EVENT_LABELS[event.kind] || event.kind) + ': ' + escape(event.title) + '</strong></div>' +
        '<form id="td-fork-form"><label class="fld"><span>Название новой ветки</span>' +
          '<input id="td-branch-title" class="inp" maxlength="64" required autofocus placeholder="Например: Альтернативное объяснение"></label>' +
          '<label class="fld"><span>Описание направления (необязательно)</span><textarea id="td-branch-description" class="inp" rows="3" maxlength="1000" placeholder="Что именно исследует это ответвление?"></textarea></label>' +
          '<div class="actions"><button type="button" class="btn" id="td-modal-cancel">Отмена</button>' +
          '<button type="submit" class="btn primary">Создать ветку</button></div></form></div>');
      $('#td-modal-cancel').onclick = () => UI.close();
      $('#td-fork-form').onsubmit = e => {
        e.preventDefault();
        const title = $('#td-branch-title').value.trim();
        if (!title) return;
        if (this.addBranch(item, branch, event.id, title, $('#td-branch-description').value)) {
          UI.close();
          App.renderView();
        }
      };
    },

    openMergeModal(item, target, branches) {
      if (!target || target.status !== 'active') return toast('Для слияния выберите активную целевую ветку.', 'bad');
      const sources = branches.filter(x => x.id !== target.id && x.status !== 'deleted' &&
        this.branchEvents(item.id, x).length > 0);
      if (!sources.length) return toast('Нет других веток с этапами для слияния.', 'bad');
      UI.open('<div class="td-modal-body"><h3>Слияние веток</h3>' +
        '<p class="muted">История ветки-источника сохранится. В целевой ветке появится новый этап слияния.</p>' +
        '<form id="td-merge-form"><label class="fld"><span>Ветка-источник</span><select id="td-merge-source" class="inp">' +
          sources.map(x => '<option value="' + escape(x.id) + '">' + escape(x.title) + ' · ' +
            escape(STATUS_LABELS[x.status]) + '</option>').join('') + '</select></label>' +
          '<label class="fld"><span>Тезис синтеза (до 64 символов)</span>' +
            '<input id="td-merge-title" class="inp" maxlength="64" required autofocus placeholder="Общий вывод"></label>' +
          '<label class="fld"><span>Что объединяется и что различается?</span>' +
            '<textarea id="td-merge-text" class="inp" rows="5" maxlength="20000" required ' +
            'placeholder="Сформулируйте синтез. Истории обеих веток сохраняются."></textarea></label>' +
          '<div class="actions"><button type="button" class="btn" id="td-modal-cancel">Отмена</button>' +
          '<button type="submit" class="btn primary">Добавить узел слияния</button></div></form></div>');
      $('#td-modal-cancel').onclick = () => UI.close();
      $('#td-merge-form').onsubmit = e => {
        e.preventDefault();
        const source = this.branch(item.id, $('#td-merge-source').value);
        const title = $('#td-merge-title').value.trim();
        const text = $('#td-merge-text').value.trim();
        if (!source || !title || !text) return;
        if (this.merge(item, target, source, title, text)) {
          UI.close();
          App.renderView();
        }
      };
    },

    openBranchManager(item, branch) {
      if (!branch) return;
      const controls = branch.status === 'active'
        ? '<button class="btn" data-td-modal-status="paused">Приостановить</button>' +
          '<button class="btn" data-td-modal-status="archived">В архив</button>'
        : '<button class="btn primary" data-td-modal-status="active">' +
          (branch.status === 'deleted' ? 'Восстановить ветку' : 'Возобновить') + '</button>';
      UI.open('<div class="td-modal-body"><h3>Управление веткой</h3>' +
        '<div class="td-branch-manager-name"><strong>' + escape(branch.title) + '</strong>' +
          '<span class="td-status-chip td-status-' + escape(branch.status) + '">' + escape(STATUS_LABELS[branch.status]) + '</span></div>' +
        '<p class="muted small">' + escape(branch.description || 'Описание ветки не задано.') + '</p>' +
        '<div class="td-manager-actions"><button class="btn" id="td-branch-edit">Изменить название и описание</button>' + controls +
          (branch.status !== 'deleted' ? '<button class="btn danger" data-td-modal-status="deleted">Удалить ветку</button>' : '') +
        '</div><div class="actions"><button class="btn" id="td-manager-close">Закрыть</button></div></div>');
      $('#td-manager-close').onclick = () => UI.close();
      $('#td-branch-edit')?.addEventListener('click', () => { UI.close(); this.openEditBranchModal(item, branch); });
      $$('[data-td-modal-status]').forEach(button => button.onclick = async () => {
        const status = button.dataset.tdModalStatus;
        if (status === 'deleted') {
          UI.close();
          const yes = await UI.confirm('Пометить ветку «' + branch.title + '» как удалённую? История останется.', 'Удалить ветку');
          if (!yes) return;
        } else {
          UI.close();
        }
        this.setBranchStatus(branch, status);
        if (status !== 'deleted') this.branchId = branch.id;
        App.renderView();
      });
    },

    bindLibrary() {
      const view = Views.reflection;
      const input = $('#reflectionNew');
      const search = $('#reflectionSearch');
       const list = $('#reflectionItems');
       list?.addEventListener('click', event => {
         const button = event.target.closest('[data-td-network]');
         if (!button) return;
         this.openNetworkForThought(button.dataset.tdNetwork, 'library');
       });
      if (input) input.oninput = () => { view.draft = input.value; };
      $('#reflectionAdd')?.addEventListener('click', () => {
        const text = String(view.draft || '').trim();
        if (!text) return input?.focus();
        const item = Ops.saveInbox(text, null, {type:'thought'});
        if (!item) { toast('Не удалось сохранить мысль', 'bad'); return; }
        view.draft = '';
        view.selected = item.id;
        view.search = '';
        App.renderView();
        toast('Мысль записана', null, true);
      });
      if (search) search.oninput = () => {
        const cursor = search.selectionStart;
        view.search = search.value;
        const items = thoughtLibraryItems().sort((a,b) => (b.t || 0) - (a.t || 0));
        const filtered = items.filter(x => !view.search || norm(x.text).includes(norm(view.search)));
        const rows = filtered.map(item => {
          const branches = this.visibleBranches(item.id);
          const node = Ops.thoughtElement(item.id);
          const label = node ? (node.archived ? 'Открыть архивный элемент' : 'Открыть элемент на графе') : 'Преобразовать мысль в элемент графа';
          return '<article class="td-library-row"><button type="button" class="td-library-open" data-act="reflectNote" data-id="' +
            escape(item.id) + '"><span class="td-library-row-head"><span class="td-library-date">' +
            escape(fmtTime(item.t)) + '</span><span class="td-library-meta">' + (branches.length ? branches.length + ' веток · ' : '') +
            ownEvents(item.id).length + ' этапов</span></span><span class="td-library-thought">' +
            escape(clip(item.text, 360)) + '</span></button><button type="button" class="btn sm td-library-network" data-td-network="' +
            escape(item.id) + '" title="Открыть карту связей этой мысли">Связи</button><button type="button" class="btn ghost td-library-wand' +
            (node ? ' converted' : '') + '" data-act="convertThought" data-id="' + escape(item.id) +
            '" title="' + escape(label) + '" aria-label="' + escape(label) + '">' + LGRIcons.glyph('wand') +
            (node ? '<span aria-hidden="true">✓</span>' : '') + '</button></article>';
        }).join('');
        $('#reflectionItems').innerHTML = rows || '<div class="empty">Мысли не найдены.</div>';
        search.focus({preventScroll:true});
        if (cursor !== null) search.setSelectionRange(cursor,cursor);
      };
    },

    bindReflection(item) {
      const view = Views.reflection;
      if (!item) return;
      const state = view.states.get(item.id) || {busy:false,reply:'',sources:[],error:'',conclusion:'',application:'',input:'',mode:'auto',replyProvider:''};
      if (!view.states.has(item.id)) view.states.set(item.id,state);
      const bind = (id, key) => {
        const field = $('#' + id);
        if (field) field.addEventListener('input', () => { state[key] = field.value; });
      };
      ExternalAI.bindMode(state);
      bind('reflectionQuestion','input');
      const run = web => {
        if (state.busy) return;
        const marker = 'Рефлексия · Inbox ' + item.id;
        const saved = (D.s.discoveries || []).filter(x =>
          x.source === marker || ExternalAI.isSource(x.source, marker)
        );
        const linked = [...(D.s.inbox || []), ...(D.s.discoveries || [])].filter(x =>
          x.id !== item.id && (x.nodeIds || []).some(id => (item.nodeIds || []).includes(id))
        );
        const related = [...new Map([...saved, ...linked].map(x => [x.id,x])).values()]
          .sort((a,b) => (b.t || 0) - (a.t || 0)).slice(0,6);
        const context = related.map(x => '[' + (x.date || recordDate(x)) + '] ' +
          (ExternalAI.isSource(x.source) ? 'Материал внешнего ИИ' : 'Запись пользователя') +
          ': ' + String(x.text || '').slice(0,1000) +
          (x.application ? ' | Применение: ' + String(x.application).slice(0,300) : '')
        ).join('\n') || 'Нет сохранённых материалов.';
        const prompt = 'Помоги осмыслить мою мысль, не изменяя граф и не выдавая гипотезы за факты. Отдели наблюдение от интерпретации. Предложи одну полезную альтернативную точку зрения и один вопрос для углубления, не подменяй мой вывод. Используй только предоставленный контекст; материалы ИИ не являются подтверждёнными фактами.\nМоя мысль: ' +
          item.text + '\nМой вопрос: ' + state.input + '\nСвязанный контекст (до 6 записей):\n' + context +
          '\nПредыдущий ответ ИИ в этом сеансе: ' + String(state.reply || '').slice(0,4000);
        const scope = marker;
        if (!web && ExternalAI.shouldUse(state)) {
          ExternalAI.open({prompt,scope,accept:({reply,provider,source,save}) => {
            if (save && !Ops.saveDiscovery({date:todayISO(),text:reply,source,nodeIds:item.nodeIds||[]})) return false;
            state.reply = reply; state.replyProvider = provider; state.sources = []; state.error = '';
            App.renderView();
            return true;
          }});
          return;
        }
        if (!AI.on) {
          state.error = 'Локальный ИИ недоступен. Можно продолжить самостоятельно или включить ИИ в настройках.';
          App.renderView();
          return;
        }
        state.busy = true;
        state.error = '';
        App.renderView();
        (async () => {
          try {
            const queries = web && AI.status?.web ? await AI.confirmWeb(prompt) : null;
            if (web && !queries) {
              state.error = 'Поиск отменён или интернет-источник недоступен.';
              return;
            }
            const result = await AI.ask('assistant', prompt, queries, null);
            state.reply = String(result.reply || '');
            state.replyProvider = '';
            state.sources = Array.isArray(result.sources) ? result.sources : [];
            if (!state.reply) state.error = 'ИИ не вернул содержательный ответ.';
          } catch (error) {
            state.error = 'Не удалось получить ответ: ' + error.message;
          } finally {
            state.busy = false;
            if (App.view === 'reflection' && view.screen === 'workspace' && view.tab === 'reflection') App.renderView();
          }
        })();
      };
      $('#td-question-save-open')?.addEventListener('click', () => {
        const visibleBranches = this.visibleBranches(item.id);
        const branch = visibleBranches.find(x => x.id === this.branchId && x.status === 'active') ||
          visibleBranches.find(x => !x.parentBranchId && x.status === 'active') ||
          visibleBranches.find(x => x.status === 'active');
        const question = String(state.input || '').trim();
        if (!question) return;
        if (!branch || branch.status !== 'active') {
          toast('Для сохранения вопроса сначала создайте или возобновите активную ветку.', 'bad');
          return;
        }
        this.openPreparedEventModal(item,branch,'question',clip(question,64),question,'Сохранить вопрос в историю');
      });
      $('#td-ai-save-open')?.addEventListener('click', () => {
        const visibleBranches = this.visibleBranches(item.id);
        const branch = visibleBranches.find(x => x.id === this.branchId && x.status === 'active') ||
          visibleBranches.find(x => !x.parentBranchId && x.status === 'active') ||
          visibleBranches.find(x => x.status === 'active');
        if (!branch || branch.status !== 'active' || !String(state.reply || '').trim()) {
          toast('Для сохранения ответа ИИ нужна активная ветка.', 'bad');
          return;
        }
        this.openPreparedEventModal(item,branch,'ai_suggestion',clip(state.reply,64),state.reply,'Сохранить ответ ИИ в историю');
      });
      $('#reflectionAsk')?.addEventListener('click', () => run(false));
      $('#reflectionWeb')?.addEventListener('click', () => run(true));
      $('#td-conclusion-open')?.addEventListener('click', () => this.openConclusionModal(item,state));
    },

    bindWorkspace(item) {
      if (!item) return;
      this.ensureSelection(item);
      const view = Views.reflection;
      this.bindDesiredOutcome(item);
       $('#td-workspace-network')?.addEventListener('click', () =>
         this.openNetworkForThought(item.id, 'workspace')
       );
      $$('[data-td-tab]').forEach(button => button.addEventListener('click', () => {
        view.tab = button.dataset.tdTab;
        App.renderView();
      }));
      if (view.tab === 'reflection') {
        this.bindReflection(item);
        return;
      }
      $('#td-root-open')?.addEventListener('click', () => this.openRootModal(item));
      $$('[data-td-restore]').forEach(button => {
        button.addEventListener('click', () => {
          const deleted = this.branch(item.id, button.dataset.tdRestore);
          if (deleted) this.restoreBranch(item, deleted);
        });
      });
      const branches = this.visibleBranches(item.id);
      const branch = this.branch(item.id,this.branchId) || branches[0] || null;
      if (!branch) return;
      $$('[data-td-mode]').forEach(button => button.addEventListener('click', () => {
        this.mode = button.dataset.tdMode;
        App.renderView();
      }));
      $$('[data-td-branch]').forEach(button => {
        const select = () => {
          const selected = this.branch(item.id, button.dataset.tdBranch);
          if (!selected) return;
          this.branchId = selected.id;
          const chain = this.branchEvents(item.id, selected);
          this.eventId = chain.at(-1)?.id || selected.forkEventId || null;
          $$('.td-lane-label, .td-tree-branch-title').forEach(el =>
            el.classList.toggle('selected', el.dataset.tdBranch === selected.id));
          const active = $('.td-active-branch strong');
          if (active) active.textContent = selected.title;
          const status = $('.td-active-branch .td-status-chip');
          if (status) {
            status.textContent = STATUS_LABELS[selected.status] || selected.status;
            status.className = 'td-status-chip td-status-' + selected.status;
          }
        };
        button.addEventListener('click', e => {
          select();
        });
        button.addEventListener('dblclick', e => {
          e.preventDefault();
          this.openBranchReaderModal(item, this.branch(item.id, button.dataset.tdBranch));
        });
        button.addEventListener('keydown',e => {
          if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); select(); }
          if (e.key === 'F2') { e.preventDefault(); this.openEditBranchModal(item, this.branch(item.id, button.dataset.tdBranch)); }
        });
      });
      $$('[data-td-event]').forEach(button => {
        const select = () => {
          const event = ownEvents(item.id).find(x => x.id === button.dataset.tdEvent);
          if (!event) return;
          this.eventId = event.id;
          this.branchId = event.branchId;
          $$('.td-node, .td-tree-event').forEach(el =>
            el.classList.toggle('selected', el.dataset.tdEvent === event.id));
          const selected = $('#td-selection-summary');
          if (selected) selected.innerHTML = '<span class="td-selection-kind">' +
            escape(EVENT_LABELS[event.kind] || event.kind) + '</span><strong>' + escape(event.title) +
            '</strong><button class="btn sm ghost" id="td-event-details">Подробнее</button>';
          $('#td-event-details')?.addEventListener('click', () => this.eventModal(item,event));
        };
        button.addEventListener('click', e => {
          select();
        });
        button.addEventListener('dblclick', e => {
          e.preventDefault();
          this.eventModal(item, ownEvents(item.id).find(x => x.id === button.dataset.tdEvent));
        });
        button.addEventListener('keydown',e => {
          if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); select(); }
          if (e.key === 'F2') {
            e.preventDefault();
            const event = ownEvents(item.id).find(x => x.id === button.dataset.tdEvent);
            if (event) this.openEditEventModal(item,event);
          }
        });
      });
      $('#td-zoom-in')?.addEventListener('click',() => {
        this.zoom = Math.min(1.7,this.zoom + 0.15);
        App.renderView();
      });
      $('#td-zoom-out')?.addEventListener('click',() => {
        this.zoom = Math.max(0.65,this.zoom - 0.15);
        App.renderView();
      });
      $('#td-fit')?.addEventListener('click',() => {
        this.zoom = 1;
        const scroller = $('.td-graph-scroll');
        if (scroller) { scroller.scrollLeft = 0; scroller.scrollTop = 0; }
        App.renderView();
      });
      $('#td-add-event')?.addEventListener('click',() => this.openAddEventModal(item,branch));
      $('#td-fork-open')?.addEventListener('click',() => {
        const event = ownEvents(item.id).find(x => x.id === this.eventId);
        this.openForkModal(item,branch,event);
      });
      $('#td-merge-open')?.addEventListener('click',() => this.openMergeModal(item,branch,branches));
      $('#td-branch-manage')?.addEventListener('click',() => this.openBranchManager(item,branch));
      $('#td-event-details')?.addEventListener('click',() => {
        const event = ownEvents(item.id).find(x => x.id === this.eventId) ||
          (branch.parentBranchId ? ownEvents(item.id).find(x => x.id === branch.forkEventId) : null);
        this.eventModal(item,event);
      });
    }
  };

  Ops.startThoughtDevelopment = itemId => {
    const item = thoughtLibraryItems().find(x => x.id === itemId);
    if (!item) return false;
    TD.createRoot(item);
    return true;
  };

  // Editing the source note does not rewrite the immutable origin event:
  // it appends a visible clarification to the currently active line.
  const originalSaveInbox = Ops.saveInbox;
  Ops.saveInbox = function (text, itemId = null, extra = {}) {
    const previous = itemId ? (D.s.inbox || []).find(x => x.id === itemId) : null;
    const saved = originalSaveInbox.call(this, text, itemId, extra);
    if (saved && previous && previous.text !== saved.text && TD.visibleBranches(saved.id).length) {
      const visible = TD.visibleBranches(saved.id);
      const current = visible.find(x => x.id === TD.branchId);
      const target = current?.status === 'active' ? current :
        visible.find(x => !x.parentBranchId && x.status === 'active') ||
        visible.find(x => x.status === 'active');
      if (target) TD.appendEvent(saved, target, 'reflection', 'Уточнение исходной мысли',
        'Новая формулировка исходной мысли:\n\n' + saved.text);
    }
    return saved;
  };

  const originalSaveDiscovery = Ops.saveDiscovery;
  Ops.saveDiscovery = function (payload = {}) {
    const previous = payload.id ? (D.s.discoveries || []).find(x => x.id === payload.id) : null;
    const saved = originalSaveDiscovery.call(this, payload);
    if (saved && previous && (previous.text !== saved.text || previous.application !== saved.application)) {
      const item = (D.s.inbox || []).find(x =>
        saved.source === 'Рефлексия · Inbox ' + x.id ||
        ExternalAI.isSource(saved.source, 'Рефлексия · Inbox ' + x.id)
      );
      if (item && TD.visibleBranches(item.id).length) {
        const visible = TD.visibleBranches(item.id);
        const current = visible.find(x => x.id === TD.branchId);
        const target = current?.status === 'active' ? current :
          visible.find(x => !x.parentBranchId && x.status === 'active') ||
          visible.find(x => x.status === 'active');
        if (target) TD.appendEvent(item, target, 'conclusion', 'Уточнённый вывод',
          saved.text + (saved.application ? '\n\nПрименение: ' + saved.application : ''));
      }
    }
    return saved;
  };

  const reflection = Views.reflection;
  reflection.screen = reflection.screen || 'library';
  reflection.tab = reflection.tab || 'development';
  reflection.render = function () {
    const item = TD.currentItem();
    if (this.screen === 'workspace' && !item) this.screen = 'library';
    return this.screen === 'workspace' ? TD.workspacePanel(item) : TD.libraryPanel();
  };
  reflection.after = function () {
    if (this.screen === 'workspace') TD.bindWorkspace(TD.currentItem());
    else TD.bindLibrary();
  };

  window.ThoughtDevelopment = TD;
})();
