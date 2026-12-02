(() => {
  const KEY = 'messagehub.theme';
  let theme = 'auto';
  try { theme = JSON.parse(localStorage.getItem(KEY) || '{}').theme; } catch {}
  if (!['auto', 'light', 'dark'].includes(theme)) theme = 'auto';
  // Discard saved legacy skin choices while preserving the user's color mode.
  try { localStorage.setItem(KEY, JSON.stringify({theme})); } catch {}
  const mq = window.matchMedia ? window.matchMedia('(prefers-color-scheme: dark)') : null;
  const forced = new URLSearchParams(location.search).get('theme');
  function apply() {
    document.documentElement.dataset.theme = ['light', 'dark'].includes(forced)
      ? forced : theme === 'auto' ? (mq?.matches ? 'dark' : 'light') : theme;
  }
  function save(changes) {
    if (['auto', 'light', 'dark'].includes(changes.theme)) theme = changes.theme;
    try { localStorage.setItem(KEY, JSON.stringify({theme})); } catch {}
    apply();
  }
  window.MessageHubAmbient = {apply, save, getSettings: () => ({theme})};
  apply();
  document.addEventListener('DOMContentLoaded', () => {
    const control = document.getElementById('theme-mode');
    if (!control) return;
    control.value = theme;
    control.addEventListener('change', () => save({theme: control.value}));
  }, {once: true});
  if (mq?.addEventListener) mq.addEventListener('change', () => { if (theme === 'auto') apply(); });
  document.addEventListener('visibilitychange', () => { if (!document.hidden) apply(); });
})();
