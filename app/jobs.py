import logging
import queue
import threading
from concurrent.futures import ThreadPoolExecutor

from . import linkpreview, ocr
from .config import Settings

log = logging.getLogger("notes.jobs")


class Jobs:
  """Single OCR worker plus a small pool for link previews.

  With `background_jobs=False` (tests) nothing runs on its own: jobs are recorded and
  executed on demand by `drain()`, which keeps tests deterministic.
  """

  def __init__(self, settings: Settings):
    self.settings = settings
    self.inline = not settings.background_jobs
    self.pending: list[tuple] = []
    self._ocr_queue: queue.Queue = queue.Queue()
    self._thread: threading.Thread | None = None
    self._pool: ThreadPoolExecutor | None = None

  def start(self, users_with_pending: list[str] | None = None) -> None:
    if self.inline:
      return
    self._pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="preview")
    self._thread = threading.Thread(target=self._ocr_loop, name="ocr", daemon=True)
    self._thread.start()
    for username in users_with_pending or []:
      for attachment_id in ocr.pending_attachment_ids(self.settings, username):
        self._ocr_queue.put((username, attachment_id))

  def stop(self) -> None:
    if self._thread:
      self._ocr_queue.put(None)
      self._thread.join(timeout=5)
    if self._pool:
      self._pool.shutdown(wait=False, cancel_futures=True)

  def submit_ocr(self, username: str, attachment_id: str) -> None:
    if self.inline:
      self.pending.append(("ocr", username, attachment_id))
    else:
      self._ocr_queue.put((username, attachment_id))

  def submit_preview(self, username: str, note_id: int) -> None:
    if not self.settings.link_previews:
      return
    if self.inline:
      self.pending.append(("preview", username, note_id))
    elif self._pool:
      self._pool.submit(self._run, linkpreview.process, username, note_id)

  def drain(self) -> None:
    jobs, self.pending = self.pending, []
    for kind, username, ref in jobs:
      handler = ocr.process if kind == "ocr" else linkpreview.process
      self._run(handler, username, ref)

  def _run(self, handler, username: str, ref) -> None:
    try:
      handler(self.settings, username, ref)
    except Exception:
      log.exception("Background job failed (%s, %s)", handler.__module__, ref)

  def _ocr_loop(self) -> None:
    while True:
      item = self._ocr_queue.get()
      if item is None:
        return
      self._run(ocr.process, *item)
