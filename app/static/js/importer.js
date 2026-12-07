import { api } from './api.js';
import { h, clear } from './dom.js';
import { loadChannels } from './store.js';

export function renderImport(pane) {
  const file = h('input', { type: 'file', accept: '.zip,application/zip', id: 'import-file' });
  const result = h('div', { class: 'import-result', 'aria-live': 'polite' });
  const button = h('button', { class: 'btn primary', type: 'button' }, 'Import');

  button.addEventListener('click', async () => {
    if (!file.files.length) {
      clear(result).append(h('p', { class: 'form-error' }, 'Choose a .zip file first.'));
      return;
    }
    const form = new FormData();
    form.set('file', file.files[0], file.files[0].name);
    button.disabled = true;
    clear(result).append(h('p', { class: 'muted' }, 'Importing… large exports can take a few minutes. Keep this window open.'));
    try {
      const report = await api('POST', '/api/import/discord', { form });
      await loadChannels();
      clear(result).append(
        h('p', { class: 'ok-text' }, `Imported ${report.messages_imported} messages and ${report.attachments_imported} attachments into ${report.channels_created} new and ${report.channels_reused} existing channel(s).`),
        report.messages_duplicate ? h('p', { class: 'muted' }, `${report.messages_duplicate} messages were already imported and skipped.`) : null,
        report.messages_skipped ? h('p', { class: 'muted' }, `${report.messages_skipped} system or empty messages were skipped.`) : null,
        report.attachments_skipped ? h('p', { class: 'muted' }, `${report.attachments_skipped} attachments could not be imported.`) : null,
        report.warnings.length
          ? h('details', {}, h('summary', {}, `Warnings (${report.warnings.length + report.more_warnings})`),
            h('ul', {}, report.warnings.map((w) => h('li', {}, w))))
          : null,
      );
      file.value = '';
    } catch (err) {
      clear(result).append(h('p', { class: 'form-error' }, err.message));
    } finally {
      button.disabled = false;
    }
  });

  pane.append(
    h('h3', {}, 'Import from Discord'),
    h('p', { class: 'muted' }, 'Bring channels and messages over from a DiscordChatExporter export.'),
    h('ol', { class: 'steps' },
      h('li', {}, 'Export with DiscordChatExporter in ', h('strong', {}, 'JSON'), ' format with ', h('code', {}, '--media'), ' so attachments are downloaded.'),
      h('li', {}, 'Zip the output folder: the .json files plus their *_Files media folders.'),
      h('li', {}, 'Choose the .zip below. Channels, original timestamps and pinned messages are preserved.'),
      h('li', {}, 'Importing the same export twice is safe; messages already imported are skipped.')),
    h('label', { for: 'import-file' }, 'Export .zip'),
    file,
    h('div', { class: 'form-actions left' }, button),
    result,
  );
}
