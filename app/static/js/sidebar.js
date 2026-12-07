import { api } from './api.js';
import { h, clear, icon, toast, popupMenu, formDialog, confirmDialog } from './dom.js';
import { state, on, emit, loadChannels } from './store.js';
import { goTo } from './timeline.js';
import { openSettings } from './settings.js';
import { openAdmin } from './admin.js';

let list;
let dragId = null;

export function mountSidebar(container, { onLogout }) {
  list = h('nav', { class: 'channel-list', 'aria-label': 'Channels' });
  container.append(
    h('div', { class: 'sidebar-head' },
      h('span', { class: 'brand' }, icon('hash', 20), 'Oui Notes'),
      h('button', {
        class: 'icon-btn drawer-close', 'aria-label': 'Close channel list',
        onclick: () => emit('drawer', false),
      }, icon('x'))),
    h('div', { class: 'section-title' },
      h('span', {}, 'Channels'),
      h('button', {
        class: 'icon-btn', title: 'New channel', 'aria-label': 'New channel', onclick: createChannel,
      }, icon('plus', 16))),
    list,
    userFooter(onLogout),
  );
  on('channels', render);
  on('channel', render);
  render();
}

function userFooter(onLogout) {
  const me = state.me;
  return h('div', { class: 'user-bar' },
    h('div', { class: 'avatar', 'aria-hidden': 'true' }, me.username[0].toUpperCase()),
    h('div', { class: 'user-name' }, me.username, me.is_admin ? h('small', {}, 'Administrator') : null),
    me.is_admin
      ? h('button', { class: 'icon-btn', title: 'Admin panel', 'aria-label': 'Admin panel', onclick: openAdmin }, icon('shield'))
      : null,
    h('button', {
      class: 'icon-btn', title: 'Settings', 'aria-label': 'Settings', onclick: () => openSettings(),
    }, icon('sliders')),
    h('button', { class: 'icon-btn', title: 'Sign out', 'aria-label': 'Sign out', onclick: onLogout }, icon('logout')));
}

function render() {
  clear(list);
  for (const channel of state.channels) list.append(channelRow(channel));
}

function channelRow(channel) {
  const row = h('div', {
    class: `channel${channel.id === state.currentId ? ' active' : ''}`,
    draggable: 'true',
    dataset: { id: channel.id },
  },
  h('button', {
    class: 'channel-main',
    'aria-current': channel.id === state.currentId ? 'page' : null,
    onclick: () => {
      emit('drawer', false);
      goTo(channel.id);
    },
  }, icon('hash', 16), h('span', { class: 'channel-name' }, channel.name),
  channel.note_count ? h('span', { class: 'count' }, channel.note_count) : null),
  h('button', {
    class: 'icon-btn channel-menu',
    'aria-label': `Options for ${channel.name}`,
    onclick: (event) => {
      event.stopPropagation();
      popupMenu(event.currentTarget, channelMenu(channel));
    },
  }, icon('more', 16)));
  attachDrag(row, channel);
  return row;
}

function channelMenu(channel) {
  const index = state.channels.findIndex((c) => c.id === channel.id);
  return [
    { label: 'Rename', icon: 'edit', run: () => renameChannel(channel) },
    { label: 'Move up', icon: 'up', disabled: index === 0, run: () => shift(channel.id, -1) },
    { label: 'Move down', icon: 'down', disabled: index === state.channels.length - 1, run: () => shift(channel.id, 1) },
    'sep',
    { label: 'Delete channel', icon: 'trash', danger: true, run: () => deleteChannel(channel) },
  ];
}

function attachDrag(row, channel) {
  const clearMarks = () => list.querySelectorAll('.drop-before, .drop-after').forEach((el) => el.classList.remove('drop-before', 'drop-after'));
  row.addEventListener('dragstart', (event) => {
    dragId = channel.id;
    event.dataTransfer.effectAllowed = 'move';
    event.dataTransfer.setData('text/plain', String(channel.id));
    row.classList.add('dragging');
  });
  row.addEventListener('dragend', () => {
    dragId = null;
    row.classList.remove('dragging');
    clearMarks();
  });
  row.addEventListener('dragover', (event) => {
    if (dragId === null || dragId === channel.id) return;
    event.preventDefault();
    const after = event.clientY - row.getBoundingClientRect().top > row.offsetHeight / 2;
    clearMarks();
    row.classList.add(after ? 'drop-after' : 'drop-before');
  });
  row.addEventListener('drop', (event) => {
    event.preventDefault();
    const after = row.classList.contains('drop-after');
    clearMarks();
    if (dragId !== null && dragId !== channel.id) place(dragId, channel.id, after);
  });
}

async function saveOrder(ids) {
  try {
    await api('PUT', '/api/channels/order', { json: { ids } });
    await loadChannels();
  } catch (err) {
    toast(err.message, { kind: 'error' });
  }
}

function place(movedId, targetId, after) {
  const ids = state.channels.map((c) => c.id).filter((id) => id !== movedId);
  ids.splice(ids.indexOf(targetId) + (after ? 1 : 0), 0, movedId);
  return saveOrder(ids);
}

function shift(channelId, delta) {
  const ids = state.channels.map((c) => c.id);
  const from = ids.indexOf(channelId);
  const to = from + delta;
  if (to < 0 || to >= ids.length) return;
  ids.splice(to, 0, ids.splice(from, 1)[0]);
  saveOrder(ids);
}

async function createChannel() {
  let created;
  const done = await formDialog({
    title: 'Create channel',
    description: 'Channels keep related notes together, like folders in a chat.',
    fields: [{ name: 'name', label: 'Channel name', placeholder: 'e.g. recipes', maxlength: 100 }],
    submitText: 'Create',
    onSubmit: async ({ name }) => {
      created = await api('POST', '/api/channels', { json: { name } });
    },
  });
  if (done) {
    await loadChannels();
    emit('drawer', false);
    goTo(created.id);
  }
}

async function renameChannel(channel) {
  const done = await formDialog({
    title: 'Rename channel',
    fields: [{ name: 'name', label: 'Channel name', value: channel.name, maxlength: 100 }],
    onSubmit: ({ name }) => api('PATCH', `/api/channels/${channel.id}`, { json: { name } }),
  });
  if (done) await loadChannels();
}

async function deleteChannel(channel) {
  const count = channel.note_count;
  const ok = await confirmDialog(
    `Delete #${channel.name} and its ${count} note${count === 1 ? '' : 's'}, including attachments? This cannot be undone.`,
    { title: 'Delete channel', confirmText: 'Delete', danger: true },
  );
  if (!ok) return;
  try {
    await api('DELETE', `/api/channels/${channel.id}`);
    await loadChannels();
    if (state.currentId === channel.id) goTo(state.channels[0].id);
  } catch (err) {
    toast(err.message, { kind: 'error' });
  }
}
