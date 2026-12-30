const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

function setup() {
    const events = () => ({handlers: {}, addEventListener(name, fn) { this.handlers[name] = fn; }});
    const buttons = ['income', 'spending'].map(metric => ({...events(), dataset: {detailUrl: metric}, focus() {}}));
    const panel = {...events(), open: false, show() {this.open = true;}, close() {this.open = false;}, contains() {return false;}};
    const content = {};
    const close = events();
    const document = {...events(), getElementById(id) {
        return {'annual-detail-panel': panel, 'annual-detail-content': content, 'annual-detail-close': close}[id];
    }, querySelectorAll() {return buttons;}};
    const requests = [];
    const timers = new Map();
    let timerId = 0;
    vm.runInNewContext(fs.readFileSync('app/static/js/annual-report.js', 'utf8'), {
        document, AbortController,
        setTimeout(fn) {timers.set(++timerId, fn); return timerId;},
        clearTimeout(id) {timers.delete(id);},
        fetch(url, options) {return new Promise(resolve => requests.push({url, options, resolve}));},
    });
    return {buttons, panel, content, close, document, requests, timers};
}

const flush = () => new Promise(resolve => setImmediate(resolve));

test('UI-45: hover and focus no longer open the panel; click opens it immediately', () => {
    const state = setup();
    assert.equal(state.buttons[0].handlers.mouseenter, undefined);
    assert.equal(state.buttons[0].handlers.focus, undefined);
    assert.equal(state.requests.length, 0);
    state.buttons[0].handlers.click();
    assert.equal(state.requests[0].url, 'income');
    assert.equal(state.panel.open, true);
});

test('switching totals aborts stale requests and preserves the newest response', async () => {
    const state = setup();
    state.buttons[0].handlers.click();
    state.buttons[1].handlers.click();
    assert.equal(state.requests[0].options.signal.aborted, true);
    state.requests[1].resolve({ok: true, text: async () => 'spending details'});
    await flush();
    state.requests[0].resolve({ok: true, text: async () => 'stale income details'});
    await flush();
    assert.equal(state.content.innerHTML, 'spending details');
});

test('Escape closes the panel and cancels loading', () => {
    const state = setup();
    state.buttons[0].handlers.click();
    state.document.handlers.keydown({key: 'Escape'});
    assert.equal(state.panel.open, false);
    assert.equal(state.requests[0].options.signal.aborted, true);
});

test('failed loads can be retried', async () => {
    const state = setup();
    state.buttons[0].handlers.click();
    assert.equal(state.requests.length, 1);
    state.requests[0].resolve({ok: false});
    await flush();
    assert.match(state.content.textContent, /Unable to load/);
    state.buttons[0].handlers.click();
    assert.equal(state.requests.length, 2);
});
