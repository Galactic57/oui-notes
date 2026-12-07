import { api } from './api.js';
import { formDialog, toast } from './dom.js';
import { state, loadChannels } from './store.js';
import { goTo } from './timeline.js';

const CACHE = 'oui-notes-share';
const KEY = 'oui-notes-pending-share';

// Called as early as possible: remember the share and clean the URL so a reload cannot repeat it.
export function captureShare() {
  const params = new URLSearchParams(location.search);
  const mode = params.get('share');
  if (!mode) return;
  const pending = mode === 'cache'
    ? { mode }
    : { mode: 'query', title: params.get('title') || '', text: params.get('text') || '', url: params.get('url') || '' };
  sessionStorage.setItem(KEY, JSON.stringify(pending));
  history.replaceState(null, '', `${location.pathname}${location.hash}`);
}

async function clearCache() {
  try {
    await caches.delete(CACHE);
  } catch {
    // Cache storage can be unavailable (private mode); nothing to clean up then.
  }
}

async function readCache() {
  const share = { title: '', text: '', url: '', files: [] };
  try {
    const cache = await caches.open(CACHE);
    const metaResponse = await cache.match('/share-data/meta');
    if (!metaResponse) return share;
    const meta = await metaResponse.json();
    Object.assign(share, { title: meta.title || '', text: meta.text || '', url: meta.url || '' });
    for (let index = 0; index < (meta.fileCount || 0); index += 1) {
      const response = await cache.match(`/share-data/file-${index}`);
      if (!response) continue;
      const blob = await response.blob();
      const name = decodeURIComponent(response.headers.get('X-Filename') || `shared-${index}`);
      share.files.push(new File([blob], name, { type: blob.type }));
    }
  } catch {
    // Treated as "nothing shared".
  }
  return share;
}

export async function openPendingShare() {
  const raw = sessionStorage.getItem(KEY);
  if (!raw) return;
  sessionStorage.removeItem(KEY);
  let pending;
  try {
    pending = JSON.parse(raw);
  } catch {
    return;
  }
  const share = pending.mode === 'cache' ? await readCache() : { ...pending, files: [] };
  const text = [...new Set([share.title, share.text, share.url].map((s) => s.trim()).filter(Boolean))].join('\n');
  if (!text && !share.files.length) {
    await clearCache();
    return;
  }
  let result;
  const done = await formDialog({
    title: 'Save shared content',
    description: share.files.length
      ? `Attached: ${share.files.map((f) => f.name).join(', ')}`
      : 'Choose where this note should go.',
    fields: [
      { name: 'text', label: 'Note text', type: 'textarea', value: text, rows: 5 },
      {
        name: 'channel', label: 'Save to', type: 'select', value: 'auto',
        options: [
          { value: 'auto', label: '⚡ Auto-sort with my rules' },
          ...state.channels.map((c) => ({ value: c.id, label: `# ${c.name}` })),
        ],
      },
    ],
    submitText: 'Save note',
    onSubmit: async ({ text: body, channel }) => {
      const form = new FormData();
      form.set('body', body);
      form.set('auto_sort', channel === 'auto' ? '1' : '0');
      for (const file of share.files) form.append('files', file, file.name);
      const target = channel === 'auto' ? state.currentId || state.channels[0].id : Number(channel);
      result = await api('POST', `/api/channels/${target}/notes`, { form });
    },
  });
  await clearCache();
  if (done && result) {
    await loadChannels();
    toast('Saved to your notes');
    goTo(result.channel_id, { note: result.note.id });
  }
}
