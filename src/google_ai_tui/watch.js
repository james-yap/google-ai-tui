(extract, {index, stream}) => {
  // Only retain the newest snapshot if Python is still consuming the last one.
  let latest, wake, timer, previous;
  const observer = new MutationObserver(check);
  function publish(value) {
    if (value.done) {
      observer.disconnect();
      clearTimeout(timer);
    }
    if (wake) {
      wake(value);
      wake = null;
    } else {
      latest = value;
    }
  }
  function check() {
    const root = document.querySelectorAll('[data-subtree="aimc"]')[index];
    if (!root) {
      if (document.querySelector('#captcha-form, .g-recaptcha, form[action*="consent.google"]')) {
        publish({done: true, challenge: true});
      }
      return;
    }
    const done = !!root.querySelector('[data-xid="Gd7Hsc"]');
    if (!done && (!stream || timer)) return;
    const body = root.querySelector('.pWvJNd');
    if (!body && !done) return;
    const runs = extract(body || root);
    if (done) return publish({runs, done});
    if (!runs.some(([, text]) => text.trim())) return;
    const current = JSON.stringify(runs);
    if (current === previous) return;
    previous = current;
    publish({runs, done});
    // Coalesce bursts, but never delay the first or final frame.
    timer = setTimeout(() => { timer = null; check(); }, 65);
  }
  observer.observe(document, {subtree: true, childList: true, characterData: true});
  check();
  return {
    next() {
      if (!latest) return new Promise(resolve => { wake = resolve; });
      const value = latest;
      latest = null;
      return value;
    }
  };
}
