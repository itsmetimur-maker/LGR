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
      return (D.s.inbox || []).find(x => x.id === Views.reflection.selected) || null;
    },

    branch(thoughtId, branchId) {
      return ownBranches(thoughtId).find(x => x.id === branchId) || null;
    },

    thoughtSelector(item) {
      const options = [...(D.s.inbox || [])]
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
      const branches = ownBranches(item.id);
      if (!branches.length) return;
      let selected = this.branch(item.id, this.branchId);
      if (!selected) {
        selected = branches.find(x => !x.parentBranchId && x.status === 'active')
          || branches.find(x => !x.parentBranchId) || branches[0];
        this.branchId = selected.id;
      }
      const chain = this.branchEvents(item.id, selected);
      if (!chain.some(x => x.id === this.eventId)) this.eventId = chain.at(-1)?.id || selected.forkEventId || null;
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
          title: 'Основная линия', status: 'active', created: stamp, updated: stamp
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

    addBranch(item, parentBranch, forkEventId, title) {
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
          forkEventId, title: clip(title, 64), status: 'active',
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
          const events = chain.map(event =>
            '<button type="button" class="td-tree-event ' + (event.id === this.eventId ? 'selected' : '') +
            '" data-td-event="' + escape(event.id) + '"><span>' + escape(EVENT_LABELS[event.kind] || event.kind) +
            '</span><strong>' + escape(clip(event.title, 46)) + '</strong></button>'
          ).join('') || '<span class="td-tree-empty">Пока нет собственных этапов</span>';
          return '<section class="td-tree-branch" style="--td-depth:' + depth + '">' +
            '<button class="td-tree-branch-title" type="button" data-td-branch="' + escape(branch.id) + '">' +
            '<span class="td-status-dot td-status-' + escape(branch.status) + '"></span>' +
            escape(clip(branch.title, 38)) + '<small>' + escape(STATUS_LABELS[branch.status] || branch.status) + '</small></button>' +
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

      const branchLabels = layouts.map(({branch, y, lane}) =>
        '<g class="td-lane-label" data-td-branch="' + escape(branch.id) + '" role="button" tabindex="0"><rect x="8" y="' + (y - 5) +
        '" width="178" height="82" rx="10"/><circle cx="23" cy="' + (y + 13) +
        '" r="4" class="td-status-dot td-status-' + escape(branch.status) +
        '"/><text x="35" y="' + (y + 17) + '">' + escape(clip(branch.title, 18)) +
        '</text><text class="td-lane-meta" x="20" y="' + (y + 43) + '">' +
        escape(STATUS_LABELS[branch.status] || branch.status) + '</text></g>'
      ).join('');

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
          return '<g class="td-node ' + (event.id === this.eventId ? 'selected' : '') +
            (branch.status === 'archived' || branch.status === 'deleted' ? ' td-node-muted' : '') +
            '" data-td-event="' + escape(event.id) + '" role="button" tabindex="0" aria-label="' +
            escape(EVENT_LABELS[event.kind] + ': ' + event.title) + '">' +
            '<rect x="' + point.x + '" y="' + (point.y + 3) + '" width="' + point.w +
            '" height="' + point.h + '" rx="10"/><text class="td-node-kind" x="' +
            (point.x + 12) + '" y="' + (point.y + 19) + '">' +
            escape(EVENT_LABELS[event.kind] || event.kind) + '</text><text class="td-node-title" x="' +
            (point.x + 12) + '" y="' + (point.y + 41) + '">' + escape(first) +
            (second ? '</text><text class="td-node-title" x="' + (point.x + 12) +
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

    graphPanel(item) {
      if (!item) return '';
      this.ensureSelection(item);
      const branches = ownBranches(item.id);
      if (!branches.length) {
        return '<section class="card td-panel"><div class="td-panel-head"><div><h3>Развитие мысли</h3>' +
          '<p>Создайте основную линию. Исходная запись станет первым узлом истории.</p></div>' +
          this.thoughtSelector(item) + '</div>' +
          '<button class="btn primary" id="td-start">Начать развитие мысли</button></section>';
      }
      const branch = this.branch(item.id, this.branchId) || branches[0];
      const chain = this.branchEvents(item.id, branch);
      const inheritedFork = branch.parentBranchId
        ? ownEvents(item.id).find(x => x.id === branch.forkEventId) || null
        : null;
      const event = chain.find(x => x.id === this.eventId) || chain.at(-1) || inheritedFork;
      const otherBranches = branches.filter(x => x.id !== branch.id && x.status !== 'deleted');
      const branchChoices = otherBranches.map(x => '<option value="' + escape(x.id) + '">' +
        escape(clip(x.title, 40)) + ' · ' + escape(STATUS_LABELS[x.status]) + '</option>').join('');
      const eventChoices = EVENT_TYPES.map(([value, label]) => '<option value="' + value + '">' + label + '</option>').join('');
      const selectedDetail = event
        ? '<div class="td-selected-event"><div class="td-selected-meta">' + escape(EVENT_LABELS[event.kind] || event.kind) +
          ' · ' + escape(new Date(event.created).toLocaleString('ru-RU')) + '</div><h4>' + escape(event.title) +
          '</h4><p>' + escape(event.text) + '</p></div>'
        : '<div class="td-selected-event td-muted">Ветка пока наследует точку ответвления. Добавьте первый этап.</div>';
      const forkAllowed = event && event.branchId === branch.id && FORK_KINDS.has(event.kind) && branch.status === 'active';
      const sourceBranches = otherBranches.filter(x => this.branchEvents(item.id, x).length > 0);
      const sourceOptions = sourceBranches.map(x => '<option value="' + escape(x.id) + '">' +
        escape(clip(x.title, 40)) + '</option>').join('');
      const statusAction = branch.status === 'active'
        ? '<button class="btn sm" data-td-status="paused">Приостановить</button><button class="btn sm" data-td-status="archived">В архив</button>'
        : '<button class="btn sm primary" data-td-status="active">Возобновить</button>';
      const aiReply = String(Views.reflection.states.get(item.id)?.reply || '').trim();
      const aiAlreadySaved = aiReply && ownEvents(item.id).some(x =>
        x.branchId === branch.id && x.kind === 'ai_suggestion' && x.text === aiReply
      );
      const aiSaveButton = aiReply
        ? '<button class="btn sm" id="td-save-ai" ' + (aiAlreadySaved ? 'disabled' : '') + '>' +
          (aiAlreadySaved ? 'Ответ ИИ сохранён' : 'Сохранить ответ ИИ в историю') + '</button>' : '';
      return '<section class="card td-panel">' +
        '<div class="td-panel-head"><div><h3>Развитие мысли</h3><p>Одна ветка — одна линия истории. Ответвление начинается от выбранного вывода, гипотезы или результата.</p></div>' +
        '<div class="td-panel-tools">' + this.thoughtSelector(item) +
        '<div class="td-view-tools"><button class="btn sm ' + (this.mode === 'graph' ? 'primary' : '') + '" data-td-mode="graph">Граф</button>' +
        '<button class="btn sm ' + (this.mode === 'tree' ? 'primary' : '') + '" data-td-mode="tree">Дерево</button></div></div></div>' +
        '<div class="td-map-toolbar">' + (this.mode === 'graph' ?
          '<button class="btn sm" id="td-zoom-out" aria-label="Уменьшить">−</button><button class="btn sm" id="td-zoom-in" aria-label="Увеличить">+</button><button class="btn sm" id="td-fit">Обзор</button>' : '') +
          '<span class="small muted">' + branches.length + ' веток · ' + ownEvents(item.id).length + ' этапов</span></div>' +
        (this.mode === 'graph' ? this.graphSvg(item, branches) :
          '<div class="td-tree-view">' + this.branchTree(branches, null, item.id) + '</div>') +
        '<div class="td-workbench">' +
        '<div class="td-workbench-heading"><div><h4>' + escape(branch.title) + '</h4><span class="td-status-chip td-status-' + escape(branch.status) + '">' +
        escape(STATUS_LABELS[branch.status]) + '</span></div><div class="td-branch-actions">' + statusAction +
        (branch.status !== 'deleted' ? '<button class="btn sm danger" data-td-status="deleted">Удалить ветку</button>' : '') +
        '</div>' + aiSaveButton + '</div>' +
        (event ? selectedDetail : selectedDetail) +
        '<div class="td-forms">' +
        '<form id="td-event-form" class="td-form"><h4>Добавить этап</h4>' +
        '<label class="fld"><span>Тип этапа</span><select id="td-event-kind" class="inp">' + eventChoices + '</select></label>' +
        '<label class="fld"><span>Тезис для узла</span><input id="td-event-title" class="inp" maxlength="64" required placeholder="Короткое название, до 64 символов"></label>' +
        '<label class="fld"><span>Содержание</span><textarea id="td-event-text" class="inp" rows="3" maxlength="20000" required placeholder="Полное содержание останется в истории, не на графе"></textarea></label>' +
        '<button class="btn primary" type="submit">Добавить в ветку</button></form>' +
        '<div class="td-form"><h4>Ответвить от тезиса</h4><p class="small muted">Выберите узел-гипотезу, вывод или результат на графе.</p>' +
        '<label class="fld"><span>Название новой ветки</span><input id="td-branch-title" class="inp" maxlength="64" placeholder="Например: Альтернативное объяснение"></label>' +
        '<button class="btn" id="td-fork" ' + (!forkAllowed ? 'disabled' : '') + '>Создать ответвление</button></div>' +
        '<form id="td-merge-form" class="td-form"><h4>Слить результаты веток</h4>' +
        '<label class="fld"><span>Ветка-источник</span><select id="td-merge-source" class="inp" ' + (!sourceOptions ? 'disabled' : '') + '>' +
        (sourceOptions || '<option value="">Нет завершённых веток для слияния</option>') + '</select></label>' +
        '<label class="fld"><span>Тезис синтеза</span><input id="td-merge-title" class="inp" maxlength="64" placeholder="Общий вывод"></label>' +
        '<label class="fld"><span>Что объединяется и что различается?</span><textarea id="td-merge-text" class="inp" rows="3" maxlength="20000" placeholder="Сформулируйте синтез. Истории обеих веток сохраняются."></textarea></label>' +
        '<button class="btn" type="submit" ' + (!sourceOptions || branch.status !== 'active' ? 'disabled' : '') + '>Добавить узел слияния</button></form>' +
        '</div></div></section>';
    },

    bind(item) {
      if (!item) return;
      this.ensureSelection(item);
      const start = $('#td-start');
      if (start) start.onclick = () => { this.createRoot(item); App.renderView(); };
      $('#td-thought-select')?.addEventListener('change', e => {
        Views.reflection.selected = e.target.value;
        this.thoughtId = e.target.value;
        this.branchId = null;
        this.eventId = null;
        App.renderView();
      });
      $$('[data-td-mode]').forEach(el => el.addEventListener('click', () => {
        this.mode = el.dataset.tdMode; App.renderView();
      }));
      $$('[data-td-event]').forEach(el => {
        const select = () => {
          const eventId = el.dataset.tdEvent;
          const event = ownEvents(item.id).find(x => x.id === eventId);
          if (!event) return;
          this.eventId = eventId;
          this.branchId = event.branchId;
          App.renderView();
        };
        el.addEventListener('click', select);
        el.addEventListener('keydown', e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); select(); } });
      });
      $$('[data-td-branch]').forEach(el => {
        const select = () => {
          this.branchId = el.dataset.tdBranch;
          const branch = this.branch(item.id, this.branchId);
          const chain = this.branchEvents(item.id, branch);
          this.eventId = chain.at(-1)?.id || branch?.forkEventId || null;
          App.renderView();
        };
        el.addEventListener('click', select);
        el.addEventListener('keydown', e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); select(); } });
      });
      $('#td-zoom-in')?.addEventListener('click', () => { this.zoom = Math.min(1.7, this.zoom + 0.15); App.renderView(); });
      $('#td-zoom-out')?.addEventListener('click', () => { this.zoom = Math.max(0.65, this.zoom - 0.15); App.renderView(); });
      $('#td-fit')?.addEventListener('click', () => {
        this.zoom = 1;
        const scroller = $('.td-graph-scroll');
        if (scroller) { scroller.scrollLeft = 0; scroller.scrollTop = 0; }
        App.renderView();
      });
      const branch = this.branch(item.id, this.branchId);
      if (!branch) return;
      $('#td-save-ai')?.addEventListener('click', () => {
        const reply = String(Views.reflection.states.get(item.id)?.reply || '').trim();
        if (!reply) return;
        const saved = this.appendEvent(item, branch, 'ai_suggestion', clip(reply, 64), reply, {author: 'ai'});
        if (saved) App.renderView();
      });
      $$('[data-td-status]').forEach(el => el.addEventListener('click', () => {
        const status = el.dataset.tdStatus;
        if (status === 'deleted' && !confirm('Пометить ветку как удалённую? История и дочерние ветки сохранятся.')) return;
        this.setBranchStatus(branch, status);
        App.renderView();
      }));
      $('#td-event-form')?.addEventListener('submit', e => {
        e.preventDefault();
        const kind = $('#td-event-kind').value;
        const title = $('#td-event-title').value.trim();
        const text = $('#td-event-text').value.trim();
        if (!title || !text) return;
        const event = this.appendEvent(item, branch, kind, title, text);
        if (event) App.renderView();
      });
      $('#td-fork')?.addEventListener('click', () => {
        const event = ownEvents(item.id).find(x => x.id === this.eventId);
        const title = $('#td-branch-title').value.trim();
        if (!event || !title) return;
        if (this.addBranch(item, branch, event.id, title)) App.renderView();
      });
      $('#td-merge-form')?.addEventListener('submit', e => {
        e.preventDefault();
        const source = this.branch(item.id, $('#td-merge-source').value);
        const title = $('#td-merge-title').value.trim();
        const text = $('#td-merge-text').value.trim();
        if (!source || !title || !text) return;
        if (this.merge(item, branch, source, title, text)) App.renderView();
      });
    }
  };

  Ops.startThoughtDevelopment = itemId => {
    const item = (D.s.inbox || []).find(x => x.id === itemId);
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
    if (saved && previous && previous.text !== saved.text && ownBranches(saved.id).length) {
      const current = TD.branch(saved.id, TD.branchId);
      const target = current?.status === 'active' ? current :
        ownBranches(saved.id).find(x => !x.parentBranchId && x.status === 'active') ||
        ownBranches(saved.id).find(x => x.status === 'active');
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
      if (item && ownBranches(item.id).length) {
        const current = TD.branch(item.id, TD.branchId);
        const target = current?.status === 'active' ? current :
          ownBranches(item.id).find(x => !x.parentBranchId && x.status === 'active') ||
          ownBranches(item.id).find(x => x.status === 'active');
        if (target) TD.appendEvent(item, target, 'conclusion', 'Уточнённый вывод',
          saved.text + (saved.application ? '\n\nПрименение: ' + saved.application : ''));
      }
    }
    return saved;
  };

  const reflection = Views.reflection;
  const originalRender = reflection.render;
  const originalAfter = reflection.after;
  reflection.render = function () {
    const html = originalRender.call(this);
    const item = TD.currentItem();
    return '<div class="td-reflection-shell">' + TD.graphPanel(item) + html + '</div>';
  };
  reflection.after = function () {
    originalAfter.call(this);
    const item = TD.currentItem();
    TD.bind(item);
    if (!item) return;
    const state = this.states.get(item.id);
    const questionField = $('#reflectionQuestion');
    if (questionField) {
      const holder = questionField.closest('.fld') || questionField.parentElement;
      const saveQuestion = document.createElement('button');
      saveQuestion.type = 'button';
      saveQuestion.className = 'btn sm';
      saveQuestion.textContent = 'Сохранить вопрос в историю';
      saveQuestion.addEventListener('click', () => {
        const question = String(questionField.value || '').trim();
        if (!question) return questionField.focus();
        const activeBranch = TD.branch(item.id, TD.branchId) || ownBranches(item.id).find(x => !x.parentBranchId);
        if (!activeBranch) {
          toast('Сначала нажмите «Начать развитие мысли»', 'bad');
          return;
        }
        const saved = TD.appendEvent(item, activeBranch, 'question', clip(question, 64), question);
        if (saved) App.renderView();
      });
      holder?.after(saveQuestion);
    }
    const save = $('#reflectionSave');
    if (save && state) {
      const originalClick = save.onclick;
      save.onclick = () => {
        const conclusion = String(state.conclusion || '').trim();
        const application = String(state.application || '').trim();
        if (!conclusion) return originalClick?.();
        let branch = TD.branch(item.id, TD.branchId) || ownBranches(item.id).find(x => !x.parentBranchId);
        if (!branch) {
          TD.createRoot(item);
          branch = TD.branch(item.id, TD.branchId);
        }
        if (!branch || branch.status !== 'active') {
          toast('Чтобы сохранить вывод в историю, сначала возобновите выбранную ветку.', 'bad');
          return;
        }
        const result = originalClick?.();
        if (branch) {
          TD.appendEvent(item, branch, 'conclusion',
            clip(conclusion, 64), conclusion + (application ? '\n\nПрименение: ' + application : ''));
        }
        return result;
      };
    }
  };

  window.ThoughtDevelopment = TD;
})();
