/* Thought Fields: named PM workspaces, built from existing independent thought records. */
(function () {
  'use strict';
  const R = Views.reflection;
  const TD = window.ThoughtDevelopment;
  if (!R || !window.cytoscape) return;

  const safe = value => String(value ?? '').replace(/[&<>"']/g, ch => ({
    '&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'
  }[ch]));
  const allThoughts = () => [...thoughtLibraryItems()].sort((a,b) => (b.t||0)-(a.t||0));
  const allFields = () => [...(D.s.thoughtFields || [])].sort((a,b) => (a.created||0)-(b.created||0));
  const fieldById = id => allFields().find(field => field.id === id) || null;
  const fieldLabel = id => fieldById(id)?.title || 'Другое поле';
  const shortText = (value, limit=180) => {
    const text = String(value || '').replace(/\s+/g,' ').trim();
    return text.length > limit ? text.slice(0,limit-1) + '…' : text;
  };

  R.activeFieldId = R.activeFieldId || null;
  R.search = R.search || '';
  R.newDraft = R.newDraft || '';
  R.pmCy = null;

  function chooseField() {
    const fields = allFields();
    const preferred = R.activeFieldId || D.s.settings.activeThoughtFieldId || null;
    R.activeFieldId = fields.some(field => field.id === preferred) ? preferred : (fields[0]?.id || null);
    return fieldById(R.activeFieldId);
  }
  function fieldIdsForThought(thoughtId) {
    return (D.s.thoughtFieldMemberships || [])
      .filter(link => link.thoughtId === thoughtId)
      .map(link => link.fieldId);
  }
  function hasMembership(thoughtId, fieldId) {
    return !!fieldId && (D.s.thoughtFieldMemberships || []).some(link =>
      link.thoughtId === thoughtId && link.fieldId === fieldId
    );
  }
  function inField(fieldId) {
    return fieldId ? allThoughts().filter(item => hasMembership(item.id, fieldId)) : [];
  }
  function outsideField(fieldId) {
    const items = allThoughts();
    return fieldId ? items.filter(item => !hasMembership(item.id, fieldId)) : items;
  }

  const FIELD_PREVIEW_LIMIT = 3;

  function previewFields(fields, activeId) {
    if (fields.length <= FIELD_PREVIEW_LIMIT) return fields;
    const visible = fields.slice(0, FIELD_PREVIEW_LIMIT);
    if (activeId && !visible.some(item => item.id === activeId)) {
      const active = fields.find(item => item.id === activeId);
      if (active) visible[visible.length - 1] = active;
    }
    return visible;
  }
  function renderPool(items) {
    if (!items.length) return '<div class="tf-empty">Нет мыслей, не включённых в текущее ПМ. Можно записать новую мысль или переключить поле.</div>';
    return items.map(item => {
      const memberships = fieldIdsForThought(item.id);
      const field = memberships.length
        ? memberships.map(id => '<span class="tf-other-field">ПМ: ' + safe(fieldLabel(id)) + '</span>').join('')
        : '<span class="tf-unassigned">Без поля</span>';
      const node = Ops.thoughtElement(item.id);
      const conversionLabel = node
        ? (node.archived ? 'Открыть архивный элемент' : 'Открыть элемент на графе')
        : 'Преобразовать мысль в элемент графа';
      return '<article class="tf-thought-card" draggable="true" data-tf-card="' + safe(item.id) + '">' +
        '<div class="tf-thought-card-main"><small>' + safe(fmtTime(item.t)) + '</small>' +
        '<button type="button" class="tf-thought-text" data-tf-open="' + safe(item.id) + '" title="Открыть развитие мысли">' + safe(shortText(item.text,260)) + '</button>' +
        '<div class="tf-card-meta">' + field + '</div></div>' +
        '<div class="tf-card-actions">' +
        '<button type="button" class="btn sm ghost" data-tf-edit="' + safe(item.id) + '">Изменить</button>' +
        '<button type="button" class="btn sm ghost" data-tf-network="' + safe(item.id) + '">Связи</button>' +
        '<button type="button" class="btn sm ghost td-library-wand' + (node ? ' converted' : '') + '" data-act="convertThought" data-id="' + safe(item.id) +
          '" title="' + safe(conversionLabel) + '" aria-label="' + safe(conversionLabel) + '">' +
          LGRIcons.glyph('wand') + (node ? '<span aria-hidden="true">✓</span>' : '') + '</button>' +
        '<button type="button" class="btn sm" data-tf-add="' + safe(item.id) + '" ' + (!R.activeFieldId ? 'disabled' : '') + '>Добавить в ПМ →</button></div>' +
        '</article>';
    }).join('');
  }

  function renderInspector() {
    const host = $('#tf-inspector');
    if (!host) return;
    const item = allThoughts().find(entry => entry.id === R.selected && hasMembership(entry.id, R.activeFieldId));
    if (!item) {
      host.innerHTML = '<div class="tf-inspector-empty">Выберите мысль на схеме. Чтобы убрать её из ПМ, перетащите узел в правую панель.</div>';
      const linkButton = $('#tf-link-thoughts');
      if (linkButton) linkButton.disabled = true;
      return;
    }
    host.innerHTML = '<div class="tf-inspector-content"><div><strong>Выбрана мысль</strong><p>' + safe(shortText(item.text,280)) + '</p></div>' +
      '<div class="tf-inspector-actions"><button class="btn sm" type="button" data-tf-open="' + safe(item.id) + '">Развитие</button>' +
      '<button class="btn sm" type="button" data-tf-network="' + safe(item.id) + '">Карта связей</button>' +
      '<button class="btn sm" type="button" data-tf-return="' + safe(item.id) + '">Убрать из этого ПМ</button></div></div>';
    const linkButton = $('#tf-link-thoughts');
    if (linkButton) linkButton.disabled = allThoughts().length < 2;
  }

  const PM_DRAG_POINTER_EVENTS = [
    'pointermove','mousemove','pointerup','mouseup','touchmove','touchend'
  ];

  function stopPmDragPointerTracking() {
    if (typeof R.pmDragPointerCleanup === 'function') {
      R.pmDragPointerCleanup();
      R.pmDragPointerCleanup = null;
    }

    const library = document.getElementById('tf-library-pane');
    if (library) library.classList.remove('tf-drop-active');
  }

  function startPmDragPointerTracking() {
    stopPmDragPointerTracking();

    const handler = event => {
      if (!R.dragThoughtId) return;

      const point = event.changedTouches?.[0] || event.touches?.[0] || event;

      if (!Number.isFinite(point.clientX) || !Number.isFinite(point.clientY)) {
        return;
      }

      R.dragPointer = {
        clientX:point.clientX,
        clientY:point.clientY
      };

      // Live visual feedback for the destination pane.
      const library = document.getElementById('tf-library-pane');

      if (library) {
        const rect = library.getBoundingClientRect();

        const inside =
          point.clientX >= rect.left &&
          point.clientX <= rect.right &&
          point.clientY >= rect.top &&
          point.clientY <= rect.bottom;

        library.classList.toggle('tf-drop-active', inside);
      }
    };

    PM_DRAG_POINTER_EVENTS.forEach(type =>
      document.addEventListener(type,handler,true)
    );

    R.pmDragPointerCleanup = () => {
      PM_DRAG_POINTER_EVENTS.forEach(type =>
        document.removeEventListener(type,handler,true)
      );
    };
  }

  function destroyMap() {
    stopPmDragPointerTracking();
    R.dragThoughtId = null;
    R.dragPointer = null;
    R.dragMoved = false;

    if (R.pmCy) { R.pmCy.destroy(); R.pmCy = null; }
    if (TD?.networkCy) { TD.networkCy.destroy(); TD.networkCy = null; }
  }

  function renderMap() {
    destroyMap();
    const host = $('#tf-map');
    if (!host) return;
    const field = chooseField();
    if (!field) {
      host.innerHTML = '<div class="tf-map-empty">Создайте первое поле мыслей, затем добавляйте записи из правой панели. Одна мысль может входить в несколько ПМ.</div>';
      return;
    }
    const items = inField(field.id);
    if (!items.length) {
      host.innerHTML = '<div class="tf-map-empty">Поле пока пустое.<br>Перетащите сюда мысль из правой панели или нажмите «Добавить в ПМ».</div>';
      return;
    }
    host.innerHTML = '';
    const ids = new Set(items.map(item => item.id));
    const links = (D.s.thoughtLinks || []).filter(link => ids.has(link.sourceThoughtId) && ids.has(link.targetThoughtId));
    const elements = [
      ...items.map(item => ({
        group:'nodes',
        data:{
          id:'tf-thought-' + item.id,
          thoughtId:item.id,
          label:shortText(item.text,145),
          background:'#EAF1FB',
          border:'#668DC6'
        },
        classes:item.id === R.selected ? 'tf-selected' : ''
      })),
      ...links.map(link => ({
        group:'edges',
        data:{
          id:'tf-link-' + link.id,
          linkId:link.id,
          source:'tf-thought-' + link.sourceThoughtId,
          target:'tf-thought-' + link.targetThoughtId,
          label:link.kind,
          color:link.kind === 'contradicts' ? '#D36B78' : link.kind === 'supports' ? '#479B89' : '#8B97A5'
        }
      }))
    ];
    R.pmCy = cytoscape({
      container:host,
      elements,
      minZoom:0.16,
      maxZoom:2.5,
      wheelSensitivity:0.27,
      boxSelectionEnabled:true,
      style:[
        {selector:'node',style:{
          shape:'round-rectangle',label:'data(label)',width:'label',height:'label',padding:'16px',
          'font-size':13,'font-weight':600,color:'#263447','text-wrap':'wrap','text-max-width':220,
          'text-valign':'center','text-halign':'center','background-color':'data(background)',
          'border-color':'data(border)','border-width':2,'overlay-opacity':0
        }},
        {selector:'edge',style:{
          width:2.4,'curve-style':'bezier','line-color':'data(color)',
          'target-arrow-color':'data(color)','target-arrow-shape':'triangle',
          'line-cap':'round',opacity:0.88,label:'data(label)','font-size':9,
          color:'data(color)','text-rotation':'autorotate',
          'text-background-color':'#fff','text-background-opacity':0.92,'text-background-padding':3
        }},
        {selector:'node.tf-selected',style:{'background-color':'#FFF3D1','border-color':'#D39A38','border-width':4}},
        {selector:'node:selected',style:{'border-color':'#D39A38','border-width':4,'overlay-opacity':0}}
      ]
    });
    const cy = R.pmCy;
    cy.layout({
      name:'cose',animate:false,fit:true,padding:42,
      nodeRepulsion:9500,idealEdgeLength:175,edgeElasticity:90,
      componentSpacing:95,gravity:0.22,numIter:550
    }).run();
    cy.on('tap','node',event => {
      R.selected = event.target.data('thoughtId');
      cy.nodes().removeClass('tf-selected');
      event.target.addClass('tf-selected');
      renderInspector();
    });
    cy.on('tap','edge',event => {
      const link = (D.s.thoughtLinks || []).find(item => item.id === event.target.data('linkId'));
      if (link && TD?.openNetworkLinkModal) TD.openNetworkLinkModal(link);
    });
    // Track the node directly grabbed by the user.
    cy.on('grabon','node',event => {
      R.dragThoughtId = event.target.data('thoughtId');
      R.dragPointer = null;
      R.dragMoved = false;
      startPmDragPointerTracking();
    });

    cy.on('drag','node',() => {
      if (R.dragThoughtId) R.dragMoved = true;
    });

    // A normal click must clean up tracking.
    // After an actual drag, preserve pointer coordinates until dragfreeon.
    cy.on('freeon','node',() => {
      if (!R.dragMoved) {
        R.dragThoughtId = null;
        R.dragPointer = null;
        stopPmDragPointerTracking();
      }
    });

    // dragfreeon is emitted for the node directly manipulated by the pointer.
    cy.on('dragfreeon','node',event => {
      const id = R.dragThoughtId || event.target.data('thoughtId');
      const pointer = R.dragPointer;
      const moved = R.dragMoved;

      R.dragThoughtId = null;
      R.dragPointer = null;
      R.dragMoved = false;
      stopPmDragPointerTracking();

      if (!moved || !id) return;

      if (!pointer) {
        toast('Не удалось определить место отпускания узла. Повторите перетаскивание.','bad');
        return;
      }

      const library = document.getElementById('tf-library-pane');

      if (!library || !R.activeFieldId) return;

      const rect = library.getBoundingClientRect();

      const insideLibrary =
        pointer.clientX >= rect.left &&
        pointer.clientX <= rect.right &&
        pointer.clientY >= rect.top &&
        pointer.clientY <= rect.bottom;

      if (insideLibrary) {
        setMembership(id,R.activeFieldId,false);
      }
    });
  }

  function setMembership(thoughtId, fieldId, included) {
    if (!(D.s.inbox || []).some(item => item.id === thoughtId)) return;
    if (!fieldId || !fieldById(fieldId)) {
      return toast('Поле мыслей больше не существует.','bad');
    }
    const exists = hasMembership(thoughtId, fieldId);
    if (exists === !!included) return;
    const title = fieldLabel(fieldId);
    R.selected = included ? thoughtId : null;
    Store.change(
      included
        ? 'Добавлена привязка мысли к ПМ «' + title + '»'
        : 'Удалена привязка мысли из ПМ «' + title + '»',
      state => {
        state.thoughtFieldMemberships = Array.isArray(state.thoughtFieldMemberships)
          ? state.thoughtFieldMemberships : [];
        state.thoughtFieldMemberships = state.thoughtFieldMemberships.filter(link =>
          !(link.thoughtId === thoughtId && link.fieldId === fieldId)
        );
        if (included) state.thoughtFieldMemberships.push({thoughtId, fieldId});
      },
      {kind:'thoughtFieldMemberships'}
    );
  }

  function persistActiveField(id) {
    R.activeFieldId = id || null;
    Store.change('Открыто поле мыслей',state => {
      state.settings.activeThoughtFieldId = id || null;
    });
  }

  function openGlobalNetwork(thoughtId) {
    const item = allThoughts().find(entry => entry.id === thoughtId);
    if (!item) return toast('Мысль больше не найдена.','bad');
    R.selected = item.id;
    R.networkReturnScreen = 'library';
    R.screen = 'network';
    App.renderView();
  }

  function openDevelopment(id) {
    if (!TD) return;
    R.selected = id;
    R.screen = 'workspace';
    App.renderView();
  }

  function openFieldModal(field, mode) {
    const creating = mode === 'create';
    UI.open('<div class="tf-modal"><h3>' + (creating ? 'Новое поле мыслей' : 'Переименовать поле мыслей') + '</h3>' +
      '<label class="fld"><span>Название ПМ</span><input id="tf-field-title" class="inp" maxlength="120" required autofocus value="' + safe(field?.title || '') + '"></label>' +
      '<div class="actions"><button type="button" class="btn" data-close>Отмена</button><button type="button" class="btn primary" id="tf-field-save">Сохранить</button></div></div>');
    const input = $('#tf-field-title');
    $('#tf-field-save')?.addEventListener('click',() => {
      const title = input.value.trim();
      if (!title) { input.focus(); return; }
      const stamp = Date.now();
      if (creating) {
        const record = {id:uid('tf'),title,created:stamp,updated:stamp};
        R.activeFieldId = record.id;
        Store.change('Создано поле мыслей «' + title + '»',state => {
          state.thoughtFields = state.thoughtFields || [];
          state.thoughtFields.push(record);
          state.settings.activeThoughtFieldId = record.id;
        },{kind:'thoughtFields'});
      } else {
        Store.change('Переименовано поле мыслей «' + field.title + '»',state => {
          const target = state.thoughtFields.find(item => item.id === field.id);
          if (target) { target.title = title; target.updated = stamp; }
        },{kind:'thoughtFields'});
      }
      UI.close();
      App.renderView();
    });
  }

  function deleteActiveField() {
    const field = fieldById(R.activeFieldId);
    if (!field) return;
    UI.open('<div class="tf-modal"><h3>Удалить поле мыслей?</h3>' +
      '<p>Само поле «' + safe(field.title) + '» будет удалено. Все его мысли останутся в общем списке, их тексты, история и связи сохранятся.</p>' +
      '<div class="actions"><button class="btn" data-close>Отмена</button><button class="btn danger" id="tf-field-delete">Удалить поле</button></div></div>');
    $('#tf-field-delete')?.addEventListener('click',() => {
      const next = allFields().find(item => item.id !== field.id) || null;
      R.activeFieldId = next?.id || null;
      Store.change('Удалено поле мыслей «' + field.title + '»',state => {
        state.thoughtFieldMemberships = (state.thoughtFieldMemberships || [])
          .filter(link => link.fieldId !== field.id);
        state.thoughtFields = state.thoughtFields.filter(item => item.id !== field.id);
        state.settings.activeThoughtFieldId = next?.id || null;
      },{kind:'thoughtFields'});
      UI.close();
      App.renderView();
    });
  }

  function editThought(id) {
    const item = (D.s.inbox || []).find(entry => entry.id === id);
    if (!item) return;
    UI.open('<div class="tf-modal"><h3>Изменить мысль</h3>' +
      '<textarea id="tf-edit-text" class="inp" rows="6" maxlength="20000">' + safe(item.text) + '</textarea>' +
      '<label class="fld"><span>Категория</span><select id="tf-edit-type" class="inp">' + recordOptions(item.type) + '</select></label>' +
      '<div class="actions"><button class="btn" data-close>Отмена</button><button class="btn primary" id="tf-edit-save">Сохранить</button></div></div>');
    $('#tf-edit-save')?.addEventListener('click',() => {
      if (!Ops.saveInbox($('#tf-edit-text').value,id,{type:$('#tf-edit-type').value})) {
        toast('Введите непустую мысль.','bad'); return;
      }
      UI.close();
      App.renderView();
    });
  }

  function bindPoolCards(list = $('#tf-pool-list')) {
    if (!list) return;
    list.querySelectorAll('[data-tf-card]').forEach(card => {
      card.addEventListener('dragstart',event => {
        const id = card.dataset.tfCard;
        event.dataTransfer.effectAllowed = 'move';
        event.dataTransfer.setData('text/plain',id);
        event.dataTransfer.setData('application/x-lifegraph-thought',id);
        card.classList.add('tf-dragging');
      });
      card.addEventListener('dragend',() => card.classList.remove('tf-dragging'));
    });
    list.querySelectorAll('[data-tf-open]').forEach(button => button.addEventListener('click',() => {
      if ($('#modal')?.classList.contains('open')) UI.close();
      openDevelopment(button.dataset.tfOpen);
    }));
    list.querySelectorAll('[data-tf-network]').forEach(button => button.addEventListener('click',() => {
      if ($('#modal')?.classList.contains('open')) UI.close();
      openGlobalNetwork(button.dataset.tfNetwork);
    }));
    list.querySelectorAll('[data-tf-edit]').forEach(button => button.addEventListener('click',() => {
      if ($('#modal')?.classList.contains('open')) UI.close();
      editThought(button.dataset.tfEdit);
    }));
    list.querySelectorAll('[data-tf-add]').forEach(button => button.addEventListener('click',() => {
      if (!R.activeFieldId) return;
      const thoughtId = button.dataset.tfAdd;
      setMembership(thoughtId,R.activeFieldId,true);
      if (list.id === 'tf-pool-modal-list') {
        UI.close();
        App.renderView();
      }
    }));
  }

  function openFieldsModal() {
    const fields = allFields();
    const rows = fields.map(item => {
      const active = item.id === R.activeFieldId;
      return '<button type="button" class="tf-field-modal-item' + (active ? ' active' : '') + '" data-tf-modal-select-field="' + safe(item.id) + '">' +
        '<span class="tf-field-modal-main"><strong>' + safe(item.title) + '</strong><small>' + inField(item.id).length + ' мыслей</small></span>' +
        '<span class="tf-field-modal-status">' + (active ? 'Открыто' : 'Открыть →') + '</span></button>';
    }).join('');
    UI.open('<div class="tf-modal tf-modal-wide tf-fields-modal">' +
      '<div class="tf-modal-head"><h3>Все поля мыслей</h3><span>' + fields.length + '</span></div>' +
      '<p>Одна мысль может одновременно входить в несколько полей. При переключении записи не копируются.</p>' +
      '<div id="tf-fields-modal-list" class="tf-modal-list tf-field-modal-list">' +
        (rows || '<div class="tf-empty">Пока нет полей мыслей.</div>') +
      '</div><div class="actions"><button type="button" class="btn" data-close>Закрыть</button>' +
      '<button type="button" class="btn primary" id="tf-modal-create-field">+ Создать ПМ</button></div></div>');
    $('#tf-fields-modal-list')?.addEventListener('click',event => {
      const button = event.target.closest('[data-tf-modal-select-field]');
      if (!button) return;
      persistActiveField(button.dataset.tfModalSelectField);
      UI.close();
      App.renderView();
    });
    $('#tf-modal-create-field')?.addEventListener('click',() => {
      UI.close();
      openFieldModal(null,'create');
    });
  }

  function openPoolModal() {
    const initialPool = outsideField(R.activeFieldId).filter(item =>
      !R.search || norm(item.text).includes(norm(R.search))
    );
    UI.open('<div class="tf-modal tf-modal-wide tf-pool-modal">' +
      '<div class="tf-modal-head"><h3>Мысли вне активного ПМ</h3><span id="tf-pool-modal-count">' + initialPool.length + '</span></div>' +
      '<input type="search" class="inp" id="tf-pool-modal-search" value="' + safe(R.search) + '" placeholder="Поиск среди мыслей, не включённых в это ПМ">' +
      '<div id="tf-pool-modal-list" class="tf-modal-list tf-pool-modal-list">' + renderPool(initialPool) + '</div>' +
      '<div class="actions"><button type="button" class="btn" data-close>Закрыть</button></div></div>');
    const search = $('#tf-pool-modal-search');
    const list = $('#tf-pool-modal-list');
    search?.addEventListener('input',() => {
      const query = search.value;
      const items = outsideField(R.activeFieldId).filter(item =>
        !query || norm(item.text).includes(norm(query))
      );
      if (list) list.innerHTML = renderPool(items);
      const count = $('#tf-pool-modal-count');
      if (count) count.textContent = String(items.length);
      bindPoolCards(list);
    });
    bindPoolCards(list);
  }

  function fitPoolCards() {
    const list = $('#tf-pool-list');
    if (!list) return;

    const cards = Array.from(list.querySelectorAll('[data-tf-card]'));
    const count = $('#tf-pool-count');
    if (!cards.length) {
      if (count) {
        count.textContent = '0';
        count.title = 'Видно / всего мыслей вне активного ПМ';
      }
      return;
    }

    // Unhide before measuring so a previous narrow viewport does not leave
    // cards permanently excluded when the available height later increases.
    cards.forEach(card => { card.hidden = false; });
    const bounds = list.getBoundingClientRect();
    const rects = cards.map(card => card.getBoundingClientRect());

    let visible = 0;
    rects.forEach((rect,index) => {
      // Only whole cards are shown; the list itself never scrolls.
      const fits = rect.height > 0 &&
        rect.top >= bounds.top - 0.5 &&
        rect.bottom <= bounds.bottom + 0.5;
      cards[index].hidden = !fits;
      if (fits) visible += 1;
    });

    if (count) {
      count.textContent = visible + ' из ' + cards.length;
      count.title = 'Видно / всего мыслей вне активного ПМ';
    }
  }

  function schedulePoolFit() {
    if (typeof window.requestAnimationFrame === 'function') {
      window.requestAnimationFrame(fitPoolCards);
    } else {
      window.setTimeout(fitPoolCards,0);
    }
  }

  function bindPage() {
    const field = chooseField();
    $('#tf-open-fields')?.addEventListener('click',openFieldsModal);
    $('#tf-open-pool')?.addEventListener('click',openPoolModal);
    const fieldsList = $('#tf-fields-list');
    if (fieldsList) fieldsList.addEventListener('click',event => {
      const button = event.target.closest('[data-tf-select-field]');
      if (!button) return;
      persistActiveField(button.dataset.tfSelectField);
      App.renderView();
    });
    $('#tf-create-field')?.addEventListener('click',() => openFieldModal(null,'create'));
    $('#tf-rename-field')?.addEventListener('click',() => openFieldModal(field,'rename'));
    $('#tf-delete-field')?.addEventListener('click',deleteActiveField);
    $('#tf-new-thought')?.addEventListener('input',event => { R.newDraft = event.target.value; });

    // Delegate the composer action from the stable #view root. Store.change()
    // synchronously triggers App.onChange() and replaces the rendered button.
    // Clearing the draft before save prevents the synchronous render from
    // restoring the just-submitted text into the replacement textarea.
    const viewRoot = $('#view');
    if (viewRoot && viewRoot.dataset.tfComposerBound !== '1') {
      viewRoot.dataset.tfComposerBound = '1';
      viewRoot.addEventListener('click',event => {
        const button = event.target.closest('#tf-add-thought');
        if (!button) return;
        event.preventDefault();

        const input = $('#tf-new-thought');
        const text = String(input?.value ?? R.newDraft ?? '').trim();
        if (!text) { input?.focus(); return; }

        const previousSearch = R.search;
        R.newDraft = '';
        R.search = '';

        let saved = null;
        try {
          saved = Ops.saveInbox(text,null,{type:'thought'});
        } catch (error) {
          R.newDraft = text;
          R.search = previousSearch;
          toast('Ошибка сохранения мысли: ' + String(error?.message || error),'bad');
          return;
        }

        if (!saved) {
          R.newDraft = text;
          R.search = previousSearch;
          toast('Не удалось сохранить мысль. Проверьте текст и повторите попытку.','bad');
          return;
        }

        // Ops.saveInbox -> Store.change -> App.onChange already rerendered
        // the current view. Do not call App.renderView() a second time here.
        toast('Мысль записана',null,true);
      });
    }
    const search = $('#tf-search');
    if (search) search.addEventListener('input',() => {
      R.search = search.value;
      const pool = outsideField(R.activeFieldId).filter(item =>
        !R.search || norm(item.text).includes(norm(R.search))
      );
      const list = $('#tf-pool-list');
      if (list) list.innerHTML = renderPool(pool);
      const count = $('#tf-pool-count');
      if (count) count.textContent = String(pool.length);
      const openButton = $('#tf-open-pool');
      if (openButton) {
        openButton.textContent = 'Все мысли вне ПМ (' + pool.length + ')';
        openButton.disabled = pool.length === 0;
      }
      bindPoolCards();
      fitPoolCards();
    });
    // Bind drag and card actions on initial render and after search updates.
    bindPoolCards();

    const map = $('#tf-map');
    if (map) {
      map.addEventListener('dragover',event => {
        if (event.dataTransfer?.types?.includes('text/plain')) {
          event.preventDefault();
          map.classList.add('tf-drop-active');
        }
      });
      map.addEventListener('dragleave',event => {
        if (!map.contains(event.relatedTarget)) map.classList.remove('tf-drop-active');
      });
      map.addEventListener('drop',event => {
        event.preventDefault();
        map.classList.remove('tf-drop-active');
        const id = event.dataTransfer?.getData('application/x-lifegraph-thought') || event.dataTransfer?.getData('text/plain');
        if (id && R.activeFieldId) setMembership(id,R.activeFieldId,true);
      });
    }
    const library = $('#tf-library-pane');
    if (library) {
      library.addEventListener('dragover',event => {
        if (R.dragThoughtId || event.dataTransfer?.types?.includes('application/x-lifegraph-thought')) {
          event.preventDefault();
          library.classList.add('tf-drop-active');
        }
      });
      library.addEventListener('dragleave',event => {
        if (!library.contains(event.relatedTarget)) library.classList.remove('tf-drop-active');
      });
      library.addEventListener('drop',event => {
        const id = event.dataTransfer?.getData('application/x-lifegraph-thought') || event.dataTransfer?.getData('text/plain');
        if (!id && !R.dragThoughtId) return;
        event.preventDefault();
        library.classList.remove('tf-drop-active');
        if (R.activeFieldId) setMembership(id || R.dragThoughtId,R.activeFieldId,false);
        R.dragThoughtId = null;
      });
    }
    $('#tf-inspector')?.addEventListener('click',event => {
      const open = event.target.closest('[data-tf-open]');
      if (open) openDevelopment(open.dataset.tfOpen);
      const network = event.target.closest('[data-tf-network]');
      if (network) openGlobalNetwork(network.dataset.tfNetwork);
      const back = event.target.closest('[data-tf-return]');
      if (back) setMembership(back.dataset.tfReturn,R.activeFieldId,false);
    });
    $('#tf-link-thoughts')?.addEventListener('click',() => {
      if (R.selected && TD?.openNetworkLinkModal) TD.openNetworkLinkModal();
    });

    renderMap();
    renderInspector();
    fitPoolCards();
    if (!R.tfPoolResizeBound) {
      window.addEventListener('resize',schedulePoolFit,{passive:true});
      R.tfPoolResizeBound = true;
    }
  }

  R.render = function () {
    if (this.screen === 'workspace' && TD) {
      const item = thoughtLibraryItems().find(entry => entry.id === this.selected);
      if (item) return TD.workspacePanel(item);
      this.screen = 'library';
    }
    if (this.screen === 'network' && TD) return TD.networkPanel();
    const field = chooseField();
    const fields = allFields();
    const members = inField(field?.id);
    const pool = outsideField(field?.id).filter(item =>
      !this.search || norm(item.text).includes(norm(this.search))
    );
    const selected = members.find(item => item.id === this.selected);
    const relationCount = (D.s.thoughtLinks || []).filter(link =>
      members.some(item => item.id === link.sourceThoughtId) &&
      members.some(item => item.id === link.targetThoughtId)
    ).length;
    const visibleFields = previewFields(fields,field?.id);
    const fieldCards = visibleFields.map(item => {
      const count = inField(item.id).length;
      return '<button type="button" class="tf-field-chip' + (item.id === field?.id ? ' active' : '') + '" data-tf-select-field="' + safe(item.id) + '" title="' + safe(item.title) + '">' +
        '<span class="tf-field-chip-title">' + safe(item.title) + '</span><small>' + count + '</small></button>';
    }).join('');
    return '<div class="tf-workspace">' +
      '<section class="tf-fields-bar">' +
        '<div class="tf-fields-heading"><div><h2>Поля мыслей</h2><p>Выберите пространство для текущего размышления</p></div>' +
          '<div class="tf-field-controls"><button type="button" class="btn sm" id="tf-open-fields">Все ПМ (' + fields.length + ')</button>' +
            '<button type="button" class="btn sm primary" id="tf-create-field">+ Создать ПМ</button>' +
            '<button type="button" class="btn sm" id="tf-rename-field" ' + (!field ? 'disabled' : '') + '>Переименовать</button>' +
            '<button type="button" class="btn sm ghost" id="tf-delete-field" ' + (!field ? 'disabled' : '') + '>Удалить</button></div></div>' +
        '<div id="tf-fields-list" class="tf-fields-list">' + (fieldCards || '<div class="tf-fields-empty">Пока нет полей мыслей. Создайте первое ПМ.</div>') + '</div>' +
      '</section>' +
      '<section class="tf-pane tf-current-pane">' +
        '<header class="tf-pane-header"><div><h2>Карта активного ПМ</h2><p>Добавляйте мысли в ПМ или убирайте только эту привязку</p></div>' +
          '<span class="tf-count">' + members.length + ' мыслей · ' + relationCount + ' связей</span></header>' +
        '<div class="tf-field-summary">' + (field
          ? '<strong>' + safe(field.title) + '</strong><span>Активное поле размышления</span>'
          : '<strong>Создайте первое поле мыслей</strong><span>Каждое ПМ хранит собственный набор мыслей.</span>') +
        '</div>' +
        '<div id="tf-map" class="tf-map" aria-label="Схема текущего поля мыслей">' +
          (!field ? '<div class="tf-map-empty">Нажмите «Создать ПМ», чтобы начать.</div>' :
            (!members.length ? '<div class="tf-map-empty">Перетащите мысль из общего списка сюда.<br>Запись станет частью этого ПМ.</div>' : '')) +
        '</div>' +
        '<div class="tf-map-toolbar"><span>Перетащите узел вправо, чтобы убрать его только из активного ПМ.</span>' +
          '<button type="button" class="btn sm" id="tf-link-thoughts" ' + (!selected || allThoughts().length < 2 ? 'disabled' : '') + '>Связать выбранную</button></div>' +
        '<div id="tf-inspector" class="tf-inspector"></div>' +
      '</section>' +
      '<section class="tf-pane tf-library-pane" id="tf-library-pane">' +
        '<header class="tf-pane-header"><div><h2>Мысли вне активного ПМ</h2><p>Записи могут входить и в другие ПМ</p></div>' +
          '<div class="tf-pool-heading-actions"><span class="tf-count" id="tf-pool-count">' + pool.length + '</span>' +
          '<button type="button" class="btn sm" id="tf-open-pool" ' + (!pool.length ? 'disabled' : '') + '>Все мысли вне ПМ (' + pool.length + ')</button></div></header>' +
        '<div class="tf-new-thought"><textarea id="tf-new-thought" class="inp" rows="2" maxlength="20000" placeholder="Записать новую мысль...">' + safe(this.newDraft) + '</textarea>' +
          '<button type="button" class="btn primary" id="tf-add-thought">Записать</button></div>' +
        '<input type="search" class="inp" id="tf-search" value="' + safe(this.search) + '" placeholder="Поиск по общему списку">' +
        '<div id="tf-pool-list" class="tf-pool-list">' + renderPool(pool) + '</div>' +
      '</section>' +
    '</div>';
  };

  R.after = function () {
    if (this.screen === 'network' && TD) {
      TD.bindNetwork();
      return;
    }
    if (this.screen === 'workspace' && TD) {
      if (TD.networkCy) { TD.networkCy.destroy(); TD.networkCy = null; }
      TD.bindWorkspace(TD.currentItem());
      return;
    }
    if (TD?.networkCy) { TD.networkCy.destroy(); TD.networkCy = null; }
    bindPage();
  };

  // The old single-focus map now opens the matching PM instead.
  if (TD) {
    TD.openNetworkForThought = function (thoughtId) {
      const item = allThoughts().find(entry => entry.id === thoughtId);
      if (!item) return toast('Мысль не найдена.','bad');
      const memberships = fieldIdsForThought(item.id);
      if (!memberships.length) {
        toast('Сначала добавьте эту мысль хотя бы в одно поле мыслей.','bad');
        return;
      }
      const targetFieldId = memberships.includes(R.activeFieldId)
        ? R.activeFieldId : memberships[0];
      persistActiveField(targetFieldId);
      R.screen = 'library';
      App.renderView();
    };
  }
})();
