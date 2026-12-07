import { icon } from './icons.js';

export { icon };

export function h(tag, attrs, ...children) {
  const el = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs || {})) {
    if (value === undefined || value === null || value === false) continue;
    if (key === 'class') el.className = value;
    else if (key === 'dataset') Object.assign(el.dataset, value);
    else if (key.startsWith('on')) el.addEventListener(key.slice(2).toLowerCase(), value);
    else if (value === true) el.setAttribute(key, '');
    else el.setAttribute(key, value);
  }
  appendAll(el, children);
  return el;
}

export function appendAll(el, children) {
  for (const child of children.flat(Infinity)) {
    if (child === null || child === undefined || child === false) continue;
    el.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return el;
}

export const $ = (selector, root = document) => root.querySelector(selector);

export const clear = (el) => {
  el.replaceChildren();
  return el;
};

export function toast(message, { kind = 'info', timeout = 4500, action } = {}) {
  const box = document.getElementById('toasts');
  const el = h('div', { class: `toast ${kind}`, role: 'status' }, h('span', {}, message));
  if (action) {
    el.append(h('button', {
      class: 'link-btn',
      onclick: () => {
        el.remove();
        action.run();
      },
    }, action.label));
  }
  box.append(el);
  setTimeout(() => el.remove(), timeout);
}

export function closeMenus() {
  document.querySelectorAll('.menu').forEach((menu) => menu.remove());
}

export function popupMenu(anchor, items) {
  closeMenus();
  const menu = h('div', { class: 'menu', role: 'menu' });
  for (const item of items) {
    if (item === 'sep') {
      menu.append(h('div', { class: 'menu-sep' }));
      continue;
    }
    menu.append(h('button', {
      class: `menu-item${item.danger ? ' danger' : ''}`,
      role: 'menuitem',
      disabled: item.disabled,
      onclick: () => {
        closeMenus();
        item.run();
      },
    }, item.icon ? icon(item.icon, 16) : null, item.label));
  }
  document.body.append(menu);
  const rect = anchor.getBoundingClientRect();
  const { offsetWidth: width, offsetHeight: height } = menu;
  menu.style.left = `${Math.max(8, Math.min(rect.right - width, window.innerWidth - width - 8))}px`;
  const below = rect.bottom + 4;
  menu.style.top = `${below + height > window.innerHeight ? Math.max(8, rect.top - height - 4) : below}px`;
  setTimeout(() => {
    document.addEventListener('click', closeMenus, { once: true });
    document.addEventListener('keydown', (e) => e.key === 'Escape' && closeMenus(), { once: true });
  }, 0);
}

export function formDialog({
  title, description, fields = [], submitText = 'Save', danger = false, onSubmit = async () => {},
}) {
  return new Promise((resolve) => {
    const dialog = h('dialog', { class: 'dialog' });
    const error = h('div', { class: 'form-error', role: 'alert', hidden: true });
    const controls = {};
    const wrappers = {};
    const hints = {};
    const form = h('form', { class: 'form', novalidate: true });
    const read = () => {
      const values = {};
      for (const field of fields) {
        const control = controls[field.name];
        values[field.name] = field.type === 'checkbox' ? control.checked : control.value;
      }
      return values;
    };
    const refresh = () => {
      const values = read();
      for (const field of fields) {
        if (field.showIf) wrappers[field.name].hidden = !field.showIf(values);
        if (typeof field.hint === 'function') hints[field.name].textContent = field.hint(values);
      }
    };
    form.append(h('h2', {}, title));
    if (description) form.append(h('p', { class: 'muted' }, description));
    for (const field of fields) {
      const id = `f-${field.name}-${Math.random().toString(36).slice(2, 7)}`;
      let control;
      if (field.type === 'select') {
        control = h('select', { id, name: field.name },
          field.options.map((o) => h('option', { value: o.value, selected: String(o.value) === String(field.value) }, o.label)));
      } else if (field.type === 'textarea') {
        control = h('textarea', { id, name: field.name, rows: field.rows || 4, placeholder: field.placeholder, maxlength: field.maxlength });
        control.value = field.value ?? '';
      } else if (field.type === 'checkbox') {
        control = h('input', { id, name: field.name, type: 'checkbox', checked: !!field.value });
      } else {
        control = h('input', {
          id, name: field.name, type: field.type || 'text', value: field.value ?? '',
          placeholder: field.placeholder, autocomplete: field.autocomplete || 'off',
          maxlength: field.maxlength, autocapitalize: 'off', spellcheck: 'false',
        });
      }
      controls[field.name] = control;
      const wrapper = h('div', { class: 'field' });
      if (field.type === 'checkbox') wrapper.append(h('label', { class: 'check', for: id }, control, field.label));
      else wrapper.append(h('label', { for: id }, field.label), control);
      if (field.hint) {
        hints[field.name] = h('small', { class: 'muted' }, typeof field.hint === 'function' ? '' : field.hint);
        wrapper.append(hints[field.name]);
      }
      wrappers[field.name] = wrapper;
      form.append(wrapper);
    }
    form.addEventListener('input', refresh);
    form.addEventListener('change', refresh);
    const submit = h('button', { type: 'submit', class: `btn ${danger ? 'danger' : 'primary'}` }, submitText);
    const cancel = h('button', { type: 'button', class: 'btn ghost', onclick: () => dialog.close() }, 'Cancel');
    form.append(error, h('div', { class: 'form-actions' }, cancel, submit));
    form.addEventListener('submit', async (event) => {
      event.preventDefault();
      const values = read();
      submit.disabled = true;
      error.hidden = true;
      try {
        await onSubmit(values);
        resolve(values);
        dialog.close();
      } catch (err) {
        error.textContent = err.message;
        error.hidden = false;
        submit.disabled = false;
      }
    });
    dialog.addEventListener('close', () => {
      dialog.remove();
      resolve(null);
    });
    dialog.append(form);
    document.body.append(dialog);
    dialog.showModal();
    refresh();
    (Object.values(controls)[0] || submit).focus();
  });
}

export async function confirmDialog(message, { title = 'Are you sure?', confirmText = 'Confirm', danger = false } = {}) {
  return (await formDialog({ title, description: message, submitText: confirmText, danger })) !== null;
}

export function openPanel(title, build, { narrow = false } = {}) {
  const dialog = h('dialog', { class: `dialog panel${narrow ? ' narrow' : ''}` });
  const body = h('div', { class: 'panel-body' });
  dialog.append(
    h('header', { class: 'panel-head' },
      h('h2', {}, title),
      h('button', { class: 'icon-btn', 'aria-label': 'Close', onclick: () => dialog.close() }, icon('x'))),
    body,
  );
  dialog.addEventListener('click', (event) => event.target === dialog && dialog.close());
  dialog.addEventListener('close', () => dialog.remove());
  document.body.append(dialog);
  dialog.showModal();
  build(body, dialog);
  return dialog;
}

export function formatBytes(bytes) {
  if (bytes < 1024) return `${bytes} B`;
  const units = ['KB', 'MB', 'GB', 'TB'];
  let value = bytes / 1024;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  return `${value.toFixed(value < 10 ? 1 : 0)} ${units[unit]}`;
}

export const formatDateTime = (iso) => (iso ? new Date(iso).toLocaleString() : 'never');
export const formatTime = (iso) => new Date(iso).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
export const dayKey = (iso) => new Date(iso).toDateString();
export const dayLabel = (iso) => new Date(iso).toLocaleDateString(undefined, {
  weekday: 'long', year: 'numeric', month: 'long', day: 'numeric',
});

export function debounce(fn, delay) {
  let timer;
  return (...args) => {
    clearTimeout(timer);
    timer = setTimeout(() => fn(...args), delay);
  };
}
