const test = require('node:test');
const assert = require('node:assert/strict');
const C = require('../app/static/js/brand-colors.js');

test('fill turns a hex colour into an rgba with the given alpha', () => {
    assert.equal(C.fill('#5b8fd6', 0.15), 'rgba(91, 143, 214, 0.15)');
    assert.equal(C.fill('#000000', 1), 'rgba(0, 0, 0, 1)');
});

test('the series colours are distinct hex colours and start with the brand blue and amber', () => {
    assert.equal(new Set(C.series).size, C.series.length);
    C.series.forEach(c => assert.match(c, /^#[0-9a-f]{6}$/));
    assert.deepEqual(C.series.slice(0, 2), [C.primary, C.accent]);
});

test('the generic series leaves out income green and debt red', () => {
    assert.ok(!C.series.includes(C.good) && !C.series.includes(C.bad));
});

test('the palette cannot be changed by a page script', () => {
    assert.throws(() => { 'use strict'; C.primary = '#000000'; });
    assert.throws(() => { 'use strict'; C.series.push('#000000'); });
});
