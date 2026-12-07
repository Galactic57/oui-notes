import { api } from './api.js';
import { h, clear, icon, debounce, formatDateTime } from './dom.js';
import { on } from './store.js';
import { goTo } from './timeline.js';

const LABELS = { tag: 'tag', file: 'file name', ocr: 'text in image' };
let token = 0;

function highlight(text, [start, end]) {
  const fragment = document.createDocumentFragment();
  const [first, ...rest] = text.split(start);
  fragment.append(first);
  for (const part of rest) {
    const [hit, tail = ''] = part.split(end);
    fragment.append(h('mark', {}, hit), tail);
  }
  return fragment;
}

export function mountSearch(slot, panelParent) {
  const input = h('input', {
    type: 'search', class: 'search-input', placeholder: 'Search all notes', autocomplete: 'off',
    'aria-label': 'Search all notes', enterkeyhint: 'search',
  });
  const panel = h('section', { class: 'search-panel', hidden: true, 'aria-label': 'Search results' });
  slot.append(h('div', { class: 'search-box' }, icon('search', 16), input));
  panelParent.append(panel);

  const close = () => {
    token += 1;
    panel.hidden = true;
    clear(panel);
  };

  const run = async () => {
    const query = input.value.trim();
    if (!query) {
      close();
      return;
    }
    const mine = ++token;
    try {
      const data = await api('GET', '/api/search', { query: { q: query } });
      if (mine !== token) return;
      clear(panel);
      panel.hidden = false;
      panel.append(h('header', { class: 'search-head' },
        h('strong', {}, `${data.results.length} result${data.results.length === 1 ? '' : 's'}`),
        h('span', { class: 'muted' }, ` for “${query}”`),
        h('button', { class: 'btn ghost', onclick: () => { input.value = ''; close(); } }, 'Close')));
      if (!data.results.length) panel.append(h('p', { class: 'muted pad' }, 'No notes match. Search covers text, tags, file names and text inside images.'));
      for (const result of data.results) {
        panel.append(h('button', {
          class: 'search-result',
          onclick: () => {
            input.value = '';
            close();
            goTo(result.channel_id, { note: result.note_id });
          },
        },
        h('div', { class: 'result-meta' },
          h('span', { class: 'chip' }, `# ${result.channel_name}`),
          LABELS[result.matched] ? h('span', { class: 'chip alt' }, LABELS[result.matched]) : null,
          h('span', { class: 'muted small' }, formatDateTime(result.created_at))),
        h('div', { class: 'result-snippet' }, highlight(result.snippet, data.marks))));
      }
    } catch (err) {
      if (mine !== token) return;
      clear(panel).append(h('p', { class: 'form-error pad' }, err.message));
      panel.hidden = false;
    }
  };

  const debounced = debounce(run, 200);
  input.addEventListener('input', debounced);
  input.addEventListener('keydown', (event) => {
    if (event.key === 'Escape') {
      input.value = '';
      close();
      input.blur();
    }
  });
  on('search', (text) => {
    input.value = text;
    run();
  });
  document.addEventListener('keydown', (event) => {
    const typing = /^(INPUT|TEXTAREA|SELECT)$/.test(event.target.tagName);
    if ((event.key === '/' && !typing) || ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'k')) {
      event.preventDefault();
      input.focus();
      input.select();
    }
  });
}
