// The navbar's icon-only theme button kept growing a "☾ Dark mode" label (theme.js
// set every toggle's text); data-theme-toggle="icon" keeps it an icon.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

function button(kind) {
    return {dataset: {themeToggle: kind}, textContent: '', attrs: {},
        setAttribute(n, v) { this.attrs[n] = v; }, addEventListener() {}};
}

function load(stored) {
    const buttons = [button('icon'), button('')];
    const document = {documentElement: {dataset: {}}, querySelectorAll: () => buttons, addEventListener() {}};
    const window = {localStorage: {getItem: () => stored, setItem() {}}, dispatchEvent() {}};
    vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../app/static/js/theme.js'), 'utf8'),
        {window, document, CustomEvent: class { constructor(t, o) { this.type = t; this.detail = o && o.detail; } }});
    return {window, buttons, document};
}

test('icon-only toggles show only the icon; the sidebar toggle keeps its label', () => {
    const {window, buttons} = load('light');
    assert.equal(buttons[0].textContent, '☾');
    assert.equal(buttons[1].textContent, '☾ Dark mode');
    window.financeSetTheme('dark', false);
    assert.equal(buttons[0].textContent, '☀');
    assert.equal(buttons[1].textContent, '☀ Light mode');
    assert.equal(buttons[0].attrs['aria-label'], 'Switch to light mode');
});

test('with no saved choice the page opens dark, whatever the device prefers', () => {
    const buttons = [button('icon')];
    const document = {documentElement: {dataset: {}}, querySelectorAll: () => buttons, addEventListener() {}};
    const window = {localStorage: {getItem: () => null, setItem() {}}, dispatchEvent() {},
        matchMedia: () => ({matches: false})};
    vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../app/static/js/theme.js'), 'utf8'),
        {window, document, CustomEvent: class { constructor(t, o) { this.type = t; this.detail = o && o.detail; } }});
    assert.equal(document.documentElement.dataset.theme, 'dark');
});

test('a saved light choice is kept', () => {
    assert.equal(load('light').document.documentElement.dataset.theme, 'light');
    assert.equal(load('dark').document.documentElement.dataset.theme, 'dark');
});
