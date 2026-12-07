import { api } from './api.js';
import { h, clear, icon, toast, formatBytes } from './dom.js';
import { state, on, loadChannels, currentChannel } from './store.js';
import { addNote, goTo } from './timeline.js';

const MAX_FILES = 20;
const coarsePointer = window.matchMedia('(pointer: coarse)').matches;
const GENERIC_PASTE_NAME = /^image\.(png|jpe?g|gif|webp)$/i;

export function mountComposer(container, dropZone) {
  let files = [];
  let sending = false;
  const chips = h('div', { class: 'attach-chips' });
  const status = h('div', { class: 'composer-status muted small', hidden: true });
  const input = h('textarea', {
    class: 'composer-input', rows: 1, 'aria-label': 'Note text', placeholder: 'Write a note…',
  });
  const picker = h('input', { type: 'file', multiple: true, hidden: true });
  const overlay = h('div', { class: 'drop-overlay', hidden: true }, icon('upload', 28), 'Drop files to attach');
  const autoButton = h('button', { class: 'icon-btn toggle', type: 'button' }, icon('zap', 18));
  const sendButton = h('button', { class: 'icon-btn send', type: 'button', title: 'Send note', 'aria-label': 'Send note' }, icon('send', 18));
  const attachButton = h('button', { class: 'icon-btn', type: 'button', title: 'Attach files', 'aria-label': 'Attach files' }, icon('paperclip', 18));

  const syncAuto = () => {
    autoButton.classList.toggle('on', state.autoSort);
    autoButton.setAttribute('aria-pressed', String(state.autoSort));
    const label = state.autoSort ? 'Auto-sort rules: on' : 'Auto-sort rules: off';
    autoButton.title = label;
    autoButton.setAttribute('aria-label', label);
  };

  const autosize = () => {
    input.style.height = 'auto';
    input.style.height = `${Math.min(input.scrollHeight, 220)}px`;
  };

  const renderChips = () => {
    clear(chips);
    chips.hidden = files.length === 0;
    files.forEach((file, index) => {
      const thumb = file.type.startsWith('image/')
        ? h('img', { src: URL.createObjectURL(file), alt: '', class: 'chip-thumb' })
        : icon('file', 16);
      chips.append(h('div', { class: 'attach-chip' }, thumb,
        h('span', { class: 'chip-name' }, file.name),
        h('span', { class: 'muted small' }, formatBytes(file.size)),
        h('button', {
          class: 'icon-btn', type: 'button', 'aria-label': `Remove ${file.name}`,
          onclick: () => {
            if (thumb instanceof HTMLImageElement) URL.revokeObjectURL(thumb.src);
            files.splice(index, 1);
            renderChips();
          },
        }, icon('x', 14))));
    });
  };

  const addFiles = (incoming) => {
    for (const original of incoming) {
      if (files.length >= MAX_FILES) {
        toast(`At most ${MAX_FILES} files per note`, { kind: 'error' });
        break;
      }
      const file = GENERIC_PASTE_NAME.test(original.name)
        ? new File([original], `pasted-${Date.now()}-${files.length}.${original.type.split('/')[1] || 'png'}`, { type: original.type })
        : original;
      files.push(file);
    }
    renderChips();
  };

  const send = async () => {
    const text = input.value.trim();
    if (sending || (!text && !files.length) || !state.currentId) return;
    sending = true;
    sendButton.disabled = true;
    const form = new FormData();
    form.set('body', text);
    form.set('auto_sort', state.autoSort ? '1' : '0');
    for (const file of files) form.append('files', file, file.name);
    if (files.length) {
      status.textContent = `Uploading ${files.length} file${files.length > 1 ? 's' : ''} (${formatBytes(files.reduce((n, f) => n + f.size, 0))})…`;
      status.hidden = false;
    }
    try {
      const result = await api('POST', `/api/channels/${state.currentId}/notes`, { form });
      input.value = '';
      autosize();
      files = [];
      renderChips();
      if (result.channel_id === state.currentId) {
        addNote(result.note);
      } else {
        const destination = state.channels.find((c) => c.id === result.channel_id);
        toast(`Sorted into #${destination ? destination.name : 'another channel'}`, {
          action: { label: 'Open', run: () => goTo(result.channel_id, { note: result.note.id }) },
        });
      }
      loadChannels();
    } catch (err) {
      toast(err.message, { kind: 'error', timeout: 8000 });
    } finally {
      sending = false;
      sendButton.disabled = false;
      status.hidden = true;
      input.focus();
    }
  };

  autoButton.addEventListener('click', () => {
    state.autoSort = !state.autoSort;
    localStorage.setItem('autoSort', state.autoSort ? '1' : '0');
    syncAuto();
    toast(state.autoSort ? 'Auto-sort rules apply to new notes' : 'Auto-sort is off: notes stay in this channel');
  });
  sendButton.addEventListener('click', send);
  attachButton.addEventListener('click', () => picker.click());
  picker.addEventListener('change', () => {
    addFiles([...picker.files]);
    picker.value = '';
  });
  input.addEventListener('input', autosize);
  input.addEventListener('keydown', (event) => {
    if (event.key === 'Enter' && !event.shiftKey && !event.isComposing && !coarsePointer) {
      event.preventDefault();
      send();
    }
  });

  document.addEventListener('paste', (event) => {
    const pasted = [...(event.clipboardData?.files || [])];
    if (!pasted.length) return;
    const target = event.target;
    const typingElsewhere = target !== input && /^(INPUT|TEXTAREA|SELECT)$/.test(target.tagName);
    if (typingElsewhere || document.querySelector('dialog[open]')) return;
    event.preventDefault();
    addFiles(pasted);
    input.focus();
  });

  let dragDepth = 0;
  const hasFiles = (event) => [...(event.dataTransfer?.types || [])].includes('Files');
  dropZone.addEventListener('dragenter', (event) => {
    if (!hasFiles(event)) return;
    event.preventDefault();
    dragDepth += 1;
    overlay.hidden = false;
  });
  dropZone.addEventListener('dragover', (event) => hasFiles(event) && event.preventDefault());
  dropZone.addEventListener('dragleave', (event) => {
    if (!hasFiles(event)) return;
    dragDepth = Math.max(0, dragDepth - 1);
    if (dragDepth === 0) overlay.hidden = true;
  });
  dropZone.addEventListener('drop', (event) => {
    if (!hasFiles(event)) return;
    event.preventDefault();
    dragDepth = 0;
    overlay.hidden = true;
    addFiles([...event.dataTransfer.files]);
    input.focus();
  });

  on('channel', () => {
    const channel = currentChannel();
    input.placeholder = channel ? `Write a note in #${channel.name}` : 'Write a note…';
  });
  on('channels', () => {
    const channel = currentChannel();
    if (channel) input.placeholder = `Write a note in #${channel.name}`;
  });

  syncAuto();
  dropZone.append(overlay);
  container.append(chips, status,
    h('div', { class: 'composer-row' }, attachButton, input, autoButton, sendButton), picker);
}
