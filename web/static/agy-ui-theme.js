(function () {
  var KEY = 'ui-theme';
  var root = document.documentElement;
  var mq = window.matchMedia ? window.matchMedia('(prefers-color-scheme: dark)') : null;

  function resolve(pref) {
    if (pref === 'light' || pref === 'dark') return pref;
    return mq && mq.matches ? 'dark' : 'light';
  }

  function apply(pref) {
    var mode = pref || localStorage.getItem(KEY) || 'auto';
    root.dataset.themePref = mode;
    root.dataset.theme = resolve(mode);
  }

  apply();
  if (mq && mq.addEventListener) {
    mq.addEventListener('change', function () {
      if ((localStorage.getItem(KEY) || 'auto') === 'auto') apply('auto');
    });
  }

  window.AgyTheme = {
    getPref: function () { return localStorage.getItem(KEY) || 'auto'; },
    getEffective: function () { return root.dataset.theme || 'light'; },
    set: function (pref) {
      localStorage.setItem(KEY, pref);
      apply(pref);
      window.dispatchEvent(new CustomEvent('agy-theme-change', { detail: { pref: pref, theme: root.dataset.theme } }));
    },
    cycle: function () {
      var cur = this.getEffective();
      this.set(cur === 'dark' ? 'light' : 'dark');
    }
  };
})();
