// ROADMAP UI-43: forecast chart layers.
const test = require('node:test');
const assert = require('node:assert/strict');
const {buildDatasets, tooltipLabel} = require('../app/static/js/forecast-chart.js');

const points = [{x: '2026-12-01', y: 100}, {x: '2026-12-02', y: -20}, {x: '2026-12-03', y: 50}];

test('a $0 line spans the range; event and lowest markers are added', () => {
    const events = [{x: '2026-12-02', y: -20, labels: ['Rent: -$120.00']}];
    const sets = buildDatasets(points, events, {x: '2026-12-02', y: -20});
    assert.deepEqual(sets.map(s => s.kind || 'line'), ['line', 'zero', 'events', 'lowest']);
    assert.deepEqual(sets[1].data.map(p => p.y), [0, 0]);
    assert.equal(sets[1].data[1].x, '2026-12-03');
    assert.equal(sets[3].backgroundColor, require('../app/static/js/brand-colors.js').bad); // below zero
});

test('no events or points: just the line', () => {
    assert.equal(buildDatasets([], [], null).length, 1);
});

test('event tooltips list the events and the balance after', () => {
    const fmt = v => '$' + v;
    const ctx = {dataset: {kind: 'events'}, parsed: {y: -20}, raw: {labels: ['Rent: -$120.00']}};
    assert.deepEqual(tooltipLabel(ctx, fmt), ['Rent: -$120.00', 'Balance after: $-20']);
    assert.equal(tooltipLabel({dataset: {kind: 'lowest'}, parsed: {y: 5}}, fmt), 'Lowest: $5');
    assert.equal(tooltipLabel({dataset: {}, parsed: {y: 5}}, fmt), '$5');
});
