// Lantern's "Harbor" palette: deep navy with a lantern-amber accent.
// The themes keep DaisyUI's names "dark" and "light", so data-theme values,
// theme.js and the stored preference are unchanged; only the colours differ.
// Pages sit on base-200 and cards on base-100 (as in DaisyUI's own dark theme).
const harborDark = {
  'color-scheme': 'dark',
  primary: '#5b8fd6',
  'primary-content': '#0b1422',
  secondary: '#8193ab',
  'secondary-content': '#0b1422',
  accent: '#f2b544',
  'accent-content': '#0b1422',
  neutral: '#21324d',
  'neutral-content': '#d7e0ec',
  'base-100': '#16243a',
  'base-200': '#0f1a2a',
  'base-300': '#0b1422',
  'base-content': '#d7e0ec',
  info: '#60a5fa',
  'info-content': '#0b1422',
  success: '#4ade80',
  'success-content': '#0b1422',
  warning: '#fbbf24',
  'warning-content': '#0b1422',
  error: '#f87171',
  'error-content': '#0b1422',
};

const harborLight = {
  'color-scheme': 'light',
  primary: '#2f6bbd',
  'primary-content': '#ffffff',
  secondary: '#56677f',
  'secondary-content': '#ffffff',
  accent: '#a16207',
  'accent-content': '#ffffff',
  neutral: '#1b2a44',
  'neutral-content': '#e8eef6',
  'base-100': '#ffffff',
  'base-200': '#eef2f7',
  'base-300': '#dbe3ee',
  'base-content': '#16243a',
  info: '#2563eb',
  'info-content': '#ffffff',
  success: '#15803d',
  'success-content': '#ffffff',
  warning: '#a8430a',
  'warning-content': '#ffffff',
  error: '#b91c1c',
  'error-content': '#ffffff',
};

module.exports = {
  content: ['./app/templates/**/*.html', './app/static/js/**/*.js'],
  theme: { extend: {} },
  plugins: [require('daisyui')],
  daisyui: { themes: [{ dark: harborDark, light: harborLight }], darkTheme: 'dark', logs: false },
};
