import { api, setCsrf } from './api.js';
import { h, clear, icon } from './dom.js';

export function showLogin(root, { message = '', onLogin }) {
  const error = h('div', { class: 'form-error', role: 'alert', hidden: !message }, message);
  const username = h('input', {
    id: 'login-user', name: 'username', autocomplete: 'username', autocapitalize: 'off',
    spellcheck: 'false', required: true,
  });
  const password = h('input', {
    id: 'login-pass', name: 'password', type: 'password', autocomplete: 'current-password', required: true,
  });
  const submit = h('button', { class: 'btn primary wide', type: 'submit' }, 'Sign in');
  const form = h('form', { class: 'login-card', novalidate: true },
    h('div', { class: 'login-logo' }, icon('hash', 28)),
    h('h1', {}, 'Oui Notes'),
    h('p', { class: 'muted' }, 'Sign in to your private notes.'),
    h('label', { for: 'login-user' }, 'Username'), username,
    h('label', { for: 'login-pass' }, 'Password'), password,
    error, submit);
  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    submit.disabled = true;
    error.hidden = true;
    try {
      const me = await api('POST', '/api/auth/login', {
        json: { username: username.value, password: password.value },
      });
      setCsrf(me.csrf_token);
      password.value = '';
      onLogin(me);
    } catch (err) {
      error.textContent = err.message;
      error.hidden = false;
      submit.disabled = false;
      password.select();
    }
  });
  clear(root).append(h('div', { class: 'login-screen' }, form));
  username.focus();
}
