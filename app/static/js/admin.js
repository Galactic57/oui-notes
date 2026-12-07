import { api } from './api.js';
import { h, clear, openPanel, formDialog, confirmDialog, toast, formatBytes, formatDateTime } from './dom.js';

export function openAdmin() {
  openPanel('Administration', (body) => {
    const summary = h('p', { class: 'muted' });
    const table = h('div', { class: 'table-wrap' });
    body.append(
      h('div', { class: 'admin-bar' }, summary,
        h('button', { class: 'btn primary', onclick: () => addUser(reload) }, 'Add user')),
      table,
    );

    async function reload() {
      try {
        const data = await api('GET', '/api/admin/users');
        summary.textContent = `${data.users.length} account${data.users.length === 1 ? '' : 's'} · ${formatBytes(data.total_disk_bytes)} used in total`;
        clear(table).append(usersTable(data.users, reload));
      } catch (err) {
        clear(table).append(h('p', { class: 'form-error' }, err.message));
      }
    }
    reload();
  });
}

function usersTable(users, reload) {
  const head = ['User', 'Status', 'Last login', 'Notes', 'Files', 'Disk', ''];
  return h('table', { class: 'users' },
    h('thead', {}, h('tr', {}, head.map((label) => h('th', { scope: 'col' }, label)))),
    h('tbody', {}, users.map((user) => userRow(user, reload))));
}

function userRow(user, reload) {
  const isAdmin = user.role === 'admin';
  const guard = async (work, message) => {
    try {
      await work();
      if (message) toast(message);
      await reload();
    } catch (err) {
      toast(err.message, { kind: 'error' });
    }
  };
  const actions = [
    h('button', { class: 'btn small', onclick: () => resetPassword(user, reload) }, 'Reset password'),
  ];
  if (!isAdmin) {
    actions.push(
      h('button', {
        class: 'btn small',
        onclick: async () => {
          const enable = !user.is_active;
          if (!enable && !(await confirmDialog(`Disable ${user.username}? They will be signed out and unable to log in.`, { title: 'Disable account', confirmText: 'Disable', danger: true }))) return;
          guard(() => api('POST', `/api/admin/users/${user.username}/enabled`, { json: { enabled: enable } }),
            enable ? 'Account enabled' : 'Account disabled');
        },
      }, user.is_active ? 'Disable' : 'Enable'),
      h('button', { class: 'btn small danger-ghost', onclick: () => deleteUser(user, reload) }, 'Delete'),
    );
  }
  return h('tr', {},
    h('th', { scope: 'row' }, user.username, isAdmin ? h('span', { class: 'chip' }, 'admin') : null),
    h('td', {}, h('span', { class: `chip ${user.is_active ? 'ok' : 'off'}` }, user.is_active ? 'Active' : 'Disabled')),
    h('td', {}, formatDateTime(user.last_login_at)),
    h('td', { class: 'num' }, user.note_count),
    h('td', { class: 'num' }, user.attachment_count),
    h('td', { class: 'num' }, formatBytes(user.disk_bytes)),
    h('td', { class: 'row-actions' }, actions));
}

async function addUser(reload) {
  const done = await formDialog({
    title: 'Add user',
    description: 'Creates the account together with its private notes database and upload folder.',
    fields: [
      { name: 'username', label: 'Username', hint: 'Lowercase letters, digits and underscores; 2-32 characters.', maxlength: 32 },
      { name: 'password', label: 'Initial password', type: 'password', autocomplete: 'new-password', hint: 'At least 10 characters. Share it securely.' },
    ],
    submitText: 'Create account',
    onSubmit: (values) => api('POST', '/api/admin/users', { json: values }),
  });
  if (done) {
    toast(`Account ${done.username} created`);
    reload();
  }
}

async function resetPassword(user, reload) {
  const done = await formDialog({
    title: `Reset password for ${user.username}`,
    description: 'All of their sessions are revoked immediately.',
    fields: [{ name: 'password', label: 'New password', type: 'password', autocomplete: 'new-password', hint: 'At least 10 characters.' }],
    submitText: 'Reset password',
    onSubmit: ({ password }) => api('POST', `/api/admin/users/${user.username}/password`, { json: { password } }),
  });
  if (done) {
    toast('Password reset');
    reload();
  }
}

async function deleteUser(user, reload) {
  const done = await formDialog({
    title: `Delete ${user.username}`,
    description: `This removes the account and signs it out. ${user.note_count} note(s) and ${user.attachment_count} file(s) belong to it.`,
    fields: [
      { name: 'confirm', label: `Type “${user.username}” to confirm`, placeholder: user.username },
      { name: 'purge', label: 'Permanently delete their notes and files', type: 'checkbox', value: false, hint: 'If unticked, the folder is moved to _system/archive on the server and can be restored by hand.' },
    ],
    submitText: 'Delete account',
    danger: true,
    onSubmit: ({ confirm, purge }) => api('DELETE', `/api/admin/users/${user.username}`, {
      query: { confirm, purge: purge ? 'true' : 'false' },
    }),
  });
  if (done) {
    toast(`Account ${user.username} deleted`);
    reload();
  }
}
