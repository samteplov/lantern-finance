/*
 * Small trend lines on the dashboard (`<svg class="sparkline" data-values="[...]">`).
 *
 * The line is green when the value moved the good way and red otherwise. For
 * most series up is good; add `data-invert="true"` where up is bad, such as
 * liabilities, which are stored as positive amounts (ROADMAP UI-20: growing
 * debt was drawn green).
 */
(function (root) {
    'use strict';

    const C = (typeof module !== 'undefined' && module.exports) ? require('./brand-colors.js') : root.LanternColors;
    const GOOD = C.good;
    const BAD = C.bad;
    const WIDTH = 96;
    const HEIGHT = 28;

    function parseValues(raw) {
        try {
            const values = JSON.parse(raw || '[]');
            return Array.isArray(values) ? values.filter(v => typeof v === 'number' && Number.isFinite(v)) : [];
        } catch (e) {
            return [];
        }
    }

    function sparklineColor(values, invert) {
        const first = values[0];
        const last = values[values.length - 1];
        // A flat line counts as good either way.
        const good = invert ? last <= first : last >= first;
        return good ? GOOD : BAD;
    }

    function sparklinePoints(values, width = WIDTH, height = HEIGHT) {
        const min = Math.min(...values);
        const max = Math.max(...values);
        const range = max - min || 1;
        const stepX = width / (values.length - 1);
        return values.map((val, i) => {
            const x = i * stepX;
            const y = height - ((val - min) / range) * height;
            return `${x.toFixed(1)},${y.toFixed(1)}`;
        }).join(' ');
    }

    function renderSparkline(svgEl) {
        if (!svgEl) return;
        const values = parseValues(svgEl.dataset.values);
        if (values.length < 2) {
            svgEl.innerHTML = '';
            return;
        }
        const stroke = sparklineColor(values, svgEl.dataset.invert === 'true');
        svgEl.setAttribute('viewBox', `0 0 ${WIDTH} ${HEIGHT}`);
        svgEl.setAttribute('preserveAspectRatio', 'none');
        svgEl.innerHTML = `<polyline fill="none" stroke="${stroke}" stroke-width="2" points="${sparklinePoints(values)}" />`;
    }

    const api = {parseValues, sparklineColor, sparklinePoints, renderSparkline, GOOD, BAD};
    if (typeof module !== 'undefined' && module.exports) {
        module.exports = api;
    } else {
        root.Sparkline = api;
    }
})(typeof window !== 'undefined' ? window : this);
