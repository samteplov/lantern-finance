// ROADMAP UI-2: bulk select broke after any inline row action, because the
// checkboxes were captured once and a swapped-in row's box was a new element.
const test = require('node:test');
const assert = require('node:assert/strict');
const {refresh, handleChange, handleSubmit} = require('../app/static/js/bulk-select.js');

function classList() {
    const set = new Set(['hidden']);
    return {toggle: (c, on) => (on ? set.add(c) : set.delete(c)), contains: c => set.has(c)};
}

function page(n) {
    const container = {};
    const box = () => ({checked: false, matches: s => s === '.txn-select', closest: () => container});
    const boxes = Array.from({length: n}, box);
    const all = {checked: false, matches: s => s === '#select-all-transactions', closest: () => container};
    const count = {textContent: ''};
    const toolbar = {classList: classList()};
    Object.assign(container, {
        boxes, all, count, toolbar, box,
        querySelectorAll: s => (s === '.txn-select' ? container.boxes : []),
        querySelector: s => ({'#selected-count': count, '#bulk-toolbar': toolbar, '#select-all-transactions': all}[s]),
    });
    return container;
}

test('a row swapped in after an inline action is counted', () => {
    const c = page(3);
    c.boxes[0].checked = true;
    handleChange({target: c.boxes[0]});
    assert.equal(c.count.textContent, '1');
    // Hide/Edit replaces row 2's markup: a new checkbox element.
    c.boxes[1] = c.box();
    c.boxes[1].checked = true;
    handleChange({target: c.boxes[1]});
    assert.equal(c.count.textContent, '2');
    assert.equal(c.toolbar.classList.contains('hidden'), false);
});

test('select all reaches swapped-in rows too', () => {
    const c = page(2);
    c.boxes[1] = c.box();
    c.all.checked = true;
    handleChange({target: c.all});
    assert.deepEqual(c.boxes.map(b => b.checked), [true, true]);
    assert.equal(c.count.textContent, '2');
    c.boxes[0].checked = false;
    handleChange({target: c.boxes[0]});
    assert.equal(c.all.checked, false);
});

test('submitting with nothing selected is stopped before htmx sees it', () => {
    const c = page(2);
    let prevented = false, stopped = false;
    handleSubmit({
        target: {id: 'bulk-update-form', closest: () => c},
        preventDefault: () => { prevented = true; },
        stopPropagation: () => { stopped = true; },
    });
    assert.ok(prevented && stopped);
    assert.equal(refresh(c), 0);
});
