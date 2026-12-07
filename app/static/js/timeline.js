import { api } from './api.js';
import {
  h, clear, icon, toast, popupMenu, formDialog, confirmDialog, openPanel,
  formatTime, formatDateTime, formatBytes, dayKey, dayLabel,
} from './dom.js';
import { renderMarkdownInto, toggleTaskInSource } from './markdown.js';
import { state, emit, loadChannels } from './store.js';

const PAGE = 50;
const INLINE_VIDEO = new Set(['video/mp4', 'video/webm']);
const view = { channelId: null, notes: [], hasOlder: false, hasNewer: false, busy: false, token: 0, stick: true };
let list;

export function mountTimeline(container) {
  list = h('div', { class: 'timeline', tabindex: '-1' });
  container.append(list);
  list.addEventListener('scroll', () => {
    view.stick = list.scrollHeight - list.scrollTop - list.clientHeight < 80;
    if (list.scrollTop < 120) loadOlder();
  }, { passive: true });
  list.addEventListener('click', (event) => {
    const tag = event.target.closest('.tag');
    if (tag) emit('search', `#${tag.dataset.tag}`);
  });
}

export async function goTo(channelId, { note = null } = {}) {
  const hash = `#/c/${channelId}`;
  if (location.hash !== hash) history.pushState(null, '', hash);
  return openChannel(channelId, { around: note });
}

export async function openChannel(id, { around = null } = {}) {
  const token = ++view.token;
  view.channelId = id;
  state.currentId = id;
  emit('channel', id);
  clear(list).append(h('div', { class: 'empty muted' }, 'Loading…'));
  try {
    const query = around ? { around, limit: PAGE } : { limit: PAGE };
    const data = await api('GET', `/api/channels/${id}/notes`, { query });
    if (token !== view.token) return;
    view.notes = data.notes;
    view.hasOlder = data.has_older;
    view.hasNewer = data.has_newer;
    renderAll();
    if (around) jumpTo(around);
    else scrollToBottom();
  } catch (err) {
    if (token !== view.token) return;
    if (err.status === 404) {
      await loadChannels();
      if (state.channels.length && state.channels[0].id !== id) return goTo(state.channels[0].id);
    }
    clear(list).append(h('div', { class: 'empty' }, err.message));
  }
  return undefined;
}

function scrollToBottom() {
  view.stick = true;
  list.scrollTop = list.scrollHeight;
}

function jumpTo(noteId) {
  const el = list.querySelector(`#note-${noteId}`);
  if (!el) return;
  view.stick = false;
  el.scrollIntoView({ block: 'center' });
  el.classList.add('flash');
  setTimeout(() => el.classList.remove('flash'), 2200);
}

function channelName() {
  return state.channels.find((c) => c.id === view.channelId)?.name ?? '';
}

function renderAll() {
  clear(list);
  if (view.hasOlder) {
    list.append(h('button', { class: 'btn ghost load-more', onclick: loadOlder }, 'Load older notes'));
  } else {
    list.append(h('div', { class: 'channel-intro' },
      h('h3', {}, `Welcome to #${channelName()}`),
      h('p', { class: 'muted' }, view.notes.length ? 'This is the beginning of the channel.' : 'No notes yet. Write one below, paste an image, or drop files here.')));
  }
  let lastDay = null;
  for (const note of view.notes) {
    const day = dayKey(note.created_at);
    if (day !== lastDay) {
      list.append(divider(note.created_at));
      lastDay = day;
    }
    list.append(buildNote(note));
  }
  if (view.hasNewer) {
    list.append(h('div', { class: 'jump-bar' },
      h('button', { class: 'btn', onclick: loadNewer }, 'Load newer notes'),
      h('button', { class: 'btn primary', onclick: () => openChannel(view.channelId) }, 'Jump to latest')));
  }
}

const divider = (iso) => h('div', { class: 'divider', role: 'separator' }, h('span', {}, dayLabel(iso)));

async function loadOlder() {
  if (!view.hasOlder || view.busy || !view.notes.length) return;
  view.busy = true;
  const token = view.token;
  try {
    const data = await api('GET', `/api/channels/${view.channelId}/notes`, {
      query: { before: view.notes[0].id, limit: PAGE },
    });
    if (token !== view.token) return;
    const previousHeight = list.scrollHeight;
    const previousTop = list.scrollTop;
    view.notes = [...data.notes, ...view.notes];
    view.hasOlder = data.has_older;
    renderAll();
    list.scrollTop = previousTop + list.scrollHeight - previousHeight;
  } catch (err) {
    toast(err.message, { kind: 'error' });
  } finally {
    view.busy = false;
  }
}

async function loadNewer() {
  if (!view.hasNewer || view.busy || !view.notes.length) return;
  view.busy = true;
  const token = view.token;
  try {
    const data = await api('GET', `/api/channels/${view.channelId}/notes`, {
      query: { after: view.notes[view.notes.length - 1].id, limit: PAGE },
    });
    if (token !== view.token) return;
    view.notes = [...view.notes, ...data.notes];
    view.hasNewer = data.has_newer;
    renderAll();
  } catch (err) {
    toast(err.message, { kind: 'error' });
  } finally {
    view.busy = false;
  }
}

export function addNote(note) {
  if (note.channel_id !== view.channelId) return;
  if (view.hasNewer) {
    openChannel(view.channelId);
    return;
  }
  view.notes.push(note);
  if (view.notes.length === 1) renderAll();
  else {
    const previous = view.notes[view.notes.length - 2];
    if (dayKey(previous.created_at) !== dayKey(note.created_at)) list.append(divider(note.created_at));
    list.append(buildNote(note));
  }
  scrollToBottom();
  watchPreviews(note);
}

function replaceNote(updated) {
  const index = view.notes.findIndex((n) => n.id === updated.id);
  if (index === -1) return;
  view.notes[index] = updated;
  list.querySelector(`#note-${updated.id}`)?.replaceWith(buildNote(updated));
}

function removeNote(noteId) {
  const top = list.scrollTop;
  view.notes = view.notes.filter((n) => n.id !== noteId);
  renderAll();
  list.scrollTop = top;
}

function watchPreviews(note) {
  if (!/https?:\/\//i.test(note.body) || note.previews.length) return;
  const delays = [3000, 8000, 16000];
  let attempt = 0;
  const tick = async () => {
    const current = view.notes.find((n) => n.id === note.id);
    if (!current || current.previews.length) return;
    try {
      const fresh = await api('GET', `/api/notes/${note.id}`);
      if (fresh.previews.length) {
        const stick = view.stick;
        replaceNote(fresh);
        if (stick) scrollToBottom();
        return;
      }
    } catch {
      return;
    }
    attempt += 1;
    if (attempt < delays.length) setTimeout(tick, delays[attempt]);
  };
  setTimeout(tick, delays[0]);
}

const iconButton = (label, name, onclick) => h('button', {
  class: 'icon-btn', type: 'button', title: label, 'aria-label': label, onclick,
}, icon(name, 16));

function buildNote(note) {
  const main = h('div', { class: 'note-main' });
  if (note.pinned) main.append(h('div', { class: 'note-flag' }, icon('pin', 12), 'Pinned'));
  if (note.body) {
    const body = h('div', { class: 'note-body' });
    renderMarkdownInto(body, note.body, { onToggleTask: (line, checked) => toggleTask(note, line, checked) });
    if (note.updated_at) {
      const marker = h('span', { class: 'edited', title: formatDateTime(note.updated_at) }, ' (edited)');
      const last = body.lastElementChild;
      (last && /^(P|H[1-6])$/.test(last.tagName) ? last : body).append(marker);
    }
    main.append(body);
  }
  for (const attachment of note.attachments) main.append(attachmentEl(attachment));
  for (const preview of note.previews) {
    const card = previewEl(preview);
    if (card) main.append(card);
  }
  const ruleTags = note.tags.filter((t) => t.source === 'rule');
  if (ruleTags.length) {
    main.append(h('div', { class: 'chips' }, ruleTags.map((t) => h('span', {
      class: 'tag chip', title: 'Added by an auto-sort rule', dataset: { tag: t.tag },
    }, `#${t.tag}`))));
  }
  return h('article', { class: `note${note.pinned ? ' pinned' : ''}`, id: `note-${note.id}` },
    h('time', { class: 'note-time', datetime: note.created_at, title: formatDateTime(note.created_at) }, formatTime(note.created_at)),
    main,
    h('div', { class: 'note-actions' },
      iconButton(note.pinned ? 'Unpin note' : 'Pin note', 'pin', () => togglePin(note)),
      iconButton('Edit note', 'edit', () => startEdit(note)),
      iconButton('More actions', 'more', (event) => popupMenu(event.currentTarget, [
        { label: 'Copy text', icon: 'copy', disabled: !note.body, run: () => copyText(note) },
        { label: 'Move to channel…', icon: 'move', run: () => moveNote(note) },
        'sep',
        { label: 'Delete note', icon: 'trash', danger: true, run: () => deleteNote(note) },
      ]))));
}

function attachmentEl(att) {
  const url = `/api/files/${att.id}`;
  let content;
  if (att.category === 'image') {
    const img = h('img', { class: 'att-img', src: url, alt: att.name, loading: 'lazy' });
    img.addEventListener('load', () => view.stick && scrollToBottom());
    content = h('a', { href: url, target: '_blank', rel: 'noopener' }, img);
  } else if (att.category === 'audio') {
    content = h('div', {}, h('div', { class: 'muted small' }, att.name),
      h('audio', { controls: true, preload: 'none', src: url }));
  } else if (INLINE_VIDEO.has(att.mime)) {
    content = h('div', {}, h('div', { class: 'muted small' }, att.name),
      h('video', { class: 'att-video', controls: true, preload: 'metadata', src: url }));
  } else {
    content = h('a', { class: 'file-chip', href: `${url}?download=1`, download: att.name },
      icon('file', 18), h('span', { class: 'file-name' }, att.name),
      h('span', { class: 'muted small' }, formatBytes(att.size)));
  }
  return h('div', { class: `att att-${att.category}` }, content,
    h('button', {
      class: 'icon-btn att-remove', type: 'button', title: 'Remove attachment', 'aria-label': `Remove ${att.name}`,
      onclick: () => removeAttachment(att),
    }, icon('x', 14)));
}

function previewEl(preview) {
  if (!/^https?:\/\//i.test(preview.url)) return null;
  const text = h('div', { class: 'preview-text' },
    preview.site_name ? h('div', { class: 'preview-site' }, preview.site_name) : null,
    h('div', { class: 'preview-title' }, preview.title),
    preview.description ? h('div', { class: 'preview-desc' }, preview.description) : null);
  const image = preview.image_id
    ? h('img', { class: 'preview-img', src: `/api/files/${preview.image_id}`, alt: '', loading: 'lazy' })
    : null;
  return h('a', { class: 'preview', href: preview.url, target: '_blank', rel: 'noopener noreferrer nofollow' }, text, image);
}

async function toggleTask(note, line, checked) {
  try {
    const body = toggleTaskInSource(note.body, line, checked);
    replaceNote(await api('PATCH', `/api/notes/${note.id}`, { json: { body } }));
  } catch (err) {
    toast(err.message, { kind: 'error' });
    replaceNote(note);
  }
}

async function togglePin(note) {
  try {
    replaceNote(await api('POST', `/api/notes/${note.id}/pin`, { json: { pinned: !note.pinned } }));
    loadChannels();
  } catch (err) {
    toast(err.message, { kind: 'error' });
  }
}

function startEdit(note) {
  const el = list.querySelector(`#note-${note.id}`);
  const main = el?.querySelector('.note-main');
  if (!main) return;
  const area = h('textarea', { class: 'edit-area', rows: 3, 'aria-label': 'Edit note text' });
  area.value = note.body;
  const resize = () => {
    area.style.height = 'auto';
    area.style.height = `${Math.min(area.scrollHeight + 2, 400)}px`;
  };
  const cancel = () => replaceNote(note);
  const save = async () => {
    try {
      const updated = await api('PATCH', `/api/notes/${note.id}`, { json: { body: area.value } });
      replaceNote(updated);
      watchPreviews({ ...updated, previews: [] });
    } catch (err) {
      toast(err.message, { kind: 'error' });
    }
  };
  area.addEventListener('input', resize);
  area.addEventListener('keydown', (event) => {
    if (event.key === 'Escape') cancel();
    if (event.key === 'Enter' && (event.ctrlKey || event.metaKey)) {
      event.preventDefault();
      save();
    }
  });
  const editor = h('div', { class: 'editor' }, area,
    h('div', { class: 'form-actions' },
      h('small', { class: 'muted' }, 'Ctrl+Enter to save, Esc to cancel'),
      h('button', { class: 'btn ghost', type: 'button', onclick: cancel }, 'Cancel'),
      h('button', { class: 'btn primary', type: 'button', onclick: save }, 'Save')));
  main.querySelector('.note-body')?.replaceWith(editor);
  if (!main.contains(editor)) main.prepend(editor);
  resize();
  area.focus();
}

async function copyText(note) {
  try {
    await navigator.clipboard.writeText(note.body);
    toast('Copied to clipboard');
  } catch {
    toast('Could not access the clipboard', { kind: 'error' });
  }
}

async function moveNote(note) {
  const others = state.channels.filter((c) => c.id !== view.channelId);
  if (!others.length) {
    toast('Create another channel first.');
    return;
  }
  const done = await formDialog({
    title: 'Move note',
    fields: [{ name: 'channel', label: 'Destination channel', type: 'select', options: others.map((c) => ({ value: c.id, label: `# ${c.name}` })) }],
    submitText: 'Move',
    onSubmit: ({ channel }) => api('POST', `/api/notes/${note.id}/move`, { json: { channel_id: Number(channel) } }),
  });
  if (done) {
    removeNote(note.id);
    loadChannels();
    toast('Note moved');
  }
}

async function deleteNote(note) {
  const ok = await confirmDialog('Delete this note and its attachments?', {
    title: 'Delete note', confirmText: 'Delete', danger: true,
  });
  if (!ok) return;
  try {
    await api('DELETE', `/api/notes/${note.id}`);
    removeNote(note.id);
    loadChannels();
  } catch (err) {
    toast(err.message, { kind: 'error' });
  }
}

async function removeAttachment(att) {
  const ok = await confirmDialog(`Remove ${att.name}?`, { title: 'Remove attachment', confirmText: 'Remove', danger: true });
  if (!ok) return;
  try {
    const result = await api('DELETE', `/api/attachments/${att.id}`);
    if (result.note_deleted) removeNote(result.note_id);
    else replaceNote(await api('GET', `/api/notes/${result.note_id}`));
    loadChannels();
  } catch (err) {
    toast(err.message, { kind: 'error' });
  }
}

export function openPins() {
  if (!view.channelId) return;
  const channelId = view.channelId;
  openPanel(`Pinned in #${channelName()}`, async (body, dialog) => {
    const render = async () => {
      clear(body).append(h('p', { class: 'muted' }, 'Loading…'));
      try {
        const pins = await api('GET', `/api/channels/${channelId}/pins`);
        clear(body);
        if (!pins.length) body.append(h('p', { class: 'muted' }, 'Nothing pinned yet. Use the pin button on a note.'));
        for (const note of pins) {
          body.append(h('div', { class: 'pin-item' },
            h('button', {
              class: 'pin-open',
              onclick: () => {
                dialog.close();
                goTo(channelId, { note: note.id });
              },
            }, h('span', { class: 'muted small' }, formatDateTime(note.created_at)),
            h('span', { class: 'pin-text' }, note.body.slice(0, 220) || `${note.attachments.length} attachment(s)`)),
            iconButton('Unpin', 'x', async () => {
              await api('POST', `/api/notes/${note.id}/pin`, { json: { pinned: false } });
              replaceNote(await api('GET', `/api/notes/${note.id}`).catch(() => note));
              loadChannels();
              render();
            })));
        }
      } catch (err) {
        clear(body).append(h('p', { class: 'form-error' }, err.message));
      }
    };
    render();
  }, { narrow: true });
}
