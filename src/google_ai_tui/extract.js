root => {
  // Keep semantic content, not the page's formatting, controls or scripts.
  const runs = [];
  const listNumbers = new Map();
  let breaks = 0;
  const gap = n => { breaks = Math.max(breaks, n); };
  function emit(style, text) {
    if (!text && style !== 'table') return;
    if (breaks && runs.length && runs.at(-1)[0] !== 'cell') runs.push(['', '\n'.repeat(breaks)]);
    breaks = 0;
    runs.push([style, text]);
  }

  function visit(el, style = '') {
    if (el.nodeType === Node.TEXT_NODE) {
      const text = el.data.replace(/\s+/g, ' ');
      emit(style, breaks ? text.trimStart() : text);
      return;
    }
    if (el.nodeType !== Node.ELEMENT_NODE) return;
    if (el.matches('[data-xid="Gd7Hsc"], [data-xid="aim-aside-initial-corroboration-container"], button, [hidden], [aria-hidden="true"], script, style, svg, noscript, aside, nav, .iMqumd')) return;
    // Google wraps inline entity names in underlined buttons.
    if (el.matches('[role="button"]') && !el.closest('u')) return;
    if (getComputedStyle(el).display === 'none') return;
    if (el.matches('br')) return gap(1);
    if (el.matches('pre, .aiModeUiCodeBlock__Container')) {
      const pre = el.querySelector('pre') || el;
      const lang = el.querySelector('.GlO4G')?.textContent.trim() || '';
      gap(2);
      emit('code:' + lang, pre.textContent.trimEnd());
      gap(2);
      return;
    }
    if (el.matches('math')) {
      emit('inline', el.querySelector('annotation')?.textContent || el.textContent);
      return;
    }
    // Structural runs keep their plain-text separators for non-interactive clients.
    if (el.matches('table')) {
      gap(2);
      if (el.caption) visit(el.caption, style);
      gap(2);
      emit('table', '');
      for (const child of el.children) {
        if (child.matches('thead, tbody, tfoot, tr')) visit(child, style);
      }
      runs.push(['end-table', '']);
      gap(2);
      return;
    }
    if (el.matches('thead, tbody, tfoot, tr')) {
      if (el.matches('tr')) runs.push(['row', runs.at(-1)[0] === 'table' ? '' : '\n']);
      for (const child of el.children) visit(child, style);
      return;
    }
    if (el.matches('th, td')) {
      runs.push(['cell', runs.at(-1)[0] === 'row' ? '' : '  |  ']);
      breaks = 1;
      if (el.matches('th')) style = 'strong';
      for (const node of el.childNodes) visit(node, style);
      breaks = 0;
      return;
    }
    const block = el.matches('p, ul, ol, blockquote, [role="heading"], h1,h2,h3,h4,h5,h6') ||
      (el.matches('div') && getComputedStyle(el).display === 'block' && !el.closest('li, td, th, a'));
    if (block) gap(2);
    if (el.matches('li')) {
      // Streaming placeholders can remain at either end of a finished list.
      if (!el.innerText.trim()) return;
      gap(1);
      const list = el.parentElement;
      if (list.tagName === 'OL') {
        const number = listNumbers.get(list) ?? list.start;
        emit('strong', `${number}. `);
        listNumbers.set(list, number + 1);
      } else {
        emit('strong', '• ');
      }
    }
    if (el.matches('[role="heading"],h1,h2,h3,h4,h5,h6')) style = 'heading';
    else if (el.matches('strong,b')) style = 'strong';
    else if (el.matches('em,i')) style = 'em';
    else if (el.matches('a')) style = 'link';
    else if (el.matches('code')) style = 'inline';
    for (const node of el.childNodes) visit(node, style);
    if (block) gap(2);
  }
  visit(root);
  return runs;
}
