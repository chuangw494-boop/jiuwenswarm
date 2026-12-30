// Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

// This fixture is private to test_jiuwendive_widgets.py. No model or user files are loaded.
const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const { createRequire } = require('node:module');
const path = require('node:path');
const { JSDOM } = createRequire(path.join(process.cwd(), 'package.json'))('jsdom');
const pages = JSON.parse(readFileSync(0, 'utf8'));

function run(index, exercise) {
  let now = 10_000;
  const dom = new JSDOM(pages[index], {
    url: 'https://local.invalid/',
    runScripts: 'outside-only',
  });
  const { window } = dom;
  const { document } = window;
  const first = selector => document.querySelector(selector);
  const all = selector => Array.from(document.querySelectorAll(selector));
  const timers = new Set();
  window.Date.now = () => now;
  window.setInterval = callback => {
    timers.add(callback);
    return callback;
  };
  window.clearInterval = callback => timers.delete(callback);
  const advance = millis => {
    now += millis;
    for (const callback of timers) callback();
  };
  try {
    assert.equal(document.scripts.length, 1);
    const { Script } = require('node:vm');
    new Script(document.scripts[0].textContent).runInContext(dom.getInternalVMContext(), { timeout: 2000 });
    exercise(first, all, advance, window);
  } finally {
    window.close();
  }
}

run(0, ($, $$) => {
  const [a, b] = $$('input');
  const result = () => $('output').textContent;
  a.value = '5.1';
  $('button').click();
  assert.match(result(), /every field/);
  b.value = '0';
  $('button').click();
  assert.match(result(), /divisor/);
  b.value = '-3';
  $('button').click();
  assert.equal(result(), '-1.7');
});

run(1, ($, $$, advance, win) => {
  const add = title => {
    $('[data-field]').value = title;
    $('#add').click();
  };
  add('   ');
  assert.equal($$('li').length, 0);
  add('<b>plain text</b>');
  add('Other');
  assert.equal($$('b').length, 0);
  assert.equal($$('li').length, 2);
  $('#filter').value = 'PLAIN';
  $('#filter').dispatchEvent(new win.Event('input'));
  assert.equal($$('li').length, 1);
  $('li input').click();
  assert.match($('output').textContent, /Completed 1/);
  $('li button').click();
  add('Updated text');
  assert.equal($$('li').length, 2);
  const data = () => JSON.parse(win.localStorage.getItem(win.localStorage.key(0)));
  assert.deepEqual(data()[0], { values: ['Updated text'], done: true });
  $$('li button')[1].click();
  assert.deepEqual(data(), [{ values: ['Other'], done: false }]);
});

run(2, ($, $$) => {
  const [minus, plus, , second] = $$('button');
  const totals = () => $$('output').map(output => output.textContent);
  minus.click();
  plus.click();
  second.click();
  second.click();
  assert.deepEqual(totals(), ['1', '2']);
  $('#reset').click();
  assert.deepEqual(totals(), ['0', '0']);
});

run(3, ($, $$, advance) => {
  const value = () => $('output').textContent;
  assert.equal(value(), '00:00:02');
  $('#start').click();
  advance(1425);
  $('#pause').click();
  advance(5000);
  assert.equal(value(), '00:00:01');
  $('#start').click();
  advance(574);
  assert.equal(value(), '00:00:01');
  advance(1);
  assert.equal(value(), '00:00:00');
  assert.equal($('#status').textContent, 'Time is up');
  $('#reset').click();
  assert.equal(value(), '00:00:02');
  $$('input').at(-1).value = '60';
  $('#start').click();
  assert.match($('#status').textContent, /duration/);
  assert.equal($('#pause').disabled, true);
});
