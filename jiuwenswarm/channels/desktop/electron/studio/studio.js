(() => {
  'use strict';

  const studio = window.jiuwendiveStudio;
  const $ = id => document.getElementById(id);
  const modal = $('modal');
  const dialogBody = $('dialog-body');
  const query = $('query');
  const thread = $('thread');
  const selected = new Set();
  const drafts = new Map();
  const subscriptions = [];
  const small = window.matchMedia('(max-width: 720px)');
  const pageSize = 100;
  let filePage = 0;
  let state;
  let tab = 'chat';
  let ocr = false;
  let job;
  let toastTimer;
  let errorMessage = '';
  let pendingWish = '';
  let dialogSubmit;

  const paths = {
    plus: 'M12 5v14M5 12h14',
    close: 'M6 6l12 12M18 6 6 18',
    chat: 'M20 12a8 8 0 0 1-11 7.4L4 21l1.3-5A8 8 0 1 1 20 12ZM8.5 11h7m-7 3h4',
    folder: 'M3 7V6a2 2 0 0 1 2-2h4l3 3h7a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7Zm0 3h18',
    'folder-open': 'M3 17V6a2 2 0 0 1 2-2h4l3 3h6a2 2 0 0 1 2 2m-17 9 2-7h17l-2 7a2 2 0 0 1-2 1H5a2 2 0 0 1-2-1Z',
    grid: 'M4 4h6v6H4zM14 4h6v6h-6zM4 14h6v6H4zM14 14h6v6h-6z',
    external: 'M9 5H5v14h14v-4M13 4h7v7M20 4 10 14',
    sliders: 'M4 7h3m4 0h9M4 17h9m4 0h3M7 7a2 2 0 1 0 4 0 2 2 0 1 0-4 0m6 10a2 2 0 1 0 4 0 2 2 0 1 0-4 0',
    panel: 'M4 4h16a1 1 0 0 1 1 1v14a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V5a1 1 0 0 1 1-1Zm5 0v16',
    edit: 'm4 16-1 5 5-1L21 7l-4-4Zm10-10 4 4',
    import: 'M12 16V3m-5 5 5-5 5 5M4 15v4a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-4',
    down: 'm6 9 6 6 6-6',
    right: 'm9 6 6 6-6 6',
    arrow: 'M4 12h16m-6-6 6 6-6 6',
    'arrow-up': 'M12 20V4M5 11l7-7 7 7',
    books: 'M3 4h4v16H3zM10 4h3v16h-3zM16 5l3-1 3 15-3 1z',
    shield: 'M12 3 4 6v5q0 7 8 10 8-3 8-10V6ZM8.5 12l2.5 2.5 4.5-5',
    refresh: 'M20 11a8 8 0 0 0-14-4L4 10m0-5v5h5M4 13a8 8 0 0 0 14 4l2-3m0 5v-5h-5',
    search: 'M17 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0Zm-2 5 6 6',
    compare: 'M9 4H4v16h5m6-16h5v16h-5M12 3v18M6 9h3m6 6h3',
    audio: 'M3 10v4m4.5-8v12M12 3v18m4.5-14v10M21 10v4',
    file: 'M5 3h9l5 5v13H5zM14 3v6h5M8.5 13h7m-7 3.5h5',
    sparkle: 'M11 4c1 6 2 7 8 8-6 1-7 2-8 8-1-6-2-7-8-8 6-1 7-2 8-8ZM19 2v5m-2.5-2.5h5',
    copy: 'M8 8h12v12H8zM15 5V3H3v12h2',
    export: 'M12 3v13m-5-5 5 5 5-5m-13 5v3a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-3',
    remove: 'M4 7h16M9 4h6M6 7l1 14h10l1-14m-8 4v6m4-6v6',
    summary: 'M4 5h16M4 10h11M4 15h8m5-2v8m-4-4h8',
    extract: 'M9 4H4v5M15 4h5v5M4 15v5h5m6 0h5v-5M8 10h8m-8 4h5',
    duplicates: 'M11 8a5 5 0 1 0 0 8m2 0a5 5 0 1 0 0-8M8 12h8',
    classify: 'M4 4h8l9 9-8 8-9-9Zm5 4a1 1 0 1 0 0 2 1 1 0 1 0 0-2',
    catalog: 'M4 5h16v14H4zM4 10h16M4 15h16M10 5v14',
    check: 'm5 12 4 4L19 6',
    info: 'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0ZM12 11v5m0-9v.5',
    clock: 'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0ZM12 7v5l4 2',
  };

  const tools = [
    ['summary', '内容总结', '梳理主要内容，快速了解资料重点。'],
    ['extract', '提取关键信息', '查找资料中的日期、金额等关键信息。'],
    ['compare', '文件比对', '选择两份文件，查看版本之间的差异。'],
    ['duplicates', '文件查重', '找出重复内容，核对资料是否冗余。'],
    ['classify', '资料分类', '对文件分组，保留原有目录结构。'],
    ['catalog', '生成清单', '整理文件目录，导出一份资料清单。'],
  ];

  function element(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text != null) node.textContent = text;
    return node;
  }

  function icon(name) {
    const namespace = 'http://www.w3.org/2000/svg';
    const svg = document.createElementNS(namespace, 'svg');
    svg.setAttribute('viewBox', '0 0 24 24');
    svg.setAttribute('class', 'icon');
    svg.setAttribute('aria-hidden', 'true');
    const path = document.createElementNS(namespace, 'path');
    path.setAttribute('d', paths[name]);
    svg.append(path);
    return svg;
  }

  function button(action, label, glyph, className = 'button', value) {
    const node = element('button', className);
    node.type = 'button';
    node.dataset.action = action;
    if (value != null) node.dataset.value = value;
    if (glyph) node.append(icon(glyph));
    if (className.includes('icon-btn')) {
      node.title = label;
      node.setAttribute('aria-label', label);
    } else {
      node.append(document.createTextNode(label));
    }
    return node;
  }

  function badge(glyph, tone = 'violet') {
    const node = element('span', 'badge ' + tone);
    node.append(icon(glyph));
    return node;
  }

  function date(value) {
    if (!Number.isFinite(value) || !value) return '';
    return new Date(value).toLocaleString('zh-CN', {
      month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit', hour12: false,
    });
  }

  function bytes(size) {
    if (size < 1024) return size + ' B';
    if (size < 1024 ** 2) return (size / 1024).toFixed(1) + ' KB';
    return (size / 1024 ** 2).toFixed(1) + ' MB';
  }

  function notify(text) {
    clearTimeout(toastTimer);
    $('toast').textContent = text;
    $('toast').hidden = false;
    toastTimer = setTimeout(() => { $('toast').hidden = true; }, 3200);
  }

  function warn(error) {
    errorMessage = error?.message || String(error);
    renderAlerts();
  }

  function warnings(items) {
    const details = element('details', 'warnings');
    const summary = element('summary');
    summary.append(icon('info'), element('span', 'cut', items[0]), icon('down'));
    summary.title = items[0];
    if (items.length > 1) summary.insertBefore(element('small', 'count', items.length), summary.lastElementChild);
    details.append(summary);
    for (const text of items) details.append(element('p', '', text));
    return details;
  }

  function renderAlerts() {
    const alerts = $('alerts');
    alerts.replaceChildren();
    if (!state && thread.firstElementChild) thread.firstElementChild.hidden = !!errorMessage;
    if (errorMessage) {
      const block = element('div', 'error');
      block.setAttribute('role', 'alert');
      block.append(icon('info'), element('span', '', errorMessage));
      if (state) block.append(button('dismiss', '关闭提示', 'close', 'icon-btn'));
      else block.append(button('load', '重新加载', 'refresh'));
      alerts.append(block);
    }
    if (state?.warnings?.length) alerts.append(warnings(state.warnings));
  }

  // Voice requests run in the host, so no local request promise owns their lifetime.
  function receiveProgress(info) {
    if (!job && info.stage === '语音任务') {
      if (modal.open) {
        if ($('wish')) pendingWish = $('wish').value;
        modal.close();
      }
      $('dropzone').hidden = true;
      $('shell').classList.remove('sidebar-open');
      $('toast').hidden = true;
      job = { label: info.stage, external: true, cancellable: true };
      errorMessage = '';
      renderAlerts();
      syncControls();
    }
    if (job?.external && info.stage === '') {
      const cancelled = job.cancelling && info.detail?.includes('已取消');
      job = null;
      syncControls();
      if (cancelled && state) notify(info.detail);
      else warn(info.detail || '语音任务未完成，请重试。');
      return;
    }
    progress(info);
  }

  function progress(info) {
    if (!job || job.cancelling) return;
    $('stage').textContent = info.stage || job.label;
    const total = Number(info.total);
    const done = Math.max(0, Number(info.done) || 0);
    if (total > 0) {
      $('meter').max = total;
      $('meter').value = Math.min(done, total);
    } else {
      $('meter').removeAttribute('value');
    }
    $('detail').textContent = [total > 0 ? done + ' / ' + total : '', info.detail].filter(Boolean).join(' · ');
    $('detail').title = $('detail').textContent;
  }

  function syncControls() {
    $('workspace').setAttribute('aria-busy', String(!!job));
    $('progress').hidden = !job;
    $('cancel').hidden = !job?.cancellable;
    $('cancel').disabled = !!job?.cancelling;
    $('sidebar').inert = !!job || !state || (small.matches && !$('shell').classList.contains('sidebar-open'));
    document.querySelector('.top').inert = !!job || !state;
    $('view-files').inert = !!job;
    $('view-analysis').inert = !!job;
    $('composer').hidden = !state || !!job?.question;
    query.readOnly = !!job;
    $('send').disabled = !!job || !state?.stats.segments || !query.value.trim();
    $('prompts').hidden = !state?.messages.length || !state.stats.segments || !state.agent.skills.length || !!query.value;
  }

  // Keep a single owner for progress and results, including during external activation.
  async function run(label, request, accept, options = {}) {
    if (job) return;
    $('shell').classList.remove('sidebar-open');
    $('toast').hidden = true;
    const active = { label, ...options };
    job = active;
    errorMessage = '';
    renderAlerts();
    syncControls();
    progress({ stage: label });
    if (active.question) renderThread();
    try {
      const result = await request();
      if (job !== active) return;
      if (result != null) accept(result);
    } catch (error) {
      if (job === active) {
        if (state && active.cancelling && error.message?.includes('已取消')) notify(error.message);
        else warn(error);
      }
    } finally {
      if (job === active) {
        job = null;
        syncControls();
        if (active.question) renderThread();
      }
    }
  }

  async function cancel() {
    const active = job;
    if (!active?.cancellable || active.cancelling) return;
    progress({ stage: '正在取消…' });
    active.cancelling = true;
    syncControls();
    try {
      const requested = await studio.cancel();
      if (job !== active || requested) return;
      notify('任务已结束或暂时无法取消');
    } catch (error) {
      if (job === active) warn(error);
    }
    if (job === active) {
      active.cancelling = false;
      syncControls();
      progress({ stage: active.label });
    }
  }

  function openTab(next) {
    tab = next;
    $('toast').hidden = true;
    $('shell').classList.remove('sidebar-open');
    for (const view of document.querySelectorAll('.view')) view.hidden = view.id !== 'view-' + tab;
    for (const item of document.querySelectorAll('nav [data-tab]')) {
      if (item.dataset.tab === tab) item.setAttribute('aria-current', 'page');
      else item.removeAttribute('aria-current');
    }
    syncControls();
    if (tab === 'chat') {
      $('source-label').textContent = (selected.size ? '全部 ' : '') + state.files.length + ' 份资料';
      renderThread();
    }
    if (tab === 'files') renderFiles();
    if (tab === 'analysis') renderAnalysis();
  }

  function applyState(next, destination = tab) {
    const switched = state?.agent.id !== next.agent.id;
    if (switched) {
      selected.clear();
      filePage = 0;
      $('search').value = '';
      query.value = drafts.get(next.agent.id) || '';
      resizeQuery();
    } else {
      const ids = new Set(next.files.map(file => file.id));
      for (const id of selected) if (!ids.has(id)) selected.delete(id);
    }
    state = next;
    thread.replaceChildren();
    $('files').replaceChildren();
    $('recent').replaceChildren();
    errorMessage = '';
    renderAlerts();
    $('agent-name').textContent = state.agent.name;
    $('agent-name').title = state.agent.name;
    $('agent-goal').textContent = state.agent.goal;
    $('agent-goal').title = state.agent.goal;
    $('agents').replaceChildren();
    for (const [i, agent] of state.agents.entries()) {
      const item = button('select', '', null, 'agent', agent.id);
      item.title = agent.name;
      item.append(badge('sparkle', ['violet', 'teal', 'blue', 'gold'][i % 4]), element('span', 'cut', agent.name));
      if (agent.id === state.agent.id) item.setAttribute('aria-current', 'true');
      $('agents').append(item);
    }
    $('nav-count').textContent = state.files.length;
    const retrieval = !state.model.vector ? '关键词检索'
      : state.stats.vectors ? '混合检索'
        : state.stats.segments ? '关键词检索 · 可建立向量索引' : '本地向量已就绪';
    $('engine-name').textContent = retrieval + (state.model.local ? ' · 本地问答' : '');
    query.placeholder = state.stats.segments ? '向资料提问，或输入你想查找的内容…' : '导入资料后，向智能体提问…';
    openTab(switched ? 'chat' : destination);
  }

  function load() {
    return run('正在打开工作台', () => {
      if (!studio) throw new Error('无法连接文件工作台，请从 jiuwendive 桌面端重新打开。');
      return studio.state();
    }, applyState, { cancellable: true });
  }

  function receiveState(next) {
    job = null;
    if (modal.open) modal.close();
    $('dropzone').hidden = true;
    applyState(next, 'chat');
  }

  function importOptions() {
    const options = element('div', 'import-options');
    options.append(
      button('file', '选择文件', 'file', 'button primary'),
      button('folder', '选择文件夹', 'folder'),
    );
    return options;
  }

  function suggestion(text, action = 'suggest') {
    const item = button(action, text, null, 'suggestion', text);
    item.append(icon('arrow'));
    return item;
  }

  function prompts() {
    const choices = element('div', 'suggestions');
    for (const skill of state.agent.skills) choices.append(suggestion(skill));
    showDialog('prompts', '建议提问', [
      element('p', 'intro', '选择一项填入输入框，修改后再发送。'),
      choices,
    ]);
  }

  function welcome() {
    const hero = element('div', 'welcome');
    hero.append($('illustration').content.cloneNode(true));
    if (!state.files.length) {
      hero.append(
        element('h2', '', '从一份资料开始'),
        element('p', '', '把文件或文件夹拖到这里，提问、总结或比对内容。'),
        importOptions(),
      );
      const demo = button('example', '试试示例资料', 'sparkle', 'text-btn demo');
      demo.append(icon('arrow'));
      hero.append(demo);
    } else if (!state.stats.segments) {
      hero.append(
        element('h2', '', '暂时没有可检索的内容'),
        element('p', '', '查看资料库中的提示，或开启图片文字识别后刷新资料。'),
        button('library', '查看资料库', 'folder', 'button primary'),
      );
    } else {
      hero.classList.add('ready');
      hero.append(
        element('h2', '', '想了解资料中的什么？'),
        element('p', '', '已导入 ' + state.files.length + ' 份资料，共 ' + state.stats.segments + ' 个内容片段。'),
      );
      const choices = element('div', 'suggestions');
      for (const skill of state.agent.skills) choices.append(suggestion(skill));
      hero.append(choices);
    }
    return hero;
  }

  function citationButton(citation, label, className) {
    const source = button('preview', label, null, className, citation.fileId);
    source.dataset.segment = citation.segmentId;
    source.title = [citation.name, citation.location, citation.excerpt].filter(Boolean).join('\n');
    return source;
  }

  function catalog(rows) {
    const body = element('div', 'reply-text');
    const wrap = element('div', 'catalog');
    const table = element('table');
    const pager = element('div', 'catalog-pages');
    const range = element('span');
    const previous = element('button', 'text-btn', '上一页');
    const next = element('button', 'text-btn', '下一页');
    const count = rows.length - 1;
    const header = element('tr');
    for (const label of rows[0]) header.append(element('th', '', label));
    let start = 0;
    function display(offset) {
      if (job && body.isConnected) return;
      start = offset;
      const end = Math.min(start + pageSize, count);
      table.replaceChildren(header);
      for (const record of rows.slice(start + 1, end + 1)) {
        const row = element('tr');
        for (const text of record) row.append(element('td', '', text));
        table.append(row);
      }
      wrap.scrollTop = 0;
      range.textContent = (start + 1) + '–' + end + ' / ' + count + ' 份';
      previous.disabled = !start;
      next.disabled = end === count;
    }
    wrap.append(table);
    body.append(wrap);
    if (count > pageSize) {
      previous.addEventListener('click', () => display(start - pageSize));
      next.addEventListener('click', () => display(start + pageSize));
      pager.append(range, previous, next);
      body.append(pager);
    }
    display(0);
    return body;
  }

  function answerBody(answer) {
    const body = element('div', 'reply-text');
    const text = answer.text;
    // Display the library's deterministic output without interpreting document markup.
    if (answer.mode === '资料清单' && text.startsWith('文件\t类型\t大小\t修改时间\n')) {
      const rows = text.split('\n').map(line => line.split('\t'));
      if (rows.every(row => row.length === 4)) return catalog(rows);
    }
    if (answer.mode === '文本对比' && text.includes('\n\n--- ') && text.includes('\n+++ ')) {
      const split = text.indexOf('\n\n--- ');
      const diff = element('div', 'diff');
      for (const [index, line] of text.slice(split + 2).split('\n').entries()) {
        const tone = line.startsWith('+') ? 'added' : line.startsWith('-') ? 'removed' :
          line.startsWith('@@') ? 'diff-hunk' : '';
        const range = /^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@$/.exec(line);
        let display = line;
        if (index === 0 && line.startsWith('--- ')) display = '第一份　' + line.slice(4);
        if (index === 1 && line.startsWith('+++ ')) display = '第二份　' + line.slice(4);
        if (range) display = '第一份第 ' + range[1] + ' 行 · 第二份第 ' + range[2] + ' 行';
        const row = element('div', tone, display);
        if (line !== display) row.title = line;
        diff.append(row);
      }
      body.append(document.createTextNode(text.slice(0, split)), diff);
      return body;
    }
    let cursor = 0;
    for (const match of text.matchAll(/\[(\d{1,2})\]/g)) {
      const citation = answer.citations[Number(match[1]) - 1];
      if (!citation) continue;
      body.append(document.createTextNode(text.slice(cursor, match.index)), citationButton(citation, match[0], 'reference'));
      cursor = match.index + match[0].length;
    }
    body.append(document.createTextNode(text.slice(cursor)));
    return body;
  }

  function answerCard(answer) {
    const card = element('article', 'answer');
    card.dataset.result = answer.id;
    const head = element('div', 'reply-meta');
    head.append(badge('sparkle'), element('strong', 'cut', state.agent.name), element('span', 'cut', answer.mode));
    if (answer.created) head.append(element('time', '', date(answer.created)));
    const actions = element('div', 'reply-actions');
    actions.append(
      button('copy', '复制回答', 'copy', 'text-btn', answer.id),
      button('export', '导出结果', 'export', 'text-btn', answer.id),
    );
    head.append(actions);
    card.append(element('p', 'bubble', answer.question), head, answerBody(answer));
    if (answer.warnings?.length) card.append(warnings(answer.warnings));
    if (answer.citations.length) {
      const group = element('div', 'citations');
      group.append(element('h3', '', '参考资料 · ' + answer.citations.length));
      const list = element('div', 'sources');
      for (const [index, citation] of answer.citations.entries()) {
        const source = citationButton(citation, '', 'source');
        const info = element('div');
        info.append(
          element('strong', 'cut', citation.name),
          element('span', 'cut', [citation.location, citation.excerpt].filter(Boolean).join(' · ')),
        );
        source.append(element('span', 'source-no', index + 1), info, icon('right'));
        list.append(source);
      }
      group.append(list);
      if (answer.citations.length > 2) {
        list.classList.add('collapsed');
        const expand = button('sources', '展开全部来源', 'down', 'text-btn');
        expand.setAttribute('aria-expanded', 'false');
        group.append(expand);
      }
      card.append(group);
    }
    return card;
  }

  function renderThread() {
    if (!state) return;
    const body = element('div', 'thread-content');
    // Keep expanded sources and large tables intact until a full state change.
    const cards = new Map(Array.from(thread.querySelectorAll('[data-result]'), card => [card.dataset.result, card]));
    for (const answer of state.messages) body.append(cards.get(answer.id) || answerCard(answer));
    if (job?.question) {
      const pending = element('article', 'answer pending');
      const head = element('div', 'reply-meta');
      const dots = element('span', 'thinking');
      dots.setAttribute('aria-hidden', 'true');
      dots.append(element('i'), element('i'), element('i'));
      head.append(badge('sparkle'), element('strong', 'cut', state.agent.name), dots);
      pending.append(element('p', 'bubble', job.question), head);
      body.append(pending);
    }
    if (!body.childElementCount) body.append(welcome());
    thread.replaceChildren(body);
    if (state.messages.length || job?.question) {
      const last = body.lastElementChild;
      thread.scrollTop = Math.max(0, last.offsetTop - 20);
    } else {
      thread.scrollTop = 0;
    }
  }

  function resizeQuery() {
    query.rows = 2;
    if (query.value) query.rows = Math.min(5, Math.max(2, Math.ceil(query.scrollHeight / 22)));
  }

  function saveDraft() {
    if (state) drafts.set(state.agent.id, query.value);
    resizeQuery();
    syncControls();
  }

  function ask() {
    const question = query.value.trim();
    if (!question || job || !state?.stats.segments || tab !== 'chat') return;
    run('正在查找相关资料', () => studio.ask(question), answer => {
      query.value = '';
      saveDraft();
      rememberAnswer(answer);
    }, { question, cancellable: true }).then(() => {
      if (!job && tab === 'chat' && !modal.open) query.focus();
    });
  }

  function rememberAnswer(answer) {
    if (!state.messages.some(item => item.id === answer.id)) {
      // The library keeps only the most recent 24 exportable results.
      state = { ...state, messages: [...state.messages, answer].slice(-24), warnings: [] };
      renderAlerts();
    }
  }

  function fileBadge(file) {
    if (file.kind === 'audio') return badge('audio', 'teal');
    if (['csv', 'spreadsheet', 'xls', 'ods'].includes(file.kind)) return badge('catalog', 'teal');
    if (['pdf', 'slides', 'odp'].includes(file.kind)) return badge('file', 'coral');
    if (['word', 'odt', 'mail'].includes(file.kind)) return badge('file', 'blue');
    if (file.kind === 'archive') return badge('folder', 'gold');
    return badge('file');
  }

  function filteredFiles() {
    const term = $('search').value.trim().toLowerCase();
    return term ? state.files.filter(file =>
      (file.name + ' ' + (file.relative || '')).toLowerCase().includes(term)) : state.files;
  }

  function pageFiles(files) {
    return files.slice(filePage * pageSize, (filePage + 1) * pageSize);
  }

  function renderSelection() {
    const filtered = pageFiles(filteredFiles());
    const all = $('select-all');
    all.checked = !!filtered.length && filtered.every(file => selected.has(file.id));
    all.indeterminate = !all.checked && filtered.some(file => selected.has(file.id));
    all.disabled = !filtered.length;
    $('selection').hidden = !state.files.length;
    $('selected-count').textContent = selected.size ? '已选 ' + selected.size + ' 份' : '未选择文件';
    for (const control of document.querySelectorAll('[data-action="clear-selection"]')) {
      control.hidden = !selected.size;
    }
    const compare = document.querySelector('[data-action="compare"]');
    compare.disabled = selected.size !== 2;
    compare.title = compare.disabled ? '请选择两份文件进行比对' : '比对选中的两份文件';
  }

  function renderFiles() {
    const list = $('files');
    const files = filteredFiles();
    filePage = Math.min(filePage, Math.max(0, Math.ceil(files.length / pageSize) - 1));
    $('pages').hidden = files.length <= pageSize;
    $('file-range').textContent = (filePage * pageSize + 1) + '–' + Math.min(files.length, (filePage + 1) * pageSize) +
      ' / ' + files.length + ' 份';
    document.querySelector('[data-action="previous"]').disabled = filePage === 0;
    document.querySelector('[data-action="next"]').disabled = (filePage + 1) * pageSize >= files.length;
    $('file-stats').textContent = state.files.length + ' 份文件 · ' + state.stats.segments + ' 个片段 · ' +
      bytes(state.files.reduce((sum, file) => sum + file.size, 0));
    $('search').parentElement.hidden = !state.files.length;
    $('file-head').hidden = !state.files.length;
    document.querySelector('[data-action="refresh"]').disabled = !state.files.length;
    list.replaceChildren();
    if (!files.length) {
      const empty = element('div', 'empty-list');
      if (state.files.length) {
        empty.append(element('p', '', '没有匹配的文件'), button('reset-search', '清除搜索', 'close', 'text-btn'));
      } else {
        empty.append(element('p', '', '还没有资料。拖放文件到这里，或选择导入。'), importOptions());
      }
      list.append(empty);
    }
    for (const file of pageFiles(files)) {
      const row = element('div', 'file-row');
      const name = element('div', 'file-name');
      const selectedFile = element('input');
      selectedFile.type = 'checkbox';
      selectedFile.dataset.file = file.id;
      selectedFile.checked = selected.has(file.id);
      selectedFile.setAttribute('aria-label', '选择 ' + file.name);
      const preview = button('preview', '', null, 'file-preview', file.id);
      preview.title = '预览 ' + (file.relative || file.name);
      const info = element('span', 'file-info');
      const relative = file.relative && file.relative !== file.name ? file.relative : '';
      info.append(element('strong', 'cut', file.name), element('span', 'cut',
        [bytes(file.size), relative || date(file.modified)].filter(Boolean).join(' · ')));
      preview.append(fileBadge(file), info);
      name.append(selectedFile, preview);
      const issues = file.warnings || [];
      const recording = file.kind === 'audio' && !file.indexed;
      const status = button(recording ? 'preview' : 'file-info', '', null, 'file-status', file.id);
      status.title = recording ? '预览并选择是否在本机转写' : issues.length ? issues.join('\n') : '查看文件详情';
      status.append(
        element('span', 'status-dot ' + (!file.indexed || issues.length ? 'attention' : '')),
        document.createTextNode(recording ? '待转写' : !file.indexed ? '未索引' : file.segments + ' 个片段'),
      );
      if (issues.length) status.append(icon('info'));
      const operations = element('div', 'file-actions');
      operations.append(
        button('reveal', '在文件管理器中显示 ' + file.name, 'folder-open', 'icon-btn', file.id),
        button('remove', '从资料库移除 ' + file.name, 'remove', 'icon-btn', file.id),
      );
      row.append(name, status, operations);
      list.append(row);
    }
    renderSelection();
  }

  function changePage(page) {
    filePage = page;
    renderFiles();
    $('files').scrollTop = 0;
  }

  function renderAnalysis() {
    $('scope-label').textContent = selected.size ? '已选 ' + selected.size + ' 份资料' : '全部资料 · ' + state.files.length + ' 份';
    document.querySelector('[data-action="bundle"]').disabled = !state.files.length;
    renderSelection();
    const grid = $('tools');
    grid.replaceChildren();
    if (!state.files.length) grid.append(importOptions());
    for (const [i, [key, name, description]] of tools.entries()) {
      const item = button('analyze', '', null, 'tool', key);
      item.disabled = !state.files.length;
      item.append(
        badge(key, ['violet', 'blue', 'teal', 'gold', 'coral', 'blue'][i]),
        element('strong', '', name),
        element('span', 'tool-hint', description),
        icon('arrow'),
      );
      grid.append(item);
    }
    const recent = $('recent');
    recent.replaceChildren();
    if (state.messages.length) recent.append(element('h3', '', '最近的结果'));
    for (const message of state.messages.slice(-5).reverse()) {
      const item = button('result', '', null, 'result-link', message.id);
      item.append(icon('clock'), element('span', 'cut', message.question), element('time', '', date(message.created)), icon('right'));
      recent.append(item);
    }
  }

  function analyze(operation) {
    if (operation === 'compare' && selected.size !== 2) {
      openTab('files');
      notify('请勾选两份文件，再点击「比对」');
      return;
    }
    const title = tools.find(item => item[0] === operation)[1];
    const ids = [...selected];
    openTab('chat');
    run('正在分析资料', () => studio.analyze(operation, ids), rememberAnswer, {
      question: title + ' · ' + (ids.length || state.files.length) + ' 份资料',
      cancellable: true,
    });
  }

  function showDialog(kind, title, content, actions = [], submit) {
    $('shell').classList.remove('sidebar-open');
    syncControls();
    modal.dataset.kind = kind;
    $('dialog-title').textContent = title;
    dialogBody.replaceChildren(...content);
    $('dialog-actions').replaceChildren(...actions);
    dialogSubmit = submit;
    if (!modal.open) modal.showModal();
    dialogBody.scrollTop = 0;
    const first = modal.querySelector('textarea, input[type="text"]');
    if (first) {
      first.focus();
      first.select();
    } else if (kind === 'remove') {
      $('dialog-actions').firstElementChild.focus();
    } else {
      modal.querySelector('button').focus();
    }
  }

  function confirmActions(label, danger = false) {
    return [
      button('close', '取消'),
      button('submit', label, null, danger ? 'button danger' : 'button primary'),
    ];
  }

  function option(action, title, description, glyph, value) {
    const item = button(action, '', null, 'option', value);
    const meta = element('span');
    meta.append(element('strong', '', title), element('span', '', description));
    item.append(icon(glyph), meta, icon('right'));
    return item;
  }

  function toggleOcr() {
    const label = element('label', 'ocr');
    const check = element('input');
    check.type = 'checkbox';
    check.checked = ocr;
    check.addEventListener('change', () => { ocr = check.checked; });
    const meta = element('span');
    meta.append(
      element('strong', '', '识别图片和扫描件中的文字'),
      element('span', '', '用于本次工作台内的导入和刷新，识别可能需要更长时间。'),
    );
    label.append(check, meta);
    return label;
  }

  function importMenu() {
    const content = [
      option('file', '选择文件', '支持 PDF、办公文档、表格、文本、代码、图片、邮件和录音等。', 'file'),
      option('folder', '选择文件夹', '将文件夹中的资料加入当前智能体。', 'folder'),
      toggleOcr(),
      option('example', '试试示例资料', '导入两版报销办法、采购明细和项目周报。', 'sparkle'),
    ];
    if (state.messages.length) {
      content.push(element('p', 'warning-text', '重新导入已更改的文件或补做文字识别，会清空当前智能体的历史回答。'));
    }
    showDialog('import', '导入资料', content);
  }

  function refresh() {
    const start = () => run('正在刷新资料', () => studio.refresh(ocr), applyState, { cancellable: true });
    if (!state.messages.length) return start();
    showDialog('refresh', '刷新资料库？', [
      element('p', 'intro', '将重新检查已导入的文件和文件夹。原文件会保留。'),
      element('p', 'warning-text', '如果已有资料发生变化、无法读取或需要补做文字识别，当前智能体的历史回答会被清空。请先导出需要保留的回答。'),
    ], confirmActions('刷新资料'), () => {
      modal.close();
      start();
    });
  }

  function addMaterials(request) {
    if (modal.open) modal.close();
    run('正在导入资料', request, next => {
      $('search').value = '';
      filePage = 0;
      selected.clear();
      applyState(next, tab === 'files' ? 'files' : 'chat');
      if (!next.warnings.length && next.messages.length && tab === 'chat') {
        notify('资料库现有 ' + next.files.length + ' 份资料');
      }
    }, { cancellable: true });
  }

  function createAgent() {
    const wish = element('textarea');
    wish.rows = 4;
    wish.maxLength = 600;
    wish.id = 'wish';
    wish.value = pendingWish;
    wish.setAttribute('aria-label', '描述文件智能体的用途');
    wish.placeholder = '例如，帮我整理报销制度，对比不同版本，找出金额和时间限制。';
    const examples = element('div', 'suggestions');
    for (const [name, text] of [
      ['合同审阅', '帮我审阅合同，提取各方名称、关键金额和到期时间，比对版本差异。'],
      ['项目跟进', '整理项目周报和会议纪要，汇总进展、风险和需要跟进的事项。'],
      ['资料研究', '整理研究资料和笔记，提取主要观点并标明出处。'],
    ]) {
      const sample = button('wish', name, null, 'suggestion', text);
      examples.append(sample);
    }
    const actions = confirmActions('创建智能体');
    actions[1].disabled = !wish.value.trim();
    wish.addEventListener('input', () => { actions[1].disabled = !wish.value.trim(); });
    showDialog('create', '新建智能体', [
      element('p', 'intro', '描述你想处理的资料，以及希望它帮你做什么。'),
      wish,
      examples,
      button('import-template', '从 .jiuwenagent 模板导入', 'import', 'text-btn template-link'),
    ], actions, () => {
      const text = wish.value.trim();
      if (!text) return;
      pendingWish = text;
      modal.close();
      run('正在创建智能体', () => studio.create(text), next => {
        pendingWish = '';
        applyState(next, 'chat');
        notify('已创建「' + next.agent.name + '」');
      }, { cancellable: true });
    });
  }

  function renameAgent() {
    const name = element('input');
    name.type = 'text';
    name.maxLength = 40;
    name.id = 'new-name';
    name.setAttribute('aria-label', '智能体名称');
    name.value = state.agent.name;
    const actions = confirmActions('保存');
    actions[1].disabled = true;
    name.addEventListener('input', () => {
      actions[1].disabled = !name.value.trim() || name.value.trim() === state.agent.name;
    });
    showDialog('rename', '重命名智能体', [name], actions, () => {
      const text = name.value.trim();
      if (!text || text === state.agent.name) return;
      modal.close();
      run('正在保存名称', () => studio.rename(text), applyState);
    });
  }

  function canDownloadModel(model) {
    return model?.canDownload === true && !model.available && !model.vector;
  }

  function settings() {
    const { model, stats } = state;
    const metrics = element('div', 'metrics');
    for (const [name, count] of [['资料', stats.files], ['内容片段', stats.segments], ['向量', stats.vectors]]) {
      const metric = element('div');
      metric.append(element('strong', '', count), element('span', '', name));
      metrics.append(metric);
    }
    const content = [
      element('h3', '', state.agent.name),
      metrics,
      element('p', 'intro', model.description),
      element('p', 'intro', model.local ? '已配置本地问答模型。' : '未配置问答模型时，可检索原文并使用分析工具。'),
    ];
    if (canDownloadModel(model)) {
      content.push(option('download', '下载本地检索模型', 'BGE 模型约 95 MB，确认后开始下载。', 'export'));
    }
    if (model.vector) {
      content.push(option('reindex', '重建向量索引', '重新建立当前资料库的向量索引。', 'refresh'));
    }
    content.push(
      toggleOcr(),
      element('h3', 'section-break', '智能体模板'),
      option('export-template', '导出当前智能体', '在其他电脑上复用智能体的设置。', 'export'),
      option('import-template', '导入模板', '从 .jiuwenagent 文件创建智能体。', 'import'),
    );
    showDialog('settings', '检索与设置', content);
  }

  function exportTemplate() {
    showDialog('template', '导出智能体模板', [
      element('p', 'intro', '模板包含名称、目标、建议任务和处理方式，不含文档或索引。分享前请检查你写入的目标。'),
      element('strong', 'agent-title', state.agent.name),
      element('p', 'goal-preview', state.agent.goal),
    ], confirmActions('选择保存位置'), () => {
      modal.close();
      run('正在导出模板', () => studio.exportTemplate(), name => notify('已保存 ' + name));
    });
  }

  function removeFile(id) {
    const file = state.files.find(item => item.id === id);
    showDialog('remove', '移除这份资料？', [
      element('strong', 'agent-title', file.name),
      element('p', 'intro', '这会移除当前智能体中该文件的索引，并清空此智能体的全部历史回答。原文件会保留。'),
    ], confirmActions('移除并清空历史', true), () => {
      modal.close();
      run('正在移除资料', () => studio.remove(id), next => {
        applyState(next, 'files');
        notify('已从资料库移除，原文件已保留');
      });
    });
  }

  function fileInfo(id) {
    const file = state.files.find(item => item.id === id);
    const content = [
      element('strong', 'agent-title', file.relative || file.name),
      element('p', 'intro', [bytes(file.size), date(file.modified), file.indexed ?
        file.segments + ' 个内容片段' : '尚未建立索引'].filter(Boolean).join(' · ')),
    ];
    for (const text of file.warnings) content.push(element('p', 'warning-text', text));
    showDialog('info', '文件详情', content, [
      button('reveal', '显示原件', 'folder-open', 'button', id),
      button('preview', '预览内容', 'file', 'button primary', id),
    ]);
  }

  function previewFile(id, segment) {
    if (modal.open) modal.close();
    const partId = segment == null ? undefined : Number(segment);
    const request = () => partId === undefined ? studio.preview(id) : studio.preview(id, partId);
    run('正在打开预览', request, preview => {
      const content = [];
      let target;
      if (preview.kind === 'archive') {
        if (preview.archiveText === false) {
          content.push(element('p', 'intro', '已收录压缩包目录。要按正文提问，可以将包内的文本加入当前助手。'));
          content.push(button('archive-text', '索引包内文本', 'file', 'button', id));
        } else if (preview.archiveText) {
          content.push(element('p', 'intro', '已收录包内可读取的文本。更新压缩包后需重新确认。'));
        } else {
          content.push(element('p', 'intro', '此格式仅收录条目名称和大小。'));
        }
      }
      if (preview.kind === 'audio') {
        if (preview.parts.length) {
          content.push(element('p', 'intro', '以下内容由本机识别。关键数字和人名请按时间段回听原件核实。'));
        } else {
          content.push(element('p', 'intro', '当前只登记了录音文件。转写后，可按内容提问并从回答跳到对应时间段。'));
          const start = button('transcribe', '本机转写录音', 'audio', 'button', id);
          start.dataset.version = preview.recordingVersion;
          content.push(start);
        }
      }
      if (preview.truncated) content.push(element('p', 'warning-text', '仅显示部分内容，完整资料请查看原件。'));
      for (const part of preview.parts) {
        const section = element('section', 'part');
        section.append(element('h3', '', part.location), element('p', '', part.text));
        if (part.id === partId) {
          target = section;
          section.classList.add('cited');
        }
        content.push(section);
      }
      if (!preview.parts.length && preview.kind !== 'audio') {
        content.push(element('p', 'intro', '这份文件没有可预览的文字。'));
      } else if (partId !== undefined && !target) {
        content.unshift(element('p', 'warning-text', '未找到引用的片段，资料可能已刷新。'));
      }
      showDialog('preview', preview.name, content, [
        button('reveal', '在文件管理器中显示', 'folder-open', 'button', id),
        button('close', '关闭', null, 'button primary'),
      ]);
      if (target) target.scrollIntoView({ block: 'center' });
    });
  }

  function transcribe(id, control) {
    const file = state.files.find(row => row.id === id);
    const version = control.dataset.version;
    if (!file || file.kind !== 'audio' || !version) return;
    if (modal.open) modal.close();
    showDialog('recording', '将录音转成文字？', [
      element('strong', 'agent-title', file.name),
      element('p', 'intro', '只处理这份录音，在当前助手的本地资料库保存带时间段的文字和索引。录音里的话不会被当作电脑指令。'),
      element('p', 'intro', '最长 30 分钟，最大 64 MiB。支持 16 位 PCM WAV，其他格式需要本机 FFmpeg。'),
      element('p', 'warning-text', '请确认有权处理这份录音。转写可能有误，原文件将保持不变。'),
    ], confirmActions('确认转写'), () => {
      modal.close();
      run('正在本机转写录音', () => studio.indexRecording(id, version), response => {
        applyState(response);
        openTab('chat');
        query.focus();
      }, { cancellable: true });
    });
  }

  function indexArchive(id) {
    const file = state.files.find(row => row.id === id);
    if (!file || file.kind !== 'archive') return;
    if (modal.open) modal.close();
    showDialog('archive', '将包内文本加入当前助手？', [
      element('strong', 'agent-title', file.name),
      element('p', 'intro', '仅读取本次选择的压缩包，在本机建立文本和检索索引。不会向磁盘解压文件，也不会执行代码。'),
      element('p', 'intro', '支持普通文本、代码和 CSV 等，最多 128 份、每份 1 MiB、合计 4 MiB。跳过隐藏条目、受保护路径和嵌套压缩包。'),
      element('p', 'warning-text', '资料可能包含敏感信息。移除该压缩包时，相关内容将一并移出资料库。'),
    ], confirmActions('加入资料库'), () => {
      modal.close();
      run('正在读取包内文本', () => studio.indexArchive(id), response => {
        applyState(response);
        openTab('chat');
        query.focus();
      }, { cancellable: true });
    });
  }

  function exportResult(id) {
    const grid = element('div', 'export-options');
    for (const [format, name, description, glyph, tone] of [
      ['docx', 'Word', '编辑带来源的报告', 'file', 'blue'],
      ['xlsx', 'Excel', '分表查看结果和来源', 'catalog', 'teal'],
      ['md', 'Markdown', '保留段落和标记', 'summary', 'violet'],
      ['txt', '纯文本', '在文本编辑器中打开', 'file', 'blue'],
      ['csv', 'CSV', '在表格应用中处理', 'catalog', 'teal'],
      ['json', 'JSON', '用于程序读取', 'compare', 'gold'],
    ]) {
      const item = button('save', '', null, 'export-option', id);
      item.dataset.format = format;
      const meta = element('span');
      const title = element('strong', '', name);
      title.append(element('small', '', '.' + format));
      meta.append(title, element('span', '', description));
      item.append(badge(glyph, tone), meta);
      grid.append(item);
    }
    showDialog('export', '导出结果', [
      grid, element('p', 'intro', '仅导出当前结果和引用信息，不附带原文件。同名文件会保留。'),
    ]);
  }

  function exportBundle() {
    const ids = [...selected];
    const files = ids.length ? state.files.filter(file => selected.has(file.id)) : state.files;
    if (!files.length) return;
    const mib = 1024 * 1024;
    const oversized = files.find(file => file.size > 64 * mib);
    const total = files.reduce((sum, file) => sum + file.size, 0);
    const scope = (ids.length ? '已选资料' : '全部资料') + ' · ' + files.length + ' 份';
    if (oversized || total > 512 * mib) {
      const reason = oversized ? '「' + oversized.name + '」超过单份 64 MiB 的上限，请改选其他文件。' :
        '所选原件共 ' + Math.ceil(total / mib) + ' MiB，超过 512 MiB 的上限。请减少选择，分批导出。';
      showDialog('bundle', '需要缩小打包范围', [
        element('strong', 'agent-title', scope), element('p', 'warning-text', reason),
      ], confirmActions('重新选择资料'), () => {
        modal.close();
        openTab('files');
      });
      return;
    }
    const names = files.slice(0, 4).map(file => file.relative || file.name);
    if (files.length > names.length) names.push('另有 ' + (files.length - names.length) + ' 份资料');
    const option = element('label', 'ocr');
    const include = element('input');
    include.type = 'checkbox';
    include.id = 'include-originals';
    include.checked = false;
    const choice = element('span');
    choice.append(
      element('strong', '', '同时附带原件副本'),
      element('span', '', '原件可能含隐藏内容和作者等元数据。每次导出需单独勾选。'),
    );
    option.append(include, choice);
    showDialog('bundle', '导出整理包', [
      element('p', 'intro', '默认只打包已索引文本和资料清单，可选附带原件副本。不会移动或修改原件。'),
      element('p', 'intro', '单份文件不超过 64 MiB，整个整理包不超过 512 MiB。'),
      element('p', 'intro', '有读取提示的文件、脚本、含宏文档和压缩包等仅导出文本或清单。'),
      element('strong', 'agent-title', scope),
      element('p', 'goal-preview', names.join('\n')),
      option,
      element('p', 'warning-text', '提取的文本也可能包含敏感信息，分享前请核对。'),
    ], confirmActions('选择保存位置'), () => {
      const originals = include.checked;
      modal.close();
      run('正在导出整理包', () => studio.exportBundle(ids, originals), name => notify('已保存 ' + name), { cancellable: true });
    });
  }

  async function copyAnswer(id) {
    const answer = state.messages.find(item => item.id === id);
    try {
      await navigator.clipboard.writeText(answer.text);
      notify('已复制回答');
    } catch {
      if (!state.messages.includes(answer) || job || modal.open) return;
      const output = element('textarea');
      output.readOnly = true;
      output.rows = 10;
      output.value = answer.text;
      output.setAttribute('aria-label', '回答原文');
      showDialog('copy', '复制回答', [
        element('p', 'intro', '无法自动写入剪贴板。已选中回答原文，请按 ⌘C 或 Ctrl+C 复制。'),
        output,
      ], [button('close', '关闭', null, 'button primary')]);
    }
  }

  async function reveal(id) {
    try {
      const shown = id ? await studio.reveal(id) : await studio.revealAgent();
      if (!shown) throw new Error('未能显示文件，请确认它仍在原来的位置。');
    } catch (error) {
      if (modal.open) modal.close();
      warn(error);
    }
  }

  const actions = {
    load,
    cancel,
    create: createAgent,
    rename: renameAgent,
    settings,
    'import-menu': importMenu,
    'export-template': exportTemplate,
    'import-template': () => {
      modal.close();
      run('正在导入模板', () => studio.importTemplate(), next => {
        applyState(next, 'chat');
        notify('已创建「' + next.agent.name + '」');
      });
    },
    sidebar: () => {
      $('shell').classList.toggle(small.matches ? 'sidebar-open' : 'sidebar-closed');
      syncControls();
    },
    select: id => {
      if (state.agent.id === id) return openTab('chat');
      run('正在切换智能体', () => studio.select(id), next => applyState(next, 'chat'));
    },
    library: () => openTab('files'),
    file: () => addMaterials(() => studio.importFiles(false, ocr)),
    folder: () => addMaterials(() => studio.importFiles(true, ocr)),
    example: () => addMaterials(() => studio.example()),
    refresh,
    reindex: () => {
      modal.close();
      run('正在重建索引', () => studio.reindex(), applyState, { cancellable: true });
    },
    download: () => {
      if (!canDownloadModel(state.model)) return;
      modal.close();
      run('正在准备检索模型', () => studio.downloadModel(), next => {
        applyState(next);
        settings();
      }, { cancellable: true });
    },
    analyze,
    compare: () => analyze('compare'),
    previous: () => changePage(filePage - 1),
    next: () => changePage(filePage + 1),
    preview: (id, control) => previewFile(id, control.dataset.segment),
    'archive-text': indexArchive,
    transcribe,
    'file-info': fileInfo,
    directory: () => reveal(),
    reveal,
    remove: removeFile,
    copy: copyAnswer,
    export: exportResult,
    bundle: exportBundle,
    save: (id, control) => {
      modal.close();
      run('正在导出结果', () => studio.exportResult(id, control.dataset.format), name => notify('已保存 ' + name));
    },
    result: id => {
      openTab('chat');
      const answer = Array.from(thread.querySelectorAll('.answer')).find(item => item.dataset.result === id);
      answer?.scrollIntoView({ block: 'start' });
    },
    sources: (_, control) => {
      const collapsed = control.previousElementSibling.classList.toggle('collapsed');
      control.replaceChildren(icon('down'), document.createTextNode(collapsed ? '展开全部来源' : '收起来源'));
      control.setAttribute('aria-expanded', String(!collapsed));
    },
    'clear-selection': () => {
      selected.clear();
      if (tab === 'files') renderFiles();
      else renderAnalysis();
    },
    'reset-search': () => {
      $('search').value = '';
      changePage(0);
      $('search').focus();
    },
    suggest: value => {
      if (modal.open) modal.close();
      query.value = value;
      saveDraft();
      query.focus();
    },
    prompts,
    wish: value => {
      $('wish').value = value;
      $('wish').dispatchEvent(new Event('input'));
      $('wish').focus();
    },
    dismiss: () => {
      errorMessage = '';
      renderAlerts();
    },
    submit: () => dialogSubmit?.(),
    close: () => modal.close(),
  };

  function chooseFiles(ids, checked) {
    for (const id of ids) {
      if (checked) selected.add(id);
      else selected.delete(id);
    }
  }

  document.addEventListener('click', event => {
    const control = event.target.closest('button');
    if (!control || control.disabled) return;
    const { action, value, tab: destination } = control.dataset;
    if (job && action !== 'cancel' && action !== 'dismiss') return;
    if (!state && action !== 'load' && action !== 'cancel') return;
    if (destination) openTab(destination);
    else if (action) actions[action](value, control);
  });

  $('search').addEventListener('input', () => changePage(0));
  $('select-all').addEventListener('change', event => {
    chooseFiles(pageFiles(filteredFiles()).map(file => file.id), event.target.checked);
    renderFiles();
  });
  $('files').addEventListener('change', event => {
    if (!event.target.dataset.file) return;
    chooseFiles([event.target.dataset.file], event.target.checked);
    renderSelection();
  });

  $('composer').addEventListener('submit', event => {
    event.preventDefault();
    ask();
  });
  query.addEventListener('input', saveDraft);
  query.addEventListener('keydown', event => {
    if (event.key === 'Enter' && !event.shiftKey && !event.isComposing && event.keyCode !== 229) {
      event.preventDefault();
      ask();
    }
  });
  modal.addEventListener('keydown', event => {
    if (event.isComposing || event.key !== 'Enter') return;
    const submitName = event.target.id === 'new-name';
    const submitWish = event.target.id === 'wish' && (event.metaKey || event.ctrlKey);
    if (submitName || submitWish) {
      event.preventDefault();
      dialogSubmit?.();
    }
  });
  modal.addEventListener('close', () => {
    if (modal.open) return;
    dialogSubmit = undefined;
    $('dialog-title').textContent = '';
    dialogBody.replaceChildren();
    $('dialog-actions').replaceChildren();
  });
  modal.addEventListener('click', event => {
    if (event.target !== modal) return;
    const box = modal.getBoundingClientRect();
    if (event.clientX < box.left || event.clientX > box.right || event.clientY < box.top || event.clientY > box.bottom) {
      modal.close();
    }
  });
  document.addEventListener('keydown', event => {
    if (event.key === 'Escape' && !modal.open && !event.isComposing) {
      $('shell').classList.remove('sidebar-open');
      $('dropzone').hidden = true;
      syncControls();
    }
  });
  small.addEventListener('change', () => {
    $('shell').classList.remove('sidebar-open', 'sidebar-closed');
    syncControls();
  });

  document.addEventListener('dragover', event => {
    event.preventDefault();
    if (!state || job || modal.open || !event.dataTransfer.types.includes('Files')) return;
    event.dataTransfer.dropEffect = 'copy';
    $('drop-detail').textContent = state.agent.name + (ocr ? ' · 已开启图片文字识别' : '') +
      (state.messages.length ? ' · 重新导入已更改的文件或补做文字识别会清空历史回答。' : '');
    $('dropzone').hidden = false;
  });
  document.addEventListener('dragleave', event => {
    if (!event.relatedTarget) $('dropzone').hidden = true;
  });
  document.addEventListener('drop', event => {
    event.preventDefault();
    $('dropzone').hidden = true;
    if (!state || job || modal.open) return;
    const files = Array.from(event.dataTransfer.files);
    if (files.length) addMaterials(() => studio.drop(files, ocr));
  });
  window.addEventListener('pagehide', () => {
    job = null;
    clearTimeout(toastTimer);
    for (const unsubscribe of subscriptions) unsubscribe?.();
  }, { once: true });

  for (const placeholder of document.querySelectorAll('[data-icon]')) {
    placeholder.replaceWith(icon(placeholder.dataset.icon));
  }
  if (studio) subscriptions.push(studio.onProgress(receiveProgress), studio.onState(receiveState));
  load();
})();
