import { api } from './api.js';
import { h, clear, openPanel, formDialog, toast, formatDateTime } from './dom.js';
import { state } from './store.js';
import { renderRules } from './rules.js';
import { renderImport } from './importer.js';

const TABS = [
  ['account', 'Account', renderAccount],
  ['rules', 'Auto-sort', renderRules],
  ['import', 'Import', renderImport],
];

export function openSettings(initial = 'account') {
  openPanel('Settings', (body) => {
    const pane = h('div', { class: 'tab-pane' });
    const nav = h('div', { class: 'tabs', role: 'tablist' });
    const buttons = new Map();
    const show = (id) => {
      for (const [key, button] of buttons) {
        button.classList.toggle('active', key === id);
        button.setAttribute('aria-selected', String(key === id));
      }
      clear(pane);
      TABS.find(([key]) => key === id)[2](pane);
    };
    for (const [id, label] of TABS) {
      const button = h('button', { class: 'tab', role: 'tab', onclick: () => show(id) }, label);
      buttons.set(id, button);
      nav.append(button);
    }
    body.append(nav, pane);
    show(initial);
  });
}

function describeAgent(ua) {
  if (!ua) return 'Unknown device';
  let browser = 'Browser';
  if (/Edg\//.test(ua)) browser = 'Edge';
  else if (/OPR\//.test(ua)) browser = 'Opera';
  else if (/Firefox\//.test(ua)) browser = 'Firefox';
  else if (/Chrome\//.test(ua)) browser = 'Chrome';
  else if (/Safari\//.test(ua)) browser = 'Safari';
  let os = 'unknown system';
  if (/Windows/.test(ua)) os = 'Windows';
  else if (/Android/.test(ua)) os = 'Android';
  else if (/iPhone|iPad/.test(ua)) os = 'iOS';
  else if (/Mac OS X/.test(ua)) os = 'macOS';
  else if (/Linux/.test(ua)) os = 'Linux';
  return `${browser} on ${os}`;
}

function renderAccount(pane) {
  const sessions = h('div', { class: 'session-list' });
  pane.append(
    h('h3', {}, 'Password'),
    h('p', { class: 'muted' }, `Signed in as ${state.me.username}.`),
    h('button', { class: 'btn', onclick: changePassword }, 'Change password'),
    h('h3', {}, 'Active sessions'),
    h('p', { class: 'muted' }, 'Devices currently signed in to your account. Revoke any you do not recognise.'),
    sessions,
  );
  loadSessions(sessions);
}

async function changePassword() {
  const done = await formDialog({
    title: 'Change password',
    description: 'Other devices will be signed out. You stay signed in here.',
    fields: [
      { name: 'current_password', label: 'Current password', type: 'password', autocomplete: 'current-password' },
      { name: 'new_password', label: 'New password', type: 'password', autocomplete: 'new-password', hint: 'At least 10 characters.' },
      { name: 'confirm', label: 'Repeat new password', type: 'password', autocomplete: 'new-password' },
    ],
    submitText: 'Change password',
    onSubmit: async ({ current_password: current, new_password: next, confirm }) => {
      if (next !== confirm) throw new Error('The new passwords do not match');
      await api('POST', '/api/auth/password', { json: { current_password: current, new_password: next } });
    },
  });
  if (done) toast('Password changed. Other devices were signed out.');
}

async function loadSessions(box) {
  try {
    const sessions = await api('GET', '/api/auth/sessions');
    clear(box);
    for (const session of sessions) {
      box.append(h('div', { class: 'session' },
        h('div', {},
          h('strong', {}, describeAgent(session.user_agent)),
          session.current ? h('span', { class: 'chip ok' }, 'This device') : null,
          h('div', { class: 'muted small' },
            `${session.ip || 'unknown IP'} · last active ${formatDateTime(session.last_seen_at)} · expires ${formatDateTime(session.expires_at)}`)),
        session.current ? null : h('button', {
          class: 'btn danger-ghost',
          onclick: async () => {
            try {
              await api('DELETE', `/api/auth/sessions/${session.id}`);
              loadSessions(box);
            } catch (err) {
              toast(err.message, { kind: 'error' });
            }
          },
        }, 'Revoke')));
    }
    if (sessions.length > 1) {
      box.append(h('button', {
        class: 'btn',
        onclick: async () => {
          await api('POST', '/api/auth/sessions/revoke-others');
          toast('Signed out of all other sessions');
          loadSessions(box);
        },
      }, 'Sign out all other sessions'));
    }
  } catch (err) {
    clear(box).append(h('p', { class: 'form-error' }, err.message));
  }
}
