// Small Markdown subset: fenced code, headings, quotes, lists, checklists, links, #tags.
// Everything is HTML-escaped first, then the result is run through DOMPurify before it
// touches the DOM. No regex lookbehind (older iOS Safari rejects it at parse time).

const TAG_RE = /(^|[^\p{L}\p{N}_/&#])#(?!\d+(?![\p{L}\p{N}_-]))([\p{L}\p{N}_][\p{L}\p{N}_-]{0,49})/gu;
const ITEM_RE = /^(\s*)([-*+]|\d{1,9}[.)])\s+(.*)$/;
const HR_RE = /^ {0,3}([-*_])(?:\s*\1){2,}\s*$/;
const HEADING_RE = /^ {0,3}(#{1,6})\s+(.*?)\s*#*\s*$/;
const FENCE_RE = /^ {0,3}(`{3,}|~{3,})/;
const QUOTE_RE = /^ {0,3}>/;
const MAX_EMPHASIS_LINE = 4000;
const TASK_LINE_RE = /^((?:\s*>\s?)*\s*(?:[-*+]|\d{1,9}[.)])\s+)\[( |x|X)\]/;

const PURIFY_CONFIG = {
  ALLOWED_TAGS: ['p', 'br', 'strong', 'em', 'del', 'code', 'pre', 'blockquote', 'ul', 'ol', 'li',
    'a', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'hr', 'input', 'span'],
  ALLOWED_ATTR: ['href', 'rel', 'target', 'type', 'checked', 'class', 'data-line', 'data-tag'],
  ALLOW_DATA_ATTR: false,
  // Only href is checked against this strict scheme list; the plain-value attributes below are
  // declared URI-safe, otherwise DOMPurify would test e.g. type="checkbox" against the regex too.
  ALLOWED_URI_REGEXP: /^(?:https?:|mailto:)/i,
  ADD_URI_SAFE_ATTR: ['type', 'checked', 'data-line', 'data-tag'],
  RETURN_DOM_FRAGMENT: true,
};

let hooked = false;

function installHooks() {
  if (hooked || !window.DOMPurify) return;
  hooked = true;
  window.DOMPurify.addHook('afterSanitizeAttributes', (node) => {
    if (node.tagName === 'A') {
      node.setAttribute('target', '_blank');
      node.setAttribute('rel', 'noopener noreferrer nofollow');
    }
    if (node.tagName === 'INPUT' && node.getAttribute('type') !== 'checkbox') node.remove();
  });
}

export const escapeHtml = (text) => text
  .replace(/&/g, '&amp;')
  .replace(/</g, '&lt;')
  .replace(/>/g, '&gt;')
  .replace(/"/g, '&quot;')
  .replace(/'/g, '&#39;');

function emphasis(s) {
  return s
    .replace(/\*\*(\S(?:.*?\S)?)\*\*/g, '<strong>$1</strong>')
    .replace(/(^|[^\w])__(\S(?:.*?\S)?)__(?!\w)/g, '$1<strong>$2</strong>')
    .replace(/(^|[^\w*])\*(\S(?:.*?\S)?)\*(?![\w*])/g, '$1<em>$2</em>')
    .replace(/(^|[^\w])_(\S(?:.*?\S)?)_(?!\w)/g, '$1<em>$2</em>')
    .replace(/~~(\S(?:.*?\S)?)~~/g, '<del>$1</del>');
}

function inline(text) {
  const slots = [];
  const slot = (html) => {
    slots.push(html);
    return `\u0000${slots.length - 1}\u0000`;
  };
  let s = text.replace(/\u0000/g, '');
  s = s.replace(/`([^`\n]+)`/g, (_, code) => slot(`<code>${escapeHtml(code)}</code>`));
  s = s.replace(/\[([^\]\n]+)\]\((https?:\/\/[^\s)]+|mailto:[^\s)]+)\)/gi,
    (_, label, url) => slot(`<a href="${escapeHtml(url)}">${emphasis(escapeHtml(label))}</a>`));
  s = s.replace(/https?:\/\/[^\s<>"'`\u0000]+/gi, (match) => {
    const url = match.replace(/[.,;:!?)\]}]+$/, '');
    return slot(`<a href="${escapeHtml(url)}">${escapeHtml(url)}</a>`) + match.slice(url.length);
  });
  s = escapeHtml(s);
  // Emphasis regexes are quadratic on adversarial input; skip them on absurdly long lines.
  if (s.length <= MAX_EMPHASIS_LINE) s = emphasis(s);
  s = s.replace(TAG_RE, (_, pre, tag) => `${pre}<span class="tag" data-tag="${tag.toLowerCase()}">#${tag}</span>`);
  for (let pass = 0; pass < 3 && s.includes('\u0000'); pass += 1) {
    s = s.replace(/\u0000(\d+)\u0000/g, (_, n) => slots[Number(n)] ?? '');
  }
  return s;
}

function buildList(items, pos, indent) {
  const { ordered } = items[pos.i];
  let html = ordered ? '<ol>' : '<ul>';
  while (pos.i < items.length && items[pos.i].indent === indent && items[pos.i].ordered === ordered) {
    const item = items[pos.i];
    pos.i += 1;
    let body = item.task === null
      ? ''
      : `<input type="checkbox" data-line="${item.line}"${item.task ? ' checked' : ''}> `;
    body += item.text.split('\n').map(inline).join('<br>');
    while (pos.i < items.length && items[pos.i].indent > indent) {
      body += buildList(items, pos, items[pos.i].indent);
    }
    html += `<li${item.task === null ? '' : ' class="task"'}>${body}</li>`;
  }
  return html + (ordered ? '</ol>' : '</ul>');
}

function startsBlock(line) {
  return FENCE_RE.test(line) || HEADING_RE.test(line) || HR_RE.test(line)
    || QUOTE_RE.test(line) || ITEM_RE.test(line);
}

function renderBlocks(lines, base) {
  const out = [];
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    if (!line.trim()) {
      i += 1;
      continue;
    }
    const fence = line.match(FENCE_RE);
    if (fence) {
      const closing = new RegExp(`^ {0,3}${fence[1][0]}{${fence[1].length},}\\s*$`);
      const code = [];
      i += 1;
      while (i < lines.length && !closing.test(lines[i])) {
        code.push(lines[i]);
        i += 1;
      }
      i += 1;
      out.push(`<pre><code>${escapeHtml(code.join('\n'))}</code></pre>`);
      continue;
    }
    const heading = line.match(HEADING_RE);
    if (heading) {
      out.push(`<h${heading[1].length}>${inline(heading[2])}</h${heading[1].length}>`);
      i += 1;
      continue;
    }
    if (HR_RE.test(line)) {
      out.push('<hr>');
      i += 1;
      continue;
    }
    if (QUOTE_RE.test(line)) {
      const start = i;
      const inner = [];
      while (i < lines.length && QUOTE_RE.test(lines[i])) {
        inner.push(lines[i].replace(/^ {0,3}> ?/, ''));
        i += 1;
      }
      out.push(`<blockquote>${renderBlocks(inner, base + start)}</blockquote>`);
      continue;
    }
    if (ITEM_RE.test(line)) {
      const items = [];
      while (i < lines.length) {
        const m = lines[i].match(ITEM_RE);
        if (m) {
          const task = m[3].match(/^\[( |x|X)\](?:\s+(.*))?$/);
          items.push({
            indent: m[1].replace(/\t/g, '    ').length,
            ordered: /\d/.test(m[2]),
            text: task ? task[2] || '' : m[3],
            task: task ? task[1] !== ' ' : null,
            line: base + i,
          });
          i += 1;
        } else if (items.length && /^\s{2,}\S/.test(lines[i])) {
          items[items.length - 1].text += `\n${lines[i].trim()}`;
          i += 1;
        } else if (!lines[i].trim() && i + 1 < lines.length && ITEM_RE.test(lines[i + 1])) {
          i += 1;
        } else {
          break;
        }
      }
      const pos = { i: 0 };
      while (pos.i < items.length) out.push(buildList(items, pos, items[pos.i].indent));
      continue;
    }
    const paragraph = [line];
    i += 1;
    while (i < lines.length && lines[i].trim() && !startsBlock(lines[i])) {
      paragraph.push(lines[i]);
      i += 1;
    }
    out.push(`<p>${paragraph.map(inline).join('<br>')}</p>`);
  }
  return out.join('');
}

export function renderMarkdown(source) {
  return renderBlocks(source.replace(/\r\n?/g, '\n').split('\n'), 0);
}

export function toggleTaskInSource(body, lineIndex, checked) {
  const lines = body.split('\n');
  if (lines[lineIndex] === undefined) return body;
  lines[lineIndex] = lines[lineIndex].replace(TASK_LINE_RE, `$1[${checked ? 'x' : ' '}]`);
  return lines.join('\n');
}

export function renderMarkdownInto(el, source, { onToggleTask } = {}) {
  el.classList.add('md');
  if (!window.DOMPurify) {
    el.textContent = source;
    return;
  }
  installHooks();
  el.replaceChildren(window.DOMPurify.sanitize(renderMarkdown(source), PURIFY_CONFIG));
  if (onToggleTask) {
    el.querySelectorAll('input[type=checkbox][data-line]').forEach((box) => {
      box.addEventListener('change', () => onToggleTask(Number(box.dataset.line), box.checked));
    });
  }
}
