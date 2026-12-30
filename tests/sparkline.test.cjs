// ROADMAP UI-20: the liabilities sparkline was green when debt grew.
const test = require('node:test');
const assert = require('node:assert/strict');
const {parseValues, sparklineColor, sparklinePoints, renderSparkline, GOOD, BAD} = require('../app/static/js/sparkline.js');

test('rising is good and falling is bad by default', () => {
    assert.equal(sparklineColor([1, 2, 3]), GOOD);
    assert.equal(sparklineColor([3, 2, 1]), BAD);
});

test('inverted series (liabilities) are good when they fall', () => {
    assert.equal(sparklineColor([1000, 1200], true), BAD);
    assert.equal(sparklineColor([1200, 1000], true), GOOD);
});

test('a flat line is good either way', () => {
    assert.equal(sparklineColor([5, 9, 5]), GOOD);
    assert.equal(sparklineColor([5, 1, 5], true), GOOD);
});

test('only the first and last values decide the colour', () => {
    assert.equal(sparklineColor([10, 50, 11], true), BAD);
});

test('values are parsed defensively', () => {
    assert.deepEqual(parseValues('[1, 2.5, null, "x", 3]'), [1, 2.5, 3]);
    assert.deepEqual(parseValues('not json'), []);
    assert.deepEqual(parseValues('{"a": 1}'), []);
    assert.deepEqual(parseValues(undefined), []);
});

test('points span the box and a flat series does not divide by zero', () => {
    assert.equal(sparklinePoints([0, 10], 96, 28), '0.0,28.0 96.0,0.0');
    assert.equal(sparklinePoints([4, 4, 4], 96, 28), '0.0,28.0 48.0,28.0 96.0,28.0');
});

function fakeSvg(values, invert) {
    const attrs = {};
    return {
        dataset: {values: JSON.stringify(values), ...(invert ? {invert: 'true'} : {})},
        innerHTML: 'old',
        setAttribute(name, value) { attrs[name] = value; },
        attrs,
    };
}

test('render draws the inverted colour from data-invert', () => {
    const svg = fakeSvg([100, 150], true);
    renderSparkline(svg);
    assert.match(svg.innerHTML, new RegExp(`stroke="${BAD}"`));
    assert.equal(svg.attrs.viewBox, '0 0 96 28');
    const plain = fakeSvg([100, 150], false);
    renderSparkline(plain);
    assert.match(plain.innerHTML, new RegExp(`stroke="${GOOD}"`));
});

test('render clears the svg with fewer than two values', () => {
    const svg = fakeSvg([1]);
    renderSparkline(svg);
    assert.equal(svg.innerHTML, '');
});
