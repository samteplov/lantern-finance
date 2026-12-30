const test = require('node:test');
const assert = require('node:assert/strict');
const {layout, render} = require('../app/static/js/cash-flow-sankey.js');

const data = {
    total_income: '5000',
    nodes: [
        {id: 'income:pay', label: 'Paycheck', color: '#0a0', column: 0, amount: '4500'},
        {id: 'income:int', label: 'Interest', color: '#0a0', column: 0, amount: '500'},
        {id: 'income', label: 'Income', color: '#0f0', column: 1, amount: '5000'},
        {id: 'spending', label: 'Spending', color: '#f00', column: 2, amount: '3000'},
        {id: 'surplus', label: 'Surplus', color: '#0ff', column: 2, amount: '2000'},
        {id: 'category:r', label: 'Rent', color: '#f0f', column: 3, amount: '2000'},
        {id: 'category:g', label: 'Groceries', color: '#ff0', column: 3, amount: '1000'},
    ],
    links: [
        {source: 'income:pay', target: 'income', amount: '4500'},
        {source: 'income:int', target: 'income', amount: '500'},
        {source: 'income', target: 'spending', amount: '3000'},
        {source: 'income', target: 'surplus', amount: '2000'},
        {source: 'spending', target: 'category:r', amount: '2000'},
        {source: 'spending', target: 'category:g', amount: '1000'},
    ],
};

const close = (a, b) => assert.ok(Math.abs(a - b) < 1e-6, `${a} != ${b}`);

test('nodes stay inside the canvas, one x per column, heights proportional', () => {
    const graph = layout(data, {width: 800, height: 400, marginLeft: 100, marginRight: 100});
    assert.equal(graph.columnCount, 4);
    const xs = new Set(graph.nodes.map(n => `${n.column}:${n.x0}`));
    assert.equal(xs.size, 4);
    for (const node of graph.nodes) {
        assert.ok(node.y0 >= -1e-6 && node.y1 <= 400 + 1e-6, `${node.id} out of bounds`);
        assert.ok(node.x0 >= 100 && node.x1 <= 700);
        close(node.y1 - node.y0, node.value * graph.scale);
    }
    const byId = Object.fromEntries(graph.nodes.map(n => [n.id, n]));
    // Same amount, same height, even in different columns.
    close(byId.surplus.y1 - byId.surplus.y0, byId['category:r'].y1 - byId['category:r'].y0);
});

test('link bands fill each node exactly on both sides', () => {
    const graph = layout(data, {width: 800, height: 400});
    for (const node of graph.nodes) {
        const out = node.sourceLinks.reduce((s, l) => s + l.width, 0);
        const incoming = node.targetLinks.reduce((s, l) => s + l.value * graph.scale, 0);
        if (node.sourceLinks.length) close(out, node.y1 - node.y0);
        if (node.targetLinks.length) close(incoming, node.y1 - node.y0);
        // Bands are stacked top-to-bottom in the order of the nodes they connect to.
        const ys = node.sourceLinks.map(l => l.y0);
        assert.deepEqual(ys, [...ys].sort((a, b) => a - b));
    }
});

test('unknown or non-positive links are ignored; empty data is safe', () => {
    const graph = layout({
        nodes: data.nodes.slice(0, 3),
        links: [
            {source: 'income:pay', target: 'income', amount: '10'},
            {source: 'missing', target: 'income', amount: '5'},
            {source: 'income:int', target: 'income', amount: '-3'},
        ],
    });
    assert.equal(graph.links.length, 1);
    const empty = layout({nodes: [], links: []});
    assert.equal(empty.nodes.length, 0);
    assert.equal(empty.scale, 0);
});

function fakeDocument() {
    const make = tag => ({
        tag, attrs: {}, children: [], textContent: '', listeners: {},
        setAttribute(k, v) { this.attrs[k] = String(v); },
        appendChild(child) { this.children.push(child); return child; },
        addEventListener(name, fn) { this.listeners[name] = fn; },
    });
    return {createElementNS: (ns, tag) => make(tag)};
}

// Deterministic stand-in for canvas text measurement: 7px per char at 12px.
const measure = (text, size) => text.length * size * 0.58;

function renderWith(input, clientWidth = 900) {
    const doc = fakeDocument();
    let rendered;
    const container = {ownerDocument: doc, clientWidth, replaceChildren(svg) { rendered = svg; }};
    const graph = render(container, input, {measure});
    const plot = rendered.children[0];
    return {graph, svg: rendered, plot, items: tag => plot.children.filter(c => c.tag === tag)};
}

function labelBox(text) {
    const [name, amount] = text.children;
    const width = Math.max(measure(name.textContent, 12), measure(amount.textContent, 11));
    const x = Number(name.attrs.x);
    const anchor = text.attrs['text-anchor'];
    return {left: anchor === 'end' ? x - width : x, right: anchor === 'end' ? x : x + width,
            top: Number(name.attrs.y) - 12, bottom: Number(amount.attrs.y) + 3};
}

test('render builds bands, nodes and two-line labels from textContent (no HTML injection)', () => {
    const hostile = structuredClone(data);
    hostile.nodes[5].label = '<img src=x onerror=alert(1)>';
    const {svg, items} = renderWith(hostile);

    assert.equal(items('path').length, 6);
    assert.equal(items('rect').length, 7);
    const texts = items('text');
    assert.equal(texts.length, 7);
    const income = texts.find(t => t.children[0].textContent === 'Income');
    assert.equal(income.children[0].tag, 'tspan');
    assert.equal(income.children[1].textContent, '$5,000.00');
    assert.ok(texts.some(t => t.children[0].textContent === '<img src=x onerror=alert(1)>'), 'label kept as plain text');

    const band = items('path')[0];
    assert.match(band.children[0].textContent, /% of income\)$/);
    band.listeners.mouseenter();
    assert.equal(band.attrs['fill-opacity'], '0.6');
    assert.equal(svg.attrs.width, '900');
});

test('no label extends past the left, right, top or bottom edge', () => {
    const wide = structuredClone(data);
    wide.nodes[0].label = 'Very Long Employer Name Paycheck Deposit'; // truncated to 32 chars
    wide.nodes[6].label = 'Groceries & Household Supplies';
    for (const clientWidth of [0, 320, 900, 1600]) {
        const {svg, items} = renderWith(wide, clientWidth);
        const width = Number(svg.attrs.width);
        const height = Number(svg.attrs.height);
        const pad = 14; // plot is translated down by VERTICAL_PAD
        for (const text of items('text')) {
            const box = labelBox(text);
            assert.ok(box.left >= 0, `${text.children[0].textContent} clipped left at ${clientWidth}px`);
            assert.ok(box.right <= width, `${text.children[0].textContent} clipped right at ${clientWidth}px`);
            assert.ok(box.top + pad >= 0 && box.bottom + pad <= height, 'clipped vertically');
        }
    }
});

test('margins grow to the longest outer label and the chart fills a wide container', () => {
    const short = renderWith(data, 1600).graph.margins;
    const longer = structuredClone(data);
    longer.nodes[6].label = 'Groceries & Household Supplies';
    const long = renderWith(longer, 1600);
    assert.ok(long.graph.margins.right > short.right);
    assert.equal(long.graph.margins.left, short.left);
    assert.equal(Number(long.svg.attrs.width), 1600);
    // Narrow screens scroll sideways rather than squeezing labels.
    assert.ok(Number(renderWith(longer, 320).svg.attrs.width) > 320);
});

test('adjacent nodes are spaced far enough apart for two-line labels', () => {
    const many = structuredClone(data);
    for (let i = 0; i < 12; i++) {
        many.nodes.push({id: `category:t${i}`, label: `Tiny ${i}`, color: '#999', column: 3, amount: '1'});
        many.links.push({source: 'spending', target: `category:t${i}`, amount: '1'});
    }
    const {items} = renderWith(many);
    const boxes = items('text').map(labelBox)
        .filter((box, i) => items('text')[i].children[0].textContent.startsWith('Tiny'))
        .sort((a, b) => a.top - b.top);
    for (let i = 1; i < boxes.length; i++) {
        assert.ok(boxes[i].top >= boxes[i - 1].bottom, 'labels overlap');
    }
});

test('links may skip a column (payroll-funded savings bypass Income)', () => {
    const graph = layout({
        nodes: [
            {id: 'income:pay', label: 'Paycheck', color: '#0a0', column: 0, amount: '1000'},
            {id: 'payroll', label: 'Payroll deductions', color: '#00f', column: 0, amount: '400'},
            {id: 'income', label: 'Income', color: '#0f0', column: 1, amount: '1000'},
            {id: 'saved', label: 'Saved & invested', color: '#66f', column: 2, amount: '600'},
            {id: 'surplus', label: 'Surplus', color: '#0ff', column: 2, amount: '800'},
        ],
        links: [
            {source: 'income:pay', target: 'income', amount: '1000'},
            {source: 'payroll', target: 'saved', amount: '400'},
            {source: 'income', target: 'saved', amount: '200'},
            {source: 'income', target: 'surplus', amount: '800'},
        ],
    }, {width: 600, height: 300});
    const saved = graph.nodes.find(n => n.id === 'saved');
    const incoming = saved.targetLinks.reduce((s, l) => s + l.value * graph.scale, 0);
    close(incoming, saved.y1 - saved.y0);
    const skip = graph.links.find(l => l.source.id === 'payroll');
    assert.ok(skip.target.x0 > graph.nodes.find(n => n.id === 'income').x1, 'band spans past the Income column');
});
