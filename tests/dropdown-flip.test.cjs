// ROADMAP UI-26: a row menu opens toward the free space inside the scroll box.
const test = require('node:test');
const assert = require('node:assert/strict');
const {chooseUp} = require('../app/static/js/dropdown-flip.js');

const box = {top: 0, bottom: 400};

test('opens downward when the menu fits below', () => {
    assert.equal(chooseUp({top: 40, bottom: 60}, box, 150), false);
});

test('opens upward near the bottom of the box', () => {
    assert.equal(chooseUp({top: 330, bottom: 350}, box, 150), true);
});

test('stays downward when neither side fits but below is roomier', () => {
    assert.equal(chooseUp({top: 100, bottom: 120}, {top: 0, bottom: 250}, 200), false);
});
