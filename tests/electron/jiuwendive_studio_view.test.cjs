'use strict';

// An offline fixture for the real renderer. No host files, clipboard or network are used.
function fixture() {
  const agent = {
    id: 'docs',
    name: '文档助手',
    goal: '从本地资料中查找依据、提取要点并比较不同版本。',
    skills: ['总结这批资料的重点', '找出需要跟进的事项', '列出涉及的日期和金额'],
  };
  const records = ['差旅报销办法.md', '差旅报销办法（修订）.md', '采购明细.csv', '项目周报.txt'].map((name, i) => ({
    id: 'file-' + i, name, relative: name, kind: i === 2 ? 'csv' : 'text', size: 1260 + i * 531,
    segments: i + 2, warnings: [], modified: 1795953160000, indexed: true,
  }));
  const answer = {
    id: 'result-1', question: '报销办法修订了哪些内容？',
    text: '差旅申请的提交期限和餐补标准有两处调整。\n\n1. 报销申请由 10 个工作日缩短至 5 个工作日。\n2. 每日餐补由 80 元提高至 100 元。',
    mode: '文件比对', created: 1795953160000, warnings: [],
    citations: [
      { fileId: 'file-0', segmentId: 0, name: records[0].name, location: '第 1 段', excerpt: '差旅结束后 10 个工作日内提交。' },
      { fileId: 'file-1', segmentId: 1, name: records[1].name, location: '第 2 段', excerpt: '差旅结束后 5 个工作日内提交。' },
    ],
  };
  const current = {
    agent, agents: [{ id: agent.id, name: agent.name }], files: [], messages: [], warnings: [],
    stats: { files: 0, segments: 0, vectors: 0 },
    model: { vector: false, local: false, available: false, canDownload: true, description: '正在使用本地关键词检索。' },
  };
  const sample = { ...current, files: records, stats: { files: 4, segments: 14, vectors: 0 } };
  const callbacks = {};
  const api = {
    state: async () => current,
    onState: handler => { callbacks.state = handler; return () => { delete callbacks.state; }; },
    onProgress: handler => { callbacks.progress = handler; return () => { delete callbacks.progress; }; },
    importFiles: async () => sample,
    drop: async () => sample,
    refresh: async () => sample,
    example: async () => sample,
    ask: async question => ({ ...answer, question }),
    analyze: async operation => {
      if (operation === 'compare') return {
        ...answer, id: operation, mode: '文本对比', question: '比较文件',
        text: '− 表示从第一份移除，+ 表示第二份新增。\n\n--- 差旅报销办法.md\n+++ 差旅报销办法（修订）.md' +
          '\n@@ -1,3 +1,4 @@\n-出差结束后 10 个工作日内发起报销，每日餐补 80 元。' +
          '\n+出差结束后 5 个工作日内发起报销，每日餐补 100 元。\n 需附交通票据和审批单。\n+2026 年 7 月 1 日起执行，替代旧版。',
      };
      if (operation === 'catalog') return {
        ...answer, id: operation, mode: '资料清单', question: '生成资料清单', citations: [],
        text: '文件\t类型\t大小\t修改时间\n' + records.map(file =>
          file.name + '\t' + file.kind + '\t' + file.size + ' B\t2026-12-29 09:21').join('\n'),
      };
      return { ...answer, id: operation };
    },
    remove: async id => ({ ...sample, files: records.filter(file => file.id !== id) }),
    reindex: async () => sample,
    downloadModel: async () => ({ ...sample, model: { ...current.model, available: true, vector: true } }),
    create: async goal => ({ ...current, agent: { ...agent, id: 'new', goal, name: '新助手' },
      agents: [...current.agents, { id: 'new', name: '新助手' }] }),
    select: async () => sample,
    rename: async name => ({ ...current, agent: { ...agent, name }, agents: [{ id: 'docs', name }] }),
    importTemplate: async () => ({ ...current, agent: { ...agent, name: '模板助手', id: 'template' } }),
    exportTemplate: async () => '文档助手.jiuwenagent',
    exportResult: async (_id, format) => '比对结果.' + format,
    exportBundle: async () => '整理包.zip',
    preview: async id => ({
      name: records.find(file => file.id === id).name, kind: 'text', truncated: false,
      parts: [
        { id: 0, location: '第 1 段', text: '差旅报销办法（修订）\n适用范围为因公在外地出差的员工。' },
        { id: 1, location: '第 2 段', text: '差旅结束后 5 个工作日内提交报销申请，附交通和住宿票据。' },
        { id: 2, location: '第 3 段', text: '餐补标准为每日 100 元。' },
      ],
    }),
    reveal: async () => true,
    revealAgent: async () => true,
    cancel: async () => true,
  };
  return { api, callbacks, current, sample, answer };
}

if (process.type === 'renderer') {
  const { api, callbacks } = fixture();
  let stop;
  api.ask = () => new Promise((_, reject) => {
    stop = reject;
    callbacks.progress({ stage: '查找本机资料', done: 2, total: 4, detail: '差旅报销办法（修订）.md' });
  });
  api.cancel = async () => {
    stop(new Error('任务已取消，原件未改动'));
    return true;
  };
  require('electron').contextBridge.exposeInMainWorld('jiuwendiveStudio', api);
} else if (process.versions.electron) {
  snapshots();
} else {
  runTests();
}

// Optional visual smoke test. Run this file with Electron and an isolated output directory.
function snapshots() {
  const { app, BrowserWindow } = require('electron');
  const fs = require('node:fs');
  const path = require('node:path');
  const output = process.env.JIUWENDIVE_STUDIO_SNAPSHOT_DIR;
  app.dock?.hide();
  if (!output || !fs.existsSync(output)) {
    console.error('Set JIUWENDIVE_STUDIO_SNAPSHOT_DIR to an isolated output directory.');
    app.exit(1);
    return;
  }
  const profile = fs.mkdtempSync(path.join(output, 'studio-profile-'));
  app.setPath('userData', profile);
  app.once('quit', () => fs.rmSync(profile, { recursive: true, force: true }));
  app.whenReady().then(async () => {
    const win = new BrowserWindow({
      show: false, width: 1080, height: 760, useContentSize: true,
      webPreferences: { preload: __filename, sandbox: true, contextIsolation: true, nodeIntegration: false,
        backgroundThrottling: false },
    });
    const page = win.webContents;
    const errors = [];
    page.on('console-message', (_event, details) => {
      if (details.level === 'error') errors.push(details.message);
    });
    page.on('preload-error', (_event, _file, error) => errors.push(error.message));
    const run = code => page.executeJavaScript(code);
    const click = selector => run('document.querySelector(' + JSON.stringify(selector) + ').click()');
    async function capture(name) {
      await new Promise(resolve => setTimeout(resolve, 140));
      if (errors.length) throw new Error(errors.join('\n'));
      if (win.isVisible()) throw new Error('The test window must remain hidden');
      const picture = await page.capturePage();
      if (picture.isEmpty()) throw new Error('No renderer frame captured');
      fs.writeFileSync(path.join(output, 'studio-' + name + '.png'), picture.toPNG());
      const thumbnail = picture.resize({ width: win.getContentSize()[0] });
      fs.writeFileSync(path.join(output, 'studio-check-' + name + '.png'), thumbnail.toPNG());
      const dimensions = await run('[innerWidth, innerHeight, document.body.scrollWidth, document.body.scrollHeight]');
      if (dimensions[0] < dimensions[2] || dimensions[1] < dimensions[3]) throw new Error('Overflow in ' + name);
      console.log(name, ...dimensions);
    }
    await win.loadFile(path.resolve(__dirname, '../../jiuwenswarm/channels/desktop/electron/studio/index.html'));
    await capture('empty');
    await click('#new-agent');
    await capture('create');
    await click('#modal [data-action="close"]');
    await click('[data-action="example"]');
    await capture('ready');
    await click('nav [data-tab="files"]');
    await click('[data-file="file-0"]');
    await click('[data-file="file-1"]');
    await capture('files');
    await click('nav [data-tab="analysis"]');
    await capture('analysis');
    await click('[data-action="bundle"]');
    await capture('bundle');
    await click('#modal [data-action="close"]');
    await click('[data-value="compare"]');
    await capture('answer');
    await click('.source[data-segment="1"]');
    await capture('preview');
    await click('#modal [data-action="close"]');
    await click('#prompts');
    await capture('prompts');
    await click('#modal [data-action="close"]');
    win.setContentSize(780, 560);
    await capture('small-answer');
    await click('nav [data-tab="files"]');
    await capture('small-files');
    await click('[data-action="settings"]');
    await capture('settings');
    await click('#modal [data-action="close"]');
    win.setContentSize(780, 532);
    await click('nav [data-tab="analysis"]');
    await capture('compact-analysis');
    await click('[data-value="catalog"]');
    await capture('catalog');
    await win.loadFile(path.resolve(__dirname, '../../jiuwenswarm/channels/desktop/electron/studio/index.html'));
    win.setContentSize(780, 560);
    await capture('small-empty');
    win.setContentSize(390, 700);
    await capture('mobile');
    await click('.top [data-action="sidebar"]');
    await capture('mobile-nav');
    win.setContentSize(1080, 760);
    await win.loadFile(path.resolve(__dirname, '../../jiuwenswarm/channels/desktop/electron/studio/index.html'));
    await click('[data-action="example"]');
    await click('.suggestion');
    await click('#send');
    await capture('progress');
    await click('#cancel');
    await capture('cancelled');
    win.destroy();
    app.exit(0);
  }).catch(error => {
    console.error(error);
    app.exit(1);
  });
}

function runTests() {
  const assert = require('node:assert/strict');
  const fs = require('node:fs');
  const path = require('node:path');
  const { test } = require('node:test');
  const { createRequire } = require('node:module');
  const project = path.resolve(__dirname, '../../jiuwenswarm/channels');
  const view = path.join(project, 'desktop/electron/studio');
  const { JSDOM } = createRequire(path.join(project, 'web/frontend/package.json'))('jsdom');
  const source = fs.readFileSync(path.join(view, 'studio.js'), 'utf8');
  const html = fs.readFileSync(path.join(view, 'index.html'), 'utf8');
  const settle = () => new Promise(resolve => setImmediate(resolve));

  async function open(t, configure = () => {}) {
    const data = fixture();
    configure(data);
    const dom = new JSDOM(html, { runScripts: 'outside-only', pretendToBeVisual: true });
    const { window } = dom;
    const { document } = window;
    const calls = [];
    const clipboard = [];
    const find = selector => document.querySelector(selector);
    const click = async selector => {
      assert.ok(find(selector), 'Missing control ' + selector);
      find(selector).click();
      await settle();
    };
    const input = (selector, value) => {
      const node = find(selector);
      node.value = value;
      node.dispatchEvent(new window.Event('input', { bubbles: true }));
    };
    const errors = [];
    window.addEventListener('error', event => errors.push(event.message));
    window.matchMedia = () => ({ matches: false, addEventListener() {} });
    window.navigator.clipboard = { writeText: async text => { clipboard.push(text); } };
    window.HTMLElement.prototype.scrollIntoView = function () { this.dataset.scrolled = 'true'; };
    window.HTMLDialogElement.prototype.showModal = function () { this.open = true; };
    window.HTMLDialogElement.prototype.close = function () {
      this.open = false;
      this.dispatchEvent(new window.Event('close'));
    };
    window.jiuwendiveStudio = Object.fromEntries(Object.entries(data.api).map(([name, method]) => [
      name, (...args) => {
        if (name !== 'onState' && name !== 'onProgress') calls.push([name, ...args]);
        return method(...args);
      },
    ]));
    t.after(() => {
      window.dispatchEvent(new window.Event('pagehide'));
      dom.window.close();
      assert.deepEqual(errors, []);
      assert.deepEqual(data.callbacks, {});
    });
    window.eval(source);
    await settle();
    return { ...data, calls, window, document, find, click, input, clipboard };
  }

  function loaded(data) {
    data.api.state = async () => data.sample;
  }

  test('opening never imports or downloads anything, and suggestions fill the composer without sending', async t => {
    const { calls, click, find } = await open(t);
    assert.deepEqual(calls, [['state']]);
    assert.equal(find('#send').disabled, true);
    await click('[data-action="example"]');
    assert.equal(find('#nav-count').textContent, '4');
    await click('.suggestion');
    assert.equal(find('#query').value, '总结这批资料的重点');
    assert.equal(find('#send').disabled, false);
    assert.deepEqual(calls, [['state'], ['example']]);
  });

  test('keyboard input respects IME composition and multiline drafts, then submits once', async t => {
    const { input, calls, find, window } = await open(t, loaded);
    input('#query', '  找到关键日期  ');
    const enter = options => find('#query').dispatchEvent(
      new window.KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true, ...options }),
    );
    enter({ isComposing: true });
    enter({ shiftKey: true });
    assert.deepEqual(calls, [['state']]);
    enter({});
    enter({});
    await settle();
    assert.deepEqual(calls, [['state'], ['ask', '找到关键日期']]);
    assert.equal(find('#query').value, '');
    assert.equal(find('.bubble').textContent, '找到关键日期');
  });

  test('a file picker cancellation is quiet, OCR applies to a folder, refresh, and the actual dropped File', async t => {
    const { calls, click, find, window, document } = await open(t, data => {
      data.api.importFiles = async folder => folder ? data.sample : null;
    });
    await click('.welcome [data-action="file"]');
    assert.equal(find('#alerts').textContent, '');
    assert.ok(find('.welcome'));
    await click('#import-open');
    await click('.ocr input');
    await click('#modal [data-action="folder"]');
    await click('nav [data-tab="files"]');
    await click('[data-action="refresh"]');
    const file = new window.File(['示例内容'], '项目.txt');
    const drag = type => {
      const event = new window.Event(type, { bubbles: true, cancelable: true });
      Object.defineProperty(event, 'dataTransfer', { value: { types: ['Files'], files: [file] } });
      document.dispatchEvent(event);
      assert.equal(event.defaultPrevented, true);
    };
    drag('dragover');
    assert.equal(find('#dropzone').hidden, false);
    drag('drop');
    await settle();
    assert.equal(find('#dropzone').hidden, true);
    assert.deepEqual(calls.slice(1, 4), [['importFiles', false, false], ['importFiles', true, true], ['refresh', true]]);
    assert.equal(calls.at(-1)[0], 'drop');
    assert.equal(calls.at(-1)[1][0], file);
    assert.equal(calls.at(-1)[2], true);
  });

  test('search limits select-all, comparison requires two ids, and clearing selection restores all-file analysis', async t => {
    const { click, input, calls, find, document } = await open(t, loaded);
    await click('nav [data-tab="analysis"]');
    await click('[data-value="compare"]');
    assert.equal(find('#view-files').hidden, false);
    assert.equal(find('[data-action="compare"]').disabled, true);
    input('#search', '差旅');
    assert.equal(document.querySelectorAll('#files .file-row').length, 2);
    await click('#select-all');
    input('#search', '');
    assert.equal(find('#select-all').indeterminate, true);
    assert.equal(find('[data-action="compare"]').disabled, false);
    await click('[data-action="compare"]');
    assert.equal(calls.at(-1)[0], 'analyze');
    assert.equal(calls.at(-1)[1], 'compare');
    assert.deepEqual([...calls.at(-1)[2]], ['file-0', 'file-1']);
    assert.equal(find('#view-chat').hidden, false);
    await click('nav [data-tab="analysis"]');
    await click('#view-analysis [data-action="clear-selection"]');
    for (const action of ['summary', 'classify', 'extract', 'duplicates', 'catalog']) {
      await click('[data-value="' + action + '"]');
      assert.equal(calls.at(-1)[1], action);
      assert.equal(calls.at(-1)[2].length, 0);
      await click('nav [data-tab="analysis"]');
    }
    await click('#recent .result-link');
    assert.equal(find('.answer[data-result="catalog"]').dataset.scrolled, 'true');
  });

  test('a recording is transcribed only after confirming that specific preview', async t => {
    let included = false;
    const { calls, click, find } = await open(t, data => {
      loaded(data);
      const chosen = data.sample.files[0];
      chosen.name = '会议录音.m4a';
      chosen.kind = 'audio';
      data.api.preview = async () => ({
        name: chosen.name, kind: 'audio', recordingVersion: 'a'.repeat(64), truncated: false,
        parts: included ? [{ id: 135, location: '录音 · 00:00–00:10', text: '周五演示' }] : [],
      });
      data.api.indexRecording = async () => {
        included = true;
        return data.sample;
      };
    });
    await click('nav [data-tab="files"]');
    await click('.file-preview');
    await click('#modal [data-action="transcribe"]');
    assert.match(find('#modal').textContent, /30 分钟/);
    assert.match(find('#modal').textContent, /会议录音.m4a/);
    await click('#modal [data-action="close"]');
    assert.equal(calls.some(([action]) => action === 'indexRecording'), false);
    await click('.file-preview');
    await click('#modal [data-action="transcribe"]');
    await click('#modal [data-action="submit"]');
    assert.deepEqual(calls.at(-1), ['indexRecording', 'file-0', 'a'.repeat(64)]);
    await click('nav [data-tab="files"]');
    await click('.file-preview');
    assert.equal(find('#modal [data-action="transcribe"]'), null);
    assert.match(find('#modal').textContent, /00:00–00:10/);
    assert.match(find('#modal').textContent, /周五演示/);
  });

  test('archive contents require confirmation for the chosen file, once per version', async t => {
    let included = false;
    const { calls, click, find } = await open(t, data => {
      loaded(data);
      const chosen = data.sample.files[0];
      chosen.name = '资料.zip';
      chosen.kind = 'archive';
      data.api.preview = async id => ({
        name: chosen.name, kind: 'archive', archiveText: included, parts: [], truncated: false,
      });
      data.api.indexArchive = async () => {
        included = true;
        return data.sample;
      };
    });
    await click('nav [data-tab="files"]');
    await click('.file-preview');
    await click('#modal [data-action="archive-text"]');
    assert.match(find('#modal').textContent, /4 MiB/);
    assert.match(find('#modal').textContent, /资料.zip/);
    await click('#modal [data-action="close"]');
    assert.equal(calls.some(([action]) => action === 'indexArchive'), false);
    await click('.file-preview');
    await click('#modal [data-action="archive-text"]');
    await click('#modal [data-action="submit"]');
    assert.deepEqual(calls.at(-1), ['indexArchive', 'file-0']);
    assert.equal(find('#view-chat').hidden, false);
    await click('nav [data-tab="files"]');
    await click('.file-preview');
    assert.equal(find('#modal [data-action="archive-text"]'), null);
    assert.match(find('#modal').textContent, /重新确认/);
  });

  test('citations resolve exact source segments, including zero, with explicit reveal', async t => {
    const { click, calls, find, input } = await open(t, loaded);
    input('#query', '定位报销条款');
    await click('#send');
    await click('.source[data-segment="0"]');
    assert.deepEqual(calls.at(-1), ['preview', 'file-0', 0]);
    assert.equal(find('.cited').dataset.scrolled, 'true');
    await click('#modal [data-action="close"]');
    await click('.source[data-segment="1"]');
    assert.deepEqual(calls.at(-1), ['preview', 'file-1', 1]);
    assert.match(find('.cited').textContent, /5 个工作日/);
    await click('#modal [data-action="reveal"]');
    assert.deepEqual(calls.at(-1), ['reveal', 'file-1']);
    await click('#modal [data-action="close"]');
    await click('[data-action="directory"]');
    assert.deepEqual(calls.at(-1), ['revealAgent']);
  });

  test('assistant setup, selection, naming and templates keep separate drafts and require explicit export', async t => {
    const { click, input, find, calls } = await open(t, loaded);
    input('#query', '未发送的问题');
    await click('#new-agent');
    assert.equal(find('#dialog-actions .primary').disabled, true);
    await click('[data-action="wish"]');
    const wish = find('#wish').value;
    await click('[data-action="submit"]');
    assert.deepEqual(calls.at(-1), ['create', wish]);
    assert.equal(find('#query').value, '');
    assert.equal(find('#agent-name').textContent, '新助手');
    await click('.agent[data-value="docs"]');
    assert.equal(find('#query').value, '未发送的问题');
    await click('.rename');
    input('#new-name', '复核助手');
    await click('[data-action="submit"]');
    assert.deepEqual(calls.at(-1), ['rename', '复核助手']);
    await click('[data-action="settings"]');
    await click('[data-action="export-template"]');
    assert.match(find('#dialog-body').textContent, /不含文档或索引/);
    assert.equal(calls.at(-1)[0], 'rename');
    await click('[data-action="submit"]');
    assert.deepEqual(calls.at(-1), ['exportTemplate']);
    assert.match(find('#toast').textContent, /\.jiuwenagent/);
    await click('#new-agent');
    await click('[data-action="import-template"]');
    assert.deepEqual(calls.at(-1), ['importTemplate']);
    assert.equal(find('#agent-name').textContent, '模板助手');
  });

  test('removal explains the history impact, and cancelling does not send a removal', async t => {
    const { click, calls, find } = await open(t, data => {
      loaded(data);
      data.sample.messages = [data.answer];
      data.api.remove = async id => ({
        ...data.sample, files: data.sample.files.filter(file => file.id !== id), messages: [],
      });
    });
    assert.ok(find('.answer'));
    await click('nav [data-tab="analysis"]');
    assert.ok(find('#recent .result-link'));
    await click('nav [data-tab="files"]');
    await click('[data-action="remove"]');
    assert.match(find('#dialog-body').textContent, /历史回答.*原文件会保留/);
    await click('#dialog-actions [data-action="close"]');
    assert.deepEqual(calls, [['state']]);
    await click('[data-action="remove"]');
    await click('[data-action="submit"]');
    assert.deepEqual(calls.at(-1), ['remove', 'file-0']);
    assert.equal(find('#nav-count').textContent, '3');
    assert.equal(find('.answer'), null);
    assert.equal(find('#recent .result-link'), null);
  });

  test('cancellation is immediate and preserves a failed query, with no duplicate request', async t => {
    let reject;
    const { callbacks, input, click, find, calls } = await open(t, data => {
      loaded(data);
      data.api.ask = () => new Promise((_, cancel) => { reject = cancel; });
    });
    input('#query', '付款要求');
    await click('#send');
    callbacks.progress({ stage: '检索中', done: 2, total: 4, detail: '合同' });
    assert.equal(find('#meter').value, 2);
    assert.equal(find('#meter').max, 4);
    assert.match(find('#detail').textContent, /2 \/ 4.*合同/);
    callbacks.progress({ stage: '正在回答', done: 0, total: 0, detail: '' });
    assert.equal(find('#meter').hasAttribute('value'), false);
    await click('#cancel');
    await click('#cancel');
    assert.equal(calls.filter(([name]) => name === 'cancel').length, 1);
    assert.match(find('#stage').textContent, /取消/);
    reject(new Error('任务已取消，原件未改动'));
    await settle();
    assert.equal(find('#progress').hidden, true);
    assert.equal(find('#query').value, '付款要求');
    assert.equal(find('#send').disabled, false);
    assert.equal(find('.answer'), null);
    assert.equal(calls.filter(([name]) => name === 'ask').length, 1);
  });

  test('a new activation invalidates an old running answer and all obsolete progress', async t => {
    let resolve;
    const { input, click, callbacks, current, find, answer } = await open(t, data => {
      loaded(data);
      data.api.ask = () => new Promise(done => { resolve = done; });
    });
    input('#query', '旧问题');
    await click('#send');
    callbacks.state({ ...current, agent: { ...current.agent, name: '新资料', id: 'new' } });
    callbacks.progress({ stage: '无效', total: 0 });
    resolve(answer);
    await settle();
    assert.equal(find('#agent-name').textContent, '新资料');
    assert.equal(find('#progress').hidden, true);
    assert.equal(find('#query').value, '');
    assert.equal(find('.answer'), null);
  });

  test('document text, citations, agent names and errors remain inert even with HTML-like input', async t => {
    const payload = '<img src=x onerror="window.pwned=1"><script>window.pwned=2</script>';
    const { click, input, find, window } = await open(t, data => {
      loaded(data);
      data.sample.agent.name = payload;
      data.sample.files[0].name = payload;
      data.sample.warnings = [payload];
      data.answer.citations[0].name = payload;
      data.answer.text = payload + ' [1]';
      data.api.preview = async () => ({
        name: payload, kind: 'text', truncated: true, parts: [{ id: 0, location: payload, text: payload }],
      });
      data.api.refresh = async () => { throw new Error(payload); };
    });
    assert.equal(find('#agent-name').textContent, payload);
    input('#query', payload);
    await click('#send');
    assert.equal(find('.reply-text').textContent, payload + ' [1]');
    assert.equal(find('.source strong').textContent, payload);
    await click('.reference');
    assert.equal(find('.cited p').textContent, payload);
    assert.match(find('.warning-text').textContent, /部分内容/);
    await click('#modal [data-action="close"]');
    await click('nav [data-tab="files"]');
    assert.equal(find('.file-info strong').textContent, payload);
    await click('[data-action="refresh"]');
    await click('[data-action="submit"]');
    assert.equal(find('.error span').textContent, payload);
    assert.equal(find('img, script:not([src]), [onerror], [onclick], [style]'), null);
    assert.equal(window.pwned, undefined);
  });

  test('custom and keyword-only profiles never offer a model download without a valid backend flag', async t => {
    for (const permission of [false, undefined, 'true']) {
      const { click, calls, find } = await open(t, data => {
        data.current.model.canDownload = permission;
        data.current.model.description = '使用关键词检索。请检查 JIUWENDIVE_EMBEDDING_DIR。';
      });
      await click('[data-action="settings"]');
      assert.match(find('#modal').textContent, /JIUWENDIVE_EMBEDDING_DIR/);
      assert.equal(find('[data-action="download"]'), null);
      assert.equal(find('[data-action="reindex"]'), null);
      assert.deepEqual(calls, [['state']]);
    }
  });

  test('a stale download button cannot request a download after the profile changes', async t => {
    const { click, current, calls } = await open(t);
    await click('[data-action="settings"]');
    current.model.canDownload = false;
    await click('[data-action="download"]');
    assert.deepEqual(calls, [['state']]);
  });

  test('the model download is opt-in and reindex uses the available vector engine', async t => {
    const { calls, click, find } = await open(t, loaded);
    await click('[data-action="settings"]');
    assert.deepEqual(calls, [['state']]);
    assert.equal(find('[data-action="reindex"]'), null);
    await click('[data-action="download"]');
    assert.deepEqual(calls.at(-1), ['downloadModel']);
    assert.equal(find('[data-action="download"]'), null);
    await click('[data-action="reindex"]');
    assert.deepEqual(calls.at(-1), ['reindex']);
  });

  test('version changes and tables are readable; copying and all six exports preserve original identities', async t => {
    const { click, find, document, api, clipboard, calls } = await open(t, loaded);
    await click('nav [data-tab="files"]');
    await click('[data-file="file-0"]');
    await click('[data-file="file-1"]');
    await click('[data-action="compare"]');
    assert.match(find('.diff').textContent, /10 个工作日/);
    assert.match(find('.diff').textContent, /5 个工作日/);
    assert.match(find('.diff-hunk').textContent, /第一份第 1 行 · 第二份第 1 行/);
    assert.ok(find('.reply-meta [data-action="export"]'));
    assert.equal(document.querySelectorAll('.diff .added').length, 3);
    await click('[data-action="copy"]');
    assert.deepEqual(clipboard, [(await api.analyze('compare')).text]);
    for (const format of ['md', 'txt', 'json', 'csv', 'docx', 'xlsx']) {
      await click('[data-action="export"]');
      await click('[data-format="' + format + '"]');
      assert.deepEqual(calls.at(-1), ['exportResult', 'compare', format]);
    }
    await click('nav [data-tab="analysis"]');
    await click('[data-value="catalog"]');
    assert.equal(document.querySelectorAll('.catalog th').length, 4);
    assert.equal(document.querySelectorAll('.catalog td').length, 16);
  });

  test('a failed first read can be retried and a cancelled native save reports no success', async t => {
    let first = true;
    const { click, find, input } = await open(t, data => {
      data.api.state = async () => {
        if (!first) return data.sample;
        first = false;
        throw new Error('正在准备资料库，请重试');
      };
      data.api.exportResult = async () => null;
    });
    assert.match(find('.error').textContent, /请重试/);
    await click('[data-action="load"]');
    assert.equal(find('.error'), null);
    input('#query', '合同到期日');
    await click('#send');
    await click('[data-action="export"]');
    await click('[data-format="md"]');
    assert.equal(find('#toast').hidden, true);
  });

  test('pagination keeps selections across pages and search covers the entire library', async t => {
    const { click, find, document, calls, input } = await open(t, data => {
      loaded(data);
      const first = data.sample.files[0];
      data.sample.files = Array.from({ length: 305 }, (_, index) => ({
        ...first, id: 'record-' + index, name: '报告-' + index, relative: '资料/报告-' + index,
      }));
    });
    await click('nav [data-tab="files"]');
    assert.equal(document.querySelectorAll('#files .file-row').length, 100);
    await click('[data-file="record-0"]');
    await click('[data-action="next"]');
    assert.ok(find('[data-file="record-100"]'));
    input('#search', '报告-304');
    assert.ok(find('[data-file="record-304"]'));
    await click('#select-all');
    await click('[data-action="compare"]');
    assert.deepEqual([...calls.at(-1)[2]], ['record-0', 'record-304']);
  });

  test('a failed creation preserves the description for retry, then clears it after success', async t => {
    let first = true;
    const { click, input, find } = await open(t, data => {
      const create = data.api.create;
      data.api.create = async text => {
        if (!first) return create(text);
        first = false;
        throw new Error('创建失败');
      };
    });
    await click('#new-agent');
    input('#wish', '整理采购明细并找出重复的款项');
    await click('[data-action="submit"]');
    assert.match(find('.error').textContent, /创建失败/);
    await click('#new-agent');
    assert.equal(find('#wish').value, '整理采购明细并找出重复的款项');
    assert.equal(find('[data-action="submit"]').disabled, false);
    await click('[data-action="submit"]');
    assert.equal(find('#agent-name').textContent, '新助手');
    await click('#new-agent');
    assert.equal(find('#wish').value, '');
  });

  test('startup creation supports immediate cancellation and a clean state retry', async t => {
    let reject;
    const { click, callbacks, find, calls } = await open(t, data => {
      data.api.state = () => reject ? data.sample : new Promise((_, cancel) => { reject = cancel; });
    });
    callbacks.progress({ stage: '设计文件智能体', done: 0, total: 0, detail: '' });
    assert.equal(find('#cancel').hidden, false);
    await click('#cancel');
    assert.deepEqual(calls.at(-1), ['cancel']);
    reject(new Error('任务已取消，原件未改动'));
    await settle();
    assert.match(find('.error').textContent, /已取消/);
    assert.equal(find('.loading').hidden, true);
    await click('[data-action="load"]');
    assert.equal(find('#progress').hidden, true);
    assert.equal(find('#nav-count').textContent, '4');
  });

  test('host voice progress finishes on activation, cancellation or an error without losing a draft', async t => {
    const { click, callbacks, find, calls, input, sample, answer } = await open(t, loaded);
    const start = () => callbacks.progress({ stage: '语音任务', done: 0, total: 0, detail: '查询差旅报销' });
    const fail = detail => callbacks.progress({ stage: '', done: 0, total: 0, detail });
    input('#query', '尚未发送的草稿');
    start();
    assert.match(find('#detail').textContent, /差旅报销/);
    assert.equal(find('#send').disabled, true);
    callbacks.progress({ stage: '查找资料', done: 3, total: 7, detail: '明细表' });
    assert.equal(find('#meter').value, 3);
    await click('#cancel');
    assert.deepEqual(calls.at(-1), ['cancel']);
    fail('任务已取消，原件未改动');
    assert.equal(find('#progress').hidden, true);
    assert.equal(find('#query').value, '尚未发送的草稿');
    start();
    fail('无法找到资料');
    assert.match(find('.error').textContent, /无法找到资料/);
    assert.equal(find('#progress').hidden, true);
    start();
    callbacks.state({ ...sample, messages: [answer] });
    assert.equal(find('.error'), null);
    assert.equal(find('#progress').hidden, true);
    assert.match(find('.answer').textContent, /提高至 100/);
    assert.equal(find('#query').value, '尚未发送的草稿');
    assert.equal(calls.filter(([name]) => name === 'ask').length, 0);
  });

  test('ZIP bundle confirms the original copies and scope before exporting selected or all files', async t => {
    const { click, find, calls } = await open(t, loaded);
    await click('nav [data-tab="files"]');
    await click('[data-file="file-2"]');
    await click('nav [data-tab="analysis"]');
    await click('[data-action="bundle"]');
    assert.match(find('#dialog-body').textContent, /原件副本.*不会移动或修改原件/);
    assert.match(find('#dialog-body').textContent, /512 MiB.*脚本.*宏.*压缩包.*仅导出文本或清单/);
    assert.match(find('#dialog-body').textContent, /已选资料 · 1 份.*采购明细/);
    assert.equal(find('#include-originals').checked, false);
    await click('#dialog-actions [data-action="close"]');
    assert.deepEqual(calls, [['state']]);
    await click('[data-action="bundle"]');
    find('#include-originals').checked = true;
    await click('[data-action="submit"]');
    assert.equal(calls.at(-1)[0], 'exportBundle');
    assert.equal(calls.at(-1)[2], true);
    assert.deepEqual([...calls.at(-1)[1]], ['file-2']);
    assert.match(find('#toast').textContent, /整理包\.zip/);
    await click('#view-analysis [data-action="clear-selection"]');
    await click('[data-action="bundle"]');
    assert.match(find('#dialog-body').textContent, /全部资料 · 4 份/);
    assert.equal(find('#include-originals').checked, false);
    await click('[data-action="submit"]');
    assert.equal(calls.at(-1)[0], 'exportBundle');
    assert.equal(calls.at(-1)[2], false);
    assert.deepEqual([...calls.at(-1)[1]], []);
  });

  test('a cancelled native ZIP save reports no success, and a running bundle can be interrupted', async t => {
    let reject;
    let first = true;
    const { click, find, calls } = await open(t, data => {
      loaded(data);
      data.api.exportBundle = () => {
        if (!first) return new Promise((_, cancel) => { reject = cancel; });
        first = false;
        return null;
      };
    });
    await click('nav [data-tab="analysis"]');
    await click('[data-action="bundle"]');
    await click('[data-action="submit"]');
    assert.equal(find('#toast').hidden, true);
    await click('[data-action="bundle"]');
    await click('[data-action="submit"]');
    assert.equal(find('#progress').hidden, false);
    await click('#cancel');
    assert.deepEqual(calls.at(-1), ['cancel']);
    reject(new Error('任务已取消，原件未改动'));
    await settle();
    assert.equal(find('#progress').hidden, true);
    assert.doesNotMatch(find('#toast').textContent, /已保存/);
    assert.equal(find('#view-analysis').hidden, false);
  });

  test('refresh warns before it could discard previous answers, but a new library refresh is direct', async t => {
    const { click, input, find, calls } = await open(t, loaded);
    await click('nav [data-tab="files"]');
    await click('[data-action="refresh"]');
    assert.deepEqual(calls.at(-1), ['refresh', false]);
    await click('nav [data-tab="chat"]');
    input('#query', '旧版报销时间');
    await click('#send');
    await click('#import-open');
    assert.match(find('#dialog-body').textContent, /重新导入.*清空.*历史回答/);
    await click('#modal [data-action="close"]');
    await click('nav [data-tab="files"]');
    await click('[data-action="refresh"]');
    assert.match(find('#dialog-body').textContent, /资料发生变化.*历史回答会被清空/);
    await click('#dialog-actions [data-action="close"]');
    assert.equal(calls.at(-1)[0], 'ask');
    await click('[data-action="refresh"]');
    await click('[data-action="submit"]');
    assert.deepEqual(calls.at(-1), ['refresh', false]);
    assert.equal(find('.answer'), null);
  });

  test('denied clipboard access selects the original answer, including unmodified diff markers', async t => {
    const { click, find, window, api } = await open(t, loaded);
    window.navigator.clipboard.writeText = async () => { throw new Error('Denied'); };
    await click('nav [data-tab="files"]');
    await click('[data-file="file-0"]');
    await click('[data-file="file-1"]');
    await click('[data-action="compare"]');
    const prior = find('.diff');
    await click('nav [data-tab="analysis"]');
    await click('#recent .result-link');
    assert.equal(find('.diff'), prior);
    await click('[data-action="copy"]');
    const field = find('#dialog-body textarea');
    assert.equal(field.value, (await api.analyze('compare')).text);
    assert.equal(field.readOnly, true);
    assert.equal(field.selectionStart, 0);
    assert.equal(field.selectionEnd, field.value.length);
  });

  test('suggested tasks stay available after answering and cannot silently replace a pending draft', async t => {
    const { click, find, calls, input } = await open(t, loaded);
    assert.equal(find('#prompts').hidden, true);
    input('#query', '餐补标准');
    await click('#send');
    assert.equal(find('#prompts').hidden, false);
    await click('#prompts');
    await click('#dialog-body .suggestion');
    assert.equal(find('#modal').open, false);
    assert.equal(find('#query').value, '总结这批资料的重点');
    assert.equal(find('#prompts').hidden, true);
    assert.equal(calls.filter(([name]) => name === 'ask').length, 1);
    input('#query', '');
    assert.equal(find('#prompts').hidden, false);
  });

  test('a long catalog pages the display and copying includes every row', async t => {
    const records = Array.from({ length: 215 }, (_, i) => '文档-' + i + '\t文本\t123 B\t2026-12-29');
    const text = ['文件\t类型\t大小\t修改时间', ...records].join('\n');
    const { click, find, document, clipboard } = await open(t, data => {
      loaded(data);
      data.sample.messages = [{ ...data.answer, text, mode: '资料清单' }];
    });
    assert.equal(document.querySelectorAll('.catalog td').length, 400);
    assert.match(find('.catalog-pages').textContent, /1–100 \/ 215/);
    assert.equal(find('.catalog-pages button:first-of-type').disabled, true);
    await click('.catalog-pages button:last-of-type');
    assert.equal(find('.catalog td').textContent, '文档-100');
    await click('.catalog-pages button:last-of-type');
    assert.equal(find('.catalog-pages button:last-of-type').disabled, true);
    assert.equal(document.querySelectorAll('.catalog td').length, 60);
    assert.match(find('.catalog').textContent, /文档-214/);
    await click('.catalog-pages button:first-of-type');
    assert.equal(find('.catalog td').textContent, '文档-100');
    await click('[data-action="copy"]');
    assert.deepEqual(clipboard, [text]);
  });

  test('known ZIP limits are explained before opening a native save dialog', async t => {
    const { click, find, calls } = await open(t, data => {
      loaded(data);
      const mib = 1024 * 1024;
      data.sample.files = Array.from({ length: 10 }, (_, index) => ({
        ...data.sample.files[0], id: String(index), name: '文件' + index, size: (index ? 64 : 65) * mib,
      }));
    });
    await click('nav [data-tab="analysis"]');
    await click('[data-action="bundle"]');
    assert.match(find('.warning-text').textContent, /文件0.*64 MiB/);
    await click('[data-action="submit"]');
    assert.equal(find('#view-files').hidden, false);
    await click('#select-all');
    await click('[data-file="0"]');
    await click('nav [data-tab="analysis"]');
    await click('[data-action="bundle"]');
    assert.match(find('.warning-text').textContent, /576 MiB.*512 MiB/);
    assert.deepEqual(calls, [['state']]);
  });
}
