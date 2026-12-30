// Chart colours follow the light/dark theme (moved out of base.html).
//
// The old handler wrote into chart.options, which in Chart.js 4 holds
// resolved option proxies: `labels = labels || {}` stored a proxy back into
// the chart's options, and the next update threw ("t.startsWith is not a
// function", "Recursion detected") on every chart page. That broke the first
// chart (the dashboard's Liquidity doughnut stayed blank) and, because the
// throw ended the loop, left the other charts uncoloured. It now writes plain
// values into the chart's own options (chart.config.options), and one failing
// chart can't stop the rest.
(function (root) {
    'use strict';

    function child(obj, key) {
        if (!obj[key] || typeof obj[key] !== 'object') obj[key] = {};
        return obj[key];
    }

    // Write the theme colours into a plain options object (a chart's config.options).
    function themeOptions(options, colors) {
        options.color = colors.text;
        const plugins = child(options, 'plugins');
        child(child(plugins, 'legend'), 'labels').color = colors.text;
        const tooltip = child(plugins, 'tooltip');
        tooltip.titleColor = colors.text;
        tooltip.bodyColor = colors.text;
        tooltip.footerColor = colors.text;
        tooltip.backgroundColor = colors.surface;
        tooltip.borderColor = colors.grid;
        tooltip.borderWidth = 1;
        Object.keys(options.scales || {}).forEach(function (key) {
            const scale = options.scales[key];
            if (!scale || typeof scale !== 'object') return;
            child(scale, 'ticks').color = colors.text;
            child(scale, 'grid').color = colors.grid;
        });
        return options;
    }

    function resolvedThemeColor(doc, expression, fallback) {
        const probe = doc.createElement('span');
        probe.style.color = expression;
        probe.style.position = 'absolute';
        probe.style.visibility = 'hidden';
        doc.documentElement.appendChild(probe);
        const resolved = root.getComputedStyle(probe).color;
        probe.remove();
        return resolved && resolved !== 'rgba(0, 0, 0, 0)' ? resolved : fallback;
    }

    function applyChartTheme() {
        const Chart = root.Chart;
        if (!Chart) return;
        const doc = root.document;
        // Resolve DaisyUI's OKLCH channels to RGB for canvas text.
        const colors = {
            text: resolvedThemeColor(doc, 'oklch(var(--bc))', '#d7e0ec'),
            grid: resolvedThemeColor(doc, 'oklch(var(--bc) / 0.18)', 'rgba(215, 224, 236, 0.18)'),
            surface: resolvedThemeColor(doc, 'oklch(var(--b1))', '#16243a'),
        };
        Chart.defaults.color = colors.text;
        Chart.defaults.borderColor = colors.grid;
        // Pie and doughnut slices are separated by the card colour, not white.
        Chart.defaults.elements.arc.borderColor = colors.surface;
        const tip = Chart.defaults.plugins.tooltip;
        Chart.defaults.plugins.legend.labels.color = colors.text;
        tip.titleColor = tip.bodyColor = tip.footerColor = colors.text;
        tip.backgroundColor = colors.surface;
        tip.borderColor = colors.grid;
        tip.borderWidth = 1;
        themeCharts(Object.values(Chart.instances || {}), colors);
    }

    // Recolour live charts: into each chart's own options, never chart.options
    // (resolved proxies), and one chart's failure doesn't stop the rest.
    function themeCharts(charts, colors) {
        charts.forEach(function (chart) {
            try {
                themeOptions(chart.config.options, colors);
                chart.update();
            } catch (error) {
                if (root.console) root.console.error('chart theme', error);
            }
        });
    }

    const api = {themeOptions, themeCharts};
    if (typeof module !== 'undefined' && module.exports) {
        module.exports = api;
    } else {
        applyChartTheme();
        root.addEventListener('finance-theme-change', applyChartTheme);
    }
})(typeof window !== 'undefined' ? window : this);
