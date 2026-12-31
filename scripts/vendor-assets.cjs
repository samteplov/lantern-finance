// Run after npm ci --ignore-scripts. Copy only pinned, local packages.
const fs = require('node:fs');
const path = require('node:path');
const crypto = require('node:crypto');
const destination = 'app/static/vendor';
fs.mkdirSync(path.join(destination, 'licenses'), { recursive: true });
const copies = {
  'htmx.min.js': 'node_modules/htmx.org/dist/htmx.min.js',
  'chart.umd.min.js': 'node_modules/chart.js/dist/chart.umd.min.js',
  'chartjs-adapter-date-fns.bundle.min.js': 'node_modules/chartjs-adapter-date-fns/dist/chartjs-adapter-date-fns.bundle.min.js',
};
for (const [name, source] of Object.entries(copies)) {
  // Maps aren't served; avoid browser requests for unshipped source maps.
  const content = fs.readFileSync(source, 'utf8').replace(/^\/\/# sourceMappingURL=.*$/gm, '');
  fs.writeFileSync(path.join(destination, name), content);
}
const licenses = {
  'htmx.org': 'LICENSE', 'chart.js': 'LICENSE.md',
  'chartjs-adapter-date-fns': 'LICENSE.md', 'date-fns': 'LICENSE.md',
  '@kurkle/color': 'LICENSE.md', 'tailwindcss': 'LICENSE', 'daisyui': 'LICENSE',
};
for (const [pkg, license] of Object.entries(licenses)) {
  // Packages rename their licence file between releases (LICENSE.md ↔ LICENSE).
  const names = [license, 'LICENSE', 'LICENSE.md', 'LICENSE.txt'];
  const found = names.map(n => path.join('node_modules', pkg, n)).find(f => fs.existsSync(f));
  if (!found) throw new Error(`No licence file for ${pkg} (tried ${names.join(', ')})`);
  fs.copyFileSync(found, path.join(destination, 'licenses', pkg.replace('/', '-') + '.txt'));
}
const files = ['tailwind.css', ...Object.keys(copies)];
const manifest = {
  packages: require('../package.json').devDependencies,
  sha256: Object.fromEntries(files.map(name => [name,
    crypto.createHash('sha256').update(fs.readFileSync(path.join(destination, name))).digest('hex')])),
};
fs.writeFileSync(path.join(destination, 'manifest.json'), JSON.stringify(manifest, null, 2) + '\n');
