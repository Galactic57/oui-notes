import { api } from './api.js';
import { h, clear, icon, formDialog, confirmDialog, toast } from './dom.js';
import { state } from './store.js';

const CONDITIONS = [
  ['keyword', 'Text contains a keyword'],
  ['regex', 'Text matches regex (ignore case)'],
  ['regex_cs', 'Text matches regex (case-sensitive)'],
  ['tag', 'Note has the #tag'],
  ['domain', 'A link points to the domain'],
  ['mime', 'Has an attachment of type'],
];
const HINTS = {
  keyword: 'Separate several keywords with commas; any one matching is enough.',
  regex: 'A regular expression, e.g. ^todo\\b',
  regex_cs: 'A regular expression where upper and lower case differ.',
  tag: 'Without the #, e.g. recipe',
  domain: 'e.g. youtube.com, youtu.be (subdomains match too)',
  mime: '',
};
const MIME_LABELS = { image: 'Image', pdf: 'PDF', audio: 'Audio', file: 'Other file' };
const conditionLabel = (type) => CONDITIONS.find(([key]) => key === type)?.[1] ?? type;

export function renderRules(pane) {
  const box = h('div', { class: 'rule-list' });
  pane.append(
    h('p', { class: 'muted' },
      'Rules run in order on every new note before it is saved. The first matching rule that has a channel decides where the note goes; tags from all matching rules are added, and later rules can react to them.'),
    h('button', { class: 'btn primary', onclick: () => editRule(null, reload) }, icon('plus', 16), 'Add rule'),
    box,
  );

  async function reload() {
    try {
      const rules = await api('GET', '/api/rules');
      clear(box);
      if (!rules.length) box.append(h('p', { class: 'muted' }, 'No rules yet. Example: link domain youtube.com → #videos.'));
      rules.forEach((rule, index) => box.append(ruleRow(rule, index, rules, reload)));
    } catch (err) {
      clear(box).append(h('p', { class: 'form-error' }, err.message));
    }
  }
  reload();
}

function ruleRow(rule, index, rules, reload) {
  const channel = state.channels.find((c) => c.id === rule.target_channel_id);
  const value = rule.cond_type === 'mime' ? MIME_LABELS[rule.cond_value] || rule.cond_value : rule.cond_value;
  const actions = [];
  if (channel) actions.push(`move to #${channel.name}`);
  if (rule.add_tags.length) actions.push(`add ${rule.add_tags.map((t) => `#${t}`).join(' ')}`);
  const guard = async (work) => {
    try {
      await work();
      await reload();
    } catch (err) {
      toast(err.message, { kind: 'error' });
    }
  };
  const move = (delta) => guard(() => {
    const ids = rules.map((r) => r.id);
    ids.splice(index + delta, 0, ids.splice(index, 1)[0]);
    return api('PUT', '/api/rules/order', { json: { ids } });
  });
  return h('div', { class: `rule${rule.enabled ? '' : ' disabled'}` },
    h('label', { class: 'switch', title: rule.enabled ? 'Enabled' : 'Disabled' },
      h('input', {
        type: 'checkbox', checked: rule.enabled, 'aria-label': `Enable rule ${rule.name}`,
        onchange: (event) => guard(() => api('PUT', `/api/rules/${rule.id}`, { json: { ...rule, enabled: event.target.checked } })),
      })),
    h('div', { class: 'rule-text' },
      h('strong', {}, rule.name),
      h('div', { class: 'muted small' }, `If ${conditionLabel(rule.cond_type).toLowerCase()} “${value}” → ${actions.join(', ') || 'no action'}`)),
    h('div', { class: 'rule-actions' },
      h('button', { class: 'icon-btn', title: 'Move up', 'aria-label': 'Move rule up', disabled: index === 0, onclick: () => move(-1) }, icon('up', 16)),
      h('button', { class: 'icon-btn', title: 'Move down', 'aria-label': 'Move rule down', disabled: index === rules.length - 1, onclick: () => move(1) }, icon('down', 16)),
      h('button', { class: 'icon-btn', title: 'Edit', 'aria-label': 'Edit rule', onclick: () => editRule(rule, reload) }, icon('edit', 16)),
      h('button', {
        class: 'icon-btn', title: 'Delete', 'aria-label': 'Delete rule',
        onclick: async () => {
          if (await confirmDialog(`Delete the rule “${rule.name}”?`, { title: 'Delete rule', confirmText: 'Delete', danger: true })) {
            guard(() => api('DELETE', `/api/rules/${rule.id}`));
          }
        },
      }, icon('trash', 16))));
}

async function editRule(rule, reload) {
  const isMime = rule?.cond_type === 'mime';
  const done = await formDialog({
    title: rule ? 'Edit rule' : 'New rule',
    fields: [
      { name: 'name', label: 'Name (optional)', value: rule?.name ?? '', maxlength: 80 },
      { name: 'cond_type', label: 'When', type: 'select', value: rule?.cond_type ?? 'keyword', options: CONDITIONS.map(([value, label]) => ({ value, label })) },
      {
        name: 'cond_value', label: 'Value', value: isMime ? '' : rule?.cond_value ?? '', maxlength: 300,
        showIf: (v) => v.cond_type !== 'mime', hint: (v) => HINTS[v.cond_type] || '',
      },
      {
        name: 'cond_mime', label: 'Attachment type', type: 'select', value: isMime ? rule.cond_value : 'image',
        showIf: (v) => v.cond_type === 'mime',
        options: Object.entries(MIME_LABELS).map(([value, label]) => ({ value, label })),
      },
      {
        name: 'target', label: 'Then move the note to', type: 'select', value: rule?.target_channel_id ?? '',
        options: [{ value: '', label: '— keep it where it is —' }, ...state.channels.map((c) => ({ value: c.id, label: `# ${c.name}` }))],
      },
      { name: 'tags', label: 'And add tags', value: (rule?.add_tags ?? []).join(', '), placeholder: 'e.g. watch-later, video', hint: 'Separate with commas or spaces.' },
      { name: 'enabled', label: 'Rule is enabled', type: 'checkbox', value: rule ? rule.enabled : true },
    ],
    submitText: rule ? 'Save rule' : 'Add rule',
    onSubmit: async (v) => {
      const payload = {
        name: v.name,
        cond_type: v.cond_type,
        cond_value: v.cond_type === 'mime' ? v.cond_mime : v.cond_value,
        target_channel_id: v.target ? Number(v.target) : null,
        add_tags: v.tags.split(/[\s,]+/).filter(Boolean),
        enabled: v.enabled,
      };
      if (rule) await api('PUT', `/api/rules/${rule.id}`, { json: payload });
      else await api('POST', '/api/rules', { json: payload });
    },
  });
  if (done) reload();
}
