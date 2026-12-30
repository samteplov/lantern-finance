// Cash-flow Sankey for the Reports page. Dependency-free SVG renderer.
// `layout` is pure (no DOM) so it can be unit tested in Node.
(function (root) {
    const SVG_NS = 'http://www.w3.org/2000/svg';
    const LABEL_MAX = 32;

    function layout(data, options) {
        const opts = Object.assign({
            width: 800,
            height: 400,
            nodeWidth: 14,
            nodePadding: 14,
            marginLeft: 0,
            marginRight: 0,
        }, options || {});

        const byId = new Map();
        const nodes = (data.nodes || []).map(node => {
            const copy = Object.assign({}, node, {
                value: Number(node.amount) || 0,
                inValue: 0,
                outValue: 0,
                sourceLinks: [],
                targetLinks: [],
            });
            byId.set(copy.id, copy);
            return copy;
        });

        const links = [];
        (data.links || []).forEach(link => {
            const source = byId.get(link.source);
            const target = byId.get(link.target);
            const value = Number(link.amount) || 0;
            if (!source || !target || value <= 0) return;
            const copy = {source, target, value};
            source.sourceLinks.push(copy);
            target.targetLinks.push(copy);
            source.outValue += value;
            target.inValue += value;
            links.push(copy);
        });

        // A node is as tall as the larger of what flows in or out of it.
        nodes.forEach(node => {
            node.value = Math.max(node.value, node.inValue, node.outValue);
        });

        const columnCount = nodes.reduce((max, node) => Math.max(max, node.column + 1), 0);
        const columns = Array.from({length: columnCount}, () => []);
        nodes.forEach(node => columns[node.column].push(node));

        // One scale for every column, so equal amounts are equal heights.
        let scale = Infinity;
        columns.forEach(column => {
            if (!column.length) return;
            const total = column.reduce((sum, node) => sum + node.value, 0);
            const usable = opts.height - opts.nodePadding * (column.length - 1);
            if (total > 0) scale = Math.min(scale, usable / total);
        });
        if (!Number.isFinite(scale) || scale < 0) scale = 0;

        const innerWidth = opts.width - opts.marginLeft - opts.marginRight - opts.nodeWidth;
        columns.forEach((column, index) => {
            const x = opts.marginLeft + (columnCount > 1 ? (index * innerWidth) / (columnCount - 1) : 0);
            const stackHeight = column.reduce((sum, node) => sum + node.value * scale, 0)
                + opts.nodePadding * Math.max(column.length - 1, 0);
            let y = (opts.height - stackHeight) / 2;
            column.forEach(node => {
                node.x0 = x;
                node.x1 = x + opts.nodeWidth;
                node.y0 = y;
                node.y1 = y + node.value * scale;
                y = node.y1 + opts.nodePadding;
            });
        });

        // Stack link bands on each node, ordered by the vertical position of
        // the node at the other end so bands don't cross needlessly.
        nodes.forEach(node => {
            let offset = node.y0;
            node.sourceLinks
                .sort((a, b) => a.target.y0 - b.target.y0)
                .forEach(link => {
                    link.width = link.value * scale;
                    link.y0 = offset + link.width / 2;
                    offset += link.width;
                });
            offset = node.y0;
            node.targetLinks
                .sort((a, b) => a.source.y0 - b.source.y0)
                .forEach(link => {
                    link.y1 = offset + link.value * scale / 2;
                    offset += link.value * scale;
                });
        });

        return {nodes, links, scale, columnCount, width: opts.width, height: opts.height};
    }

    function linkPath(link) {
        const x0 = link.source.x1;
        const x1 = link.target.x0;
        const mid = (x0 + x1) / 2;
        const half = link.width / 2;
        return [
            `M${x0},${link.y0 - half}`,
            `C${mid},${link.y0 - half} ${mid},${link.y1 - half} ${x1},${link.y1 - half}`,
            `L${x1},${link.y1 + half}`,
            `C${mid},${link.y1 + half} ${mid},${link.y0 + half} ${x0},${link.y0 + half}`,
            'Z',
        ].join(' ');
    }

    function truncate(text) {
        return text.length > LABEL_MAX ? text.slice(0, LABEL_MAX - 1) + '…' : text;
    }

    // Label typography. Name on the first line, amount on the second.
    const NAME_SIZE = 12;
    const AMOUNT_SIZE = 11;
    const LABEL_GAP = 6;      // between a node and its label
    const EDGE_PAD = 4;       // between a label and the edge of the drawing
    const ROW_SPACING = 30;   // minimum vertical gap between nodes: fits two label lines
    const MIN_FLOW_WIDTH = 360;
    const VERTICAL_PAD = 14;  // room above/below for labels on thin edge nodes

    // Measure text with the page's real font via canvas. Falls back to an
    // estimate where canvas isn't available (tests, very old browsers).
    function textMeasurer(doc, container) {
        let ctx = null;
        try {
            const canvas = doc.createElement && doc.createElement('canvas');
            ctx = canvas && canvas.getContext ? canvas.getContext('2d') : null;
        } catch (_) {
            ctx = null;
        }
        const view = doc.defaultView;
        const family = (view && view.getComputedStyle && view.getComputedStyle(container).fontFamily) || 'sans-serif';
        return (text, size, weight) => {
            if (!ctx) return text.length * size * 0.62;
            ctx.font = `${weight} ${size}px ${family}`;
            return ctx.measureText(text).width;
        };
    }

    // How much room each outer label column needs so nothing is clipped.
    function labelMargins(nodes, columnCount, measure, format) {
        let left = 0;
        let right = 0;
        const lastColumn = columnCount - 1;
        nodes.forEach(node => {
            const value = Math.max(Number(node.amount) || 0, node.flowValue || 0);
            const width = Math.max(
                measure(truncate(node.label), NAME_SIZE, 600),
                measure(format(value), AMOUNT_SIZE, 400),
            );
            if (node.column === 0) left = Math.max(left, width);
            // Middle columns label to the right too, but over the bands; only
            // the last column's labels can run off the right edge.
            if (node.column === lastColumn && lastColumn > 0) right = Math.max(right, width);
        });
        return {
            left: left ? Math.ceil(left) + LABEL_GAP + EDGE_PAD : 0,
            right: right ? Math.ceil(right) + LABEL_GAP + EDGE_PAD : 0,
        };
    }

    function render(container, data, options) {
        const doc = container.ownerDocument;
        const money = new Intl.NumberFormat('en-US', {style: 'currency', currency: 'USD'});
        const measure = (options && options.measure) || textMeasurer(doc, container);
        const income = Number(data.total_income) || 0;
        const share = value => (income > 0 ? ` (${(value / income * 100).toFixed(1)}% of income)` : '');

        const columnCounts = [];
        (data.nodes || []).forEach(node => {
            columnCounts[node.column] = (columnCounts[node.column] || 0) + 1;
        });
        const columnCount = columnCounts.length;
        const tallest = columnCounts.reduce((max, count) => Math.max(max, count || 0), 0);

        // Node values can exceed their stored amount when flows in/out are larger;
        // measure what will actually be printed.
        const flowTotals = {};
        (data.links || []).forEach(link => {
            const value = Number(link.amount) || 0;
            flowTotals[link.source] = (flowTotals[link.source] || 0) + value;
            flowTotals[`in:${link.target}`] = (flowTotals[`in:${link.target}`] || 0) + value;
        });
        const measured = (data.nodes || []).map(node => Object.assign({}, node, {
            flowValue: Math.max(flowTotals[node.id] || 0, flowTotals[`in:${node.id}`] || 0),
        }));
        const margins = labelMargins(measured, columnCount, measure, v => money.format(v));

        // Leave room for every node's two-line label plus space for the bars themselves.
        const height = Math.max(320, tallest * ROW_SPACING + 220);
        const width = Math.max(container.clientWidth || 0, margins.left + margins.right + MIN_FLOW_WIDTH);
        const graph = layout(data, {
            width,
            height,
            nodePadding: ROW_SPACING,
            marginLeft: margins.left,
            marginRight: margins.right,
        });
        graph.margins = margins;

        const svg = doc.createElementNS(SVG_NS, 'svg');
        const outerHeight = height + VERTICAL_PAD * 2;
        svg.setAttribute('width', width);
        svg.setAttribute('height', outerHeight);
        svg.setAttribute('viewBox', `0 0 ${width} ${outerHeight}`);
        svg.setAttribute('role', 'img');
        svg.setAttribute('aria-label', 'Cash flow from income to spending, contributions, and surplus');

        const plot = doc.createElementNS(SVG_NS, 'g');
        plot.setAttribute('transform', `translate(0, ${VERTICAL_PAD})`);
        svg.appendChild(plot);

        const title = (parent, text) => {
            const el = doc.createElementNS(SVG_NS, 'title');
            el.textContent = text;
            parent.appendChild(el);
        };

        graph.links.forEach(link => {
            const path = doc.createElementNS(SVG_NS, 'path');
            path.setAttribute('d', linkPath(link));
            path.setAttribute('fill', link.target.color);
            path.setAttribute('fill-opacity', '0.35');
            path.addEventListener('mouseenter', () => path.setAttribute('fill-opacity', '0.6'));
            path.addEventListener('mouseleave', () => path.setAttribute('fill-opacity', '0.35'));
            title(path, `${link.source.label} → ${link.target.label}: ${money.format(link.value)}${share(link.value)}`);
            plot.appendChild(path);
        });

        const lastColumn = graph.columnCount - 1;
        graph.nodes.forEach(node => {
            const rect = doc.createElementNS(SVG_NS, 'rect');
            rect.setAttribute('x', node.x0);
            rect.setAttribute('y', node.y0);
            rect.setAttribute('width', node.x1 - node.x0);
            rect.setAttribute('height', Math.max(node.y1 - node.y0, 1));
            rect.setAttribute('fill', node.color);
            rect.setAttribute('rx', 2);
            title(rect, `${node.label}: ${money.format(node.value)}${share(node.value)}`);
            plot.appendChild(rect);

            const onLeft = node.column === 0;
            const x = onLeft ? node.x0 - LABEL_GAP : node.x1 + LABEL_GAP;
            const middle = (node.y0 + node.y1) / 2;
            const label = doc.createElementNS(SVG_NS, 'text');
            label.setAttribute('text-anchor', onLeft ? 'end' : 'start');
            label.setAttribute('fill', 'currentColor');
            if (node.column !== 0 && node.column !== lastColumn) {
                // Middle-column labels sit over link bands; a halo keeps them legible.
                label.setAttribute('style', 'paint-order: stroke; stroke: oklch(var(--b1)); stroke-width: 3px;');
            }
            const line = (text, dy, size, weight, opacity) => {
                const tspan = doc.createElementNS(SVG_NS, 'tspan');
                tspan.setAttribute('x', x);
                tspan.setAttribute('y', middle + dy);
                tspan.setAttribute('font-size', size);
                tspan.setAttribute('font-weight', weight);
                if (opacity) tspan.setAttribute('fill-opacity', opacity);
                tspan.textContent = text;
                label.appendChild(tspan);
            };
            // Two lines centered on the node: name just above, amount just below.
            line(truncate(node.label), -2, NAME_SIZE, 600);
            line(money.format(node.value), 11, AMOUNT_SIZE, 400, '0.7');
            title(label, node.label);
            plot.appendChild(label);
        });

        container.replaceChildren(svg);
        return graph;
    }

    function mount(container, data) {
        render(container, data);
        if (typeof ResizeObserver === 'undefined') return;
        let lastWidth = container.clientWidth;
        new ResizeObserver(() => {
            if (container.clientWidth === lastWidth) return;
            lastWidth = container.clientWidth;
            render(container, data);
        }).observe(container);
    }

    const api = {layout, render, mount, labelMargins};
    if (typeof module !== 'undefined' && module.exports) {
        module.exports = api;
    } else {
        root.FinanceSankey = api;
    }
})(typeof window !== 'undefined' ? window : this);
