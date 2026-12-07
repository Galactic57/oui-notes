import { api, setCsrf, onUnauthorized } from './api.js';
import { h, clear, icon, toast } from './dom.js';
import { state, on, currentChannel, loadChannels } from './store.js';
import { showLogin } from './login.js';
import { mountSidebar } from './sidebar.js';
import { mountTimeline, goTo, openChannel, openPins } from './timeline.js';
import { mountComposer } from './composer.js';
import { mountSearch } from './search.js';
import { captureShare, openPendingShare } from './share.js';

const root = document.getElementById('app');

function parseHash() {
  const match = location.hash.match(/^#\/c\/(\d+)(?:\/n\/(\d+))?$/);
  return match ? { channel: Number(match[1]), note: match[2] ? Number(match[2]) : null } : null;
}

function buildLayout() {
  const sidebar = h('aside', { class: 'sidebar', id: 'sidebar' });
  const backdrop = h('div', { class: 'backdrop', hidden: true });
  const title = h('span', { class: 'channel-title' });
  const topbarRight = h('div', { class: 'topbar-right' });
  const content = h('section', { class: 'content' });
  const composer = h('footer', { class: 'composer' });
  const pinsButton = h('button', {
    class: 'icon-btn', title: 'Pinned notes', 'aria-label': 'Pinned notes', onclick: openPins,
  }, icon('pin'));
  const main = h('main', { class: 'main' },
    h('header', { class: 'topbar' },
      h('button', {
        class: 'icon-btn menu-btn', 'aria-label': 'Open channel list', onclick: () => setDrawer(true),
      }, icon('menu')),
      h('div', { class: 'topbar-title' }, icon('hash', 20), title),
      topbarRight),
    content,
    composer);

  const setDrawer = (open) => {
    sidebar.classList.toggle('open', open);
    backdrop.hidden = !open;
  };
  backdrop.addEventListener('click', () => setDrawer(false));
  on('drawer', setDrawer);
  on('channel', () => {
    title.textContent = currentChannel()?.name ?? '';
  });
  on('channels', () => {
    title.textContent = currentChannel()?.name ?? '';
  });

  mountSidebar(sidebar, { onLogout: logout });
  mountTimeline(content);
  mountSearch(topbarRight, content);
  topbarRight.append(pinsButton);
  mountComposer(composer, main);
  return h('div', { class: 'app' }, sidebar, backdrop, main);
}

async function startApp(me) {
  state.me = me;
  setCsrf(me.csrf_token);
  clear(root).append(buildLayout());
  await loadChannels();
  const route = parseHash();
  const target = state.channels.find((c) => c.id === route?.channel) || state.channels[0];
  await goTo(target.id, { note: route && route.channel === target.id ? route.note : null });
  history.replaceState(null, '', `#/c/${target.id}`);
  openPendingShare();
}

function showLoginScreen(message = '') {
  state.me = null;
  state.currentId = null;
  setCsrf(null);
  showLogin(root, {
    message,
    onLogin: (me) => startApp(me).catch((err) => showLoginScreen(`Could not load your notes: ${err.message}`)),
  });
}

async function logout() {
  try {
    await api('POST', '/api/auth/logout');
  } catch {
    // Even if the request fails the local state is dropped; the cookie expires server-side.
  }
  showLoginScreen();
}

window.addEventListener('popstate', () => {
  const route = parseHash();
  if (state.me && route) openChannel(route.channel, { around: route.note });
});

onUnauthorized(() => {
  if (state.me) {
    showLoginScreen('Your session has ended. Please sign in again.');
    toast('Signed out', { kind: 'error' });
  }
});

async function boot() {
  captureShare();
  if ('serviceWorker' in navigator) {
    navigator.serviceWorker.register('/sw.js').catch(() => {});
  }
  try {
    const me = await api('GET', '/api/auth/me');
    await startApp(me);
  } catch {
    showLoginScreen();
  }
}

boot();
