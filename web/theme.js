// Applies the saved or system colour theme before first paint (loaded as a blocking classic script).
(function () {
  var KEY = 'relay-theme';
  var media = window.matchMedia('(prefers-color-scheme: light)');
  var memory = null; // used for this tab when storage is unavailable
  function preference() {
    if (memory) return memory;
    try { return localStorage.getItem(KEY) || 'system'; } catch (error) { return 'system'; }
  }
  function apply() {
    var choice = preference();
    var theme = choice === 'system' ? (media.matches ? 'light' : 'dark') : choice;
    document.documentElement.dataset.theme = theme;
    document.documentElement.dataset.themeChoice = choice;
    var labels = {system: 'Theme: system', light: 'Theme: light', dark: 'Theme: dark'};
    document.querySelectorAll('[data-theme-toggle]').forEach(function (button) {
      button.setAttribute('aria-label', labels[choice] + '. Activate to change.');
      button.title = labels[choice];
      button.dataset.choice = choice;
    });
  }
  window.relayTheme = {
    cycle: function () {
      var order = ['system', 'light', 'dark'];
      var next = order[(order.indexOf(preference()) + 1) % order.length];
      memory = next;
      try { localStorage.setItem(KEY, next); } catch (error) { /* storage full or blocked: keep it for this tab */ }
      apply();
      return document.documentElement.dataset.themeChoice === 'system'
        ? 'system (' + document.documentElement.dataset.theme + ')' : document.documentElement.dataset.theme;
    },
    apply: apply,
  };
  media.addEventListener('change', apply);
  apply();
  document.addEventListener('DOMContentLoaded', apply);
})();
