"""Development-only updates for styles exported by a trusted Python module."""

import asyncio
import logging
from hashlib import sha256
from html import escape
from pathlib import Path
from uuid import uuid4

from starlette.responses import JSONResponse, Response

from spaday.bootstrap import _script_json

URL = "/_spaday/styles"
_UNAVAILABLE = object()
_logger = logging.getLogger(__name__)


def read_styles(namespace, names):
    styles = [namespace[name] for name in names]
    if any(not isinstance(css, str) or "</style" in css.lower() for css in styles):
        raise ValueError("Expected CSS strings without closing style tags")
    return styles


class LiveStyles:
    def __init__(self, module, names, initial, current):
        self.path = Path(module.__file__).resolve()
        self.namespace = {"__name__": module.__name__, "__package__": module.__package__, "__file__": str(self.path)}
        self.names = names
        self.current = current
        self.lock = asyncio.Lock()
        # The imported module may predate a save. Check the file on the first poll.
        self.source = None
        self.styles, self.body, self.etag = self.snapshot(initial)

    @staticmethod
    def snapshot(styles):
        body = JSONResponse(styles).body
        return styles, body, '"' + sha256(body).hexdigest() + '"'

    def refresh(self):
        try:
            source = self.path.read_bytes()
        except OSError as error:
            if self.source is not _UNAVAILABLE:
                _logger.warning("Could not read %s: %s", self.path, error)
            return _UNAVAILABLE, None
        if self.source == source:
            return source, None
        try:
            # A fresh namespace excludes deleted exports and avoids mutating the
            # running app. Compile the bytes directly even for same-size saves.
            namespace = self.namespace.copy()
            exec(compile(source, str(self.path), "exec"), namespace)
            return source, self.snapshot(read_styles(namespace, self.names))
        except (Exception, SystemExit):
            _logger.exception("Could not reload styles from %s", self.path)
            return source, None

    def authorized(self, request):
        session = self.current(request)
        return session is not None and session.generation == request.headers.get("x-generation")

    async def poll(self, request):
        if not self.authorized(request):
            return Response(status_code=403)
        async with self.lock:
            self.source, snapshot = await asyncio.to_thread(self.refresh)
            if snapshot is not None:
                self.styles, self.body, self.etag = snapshot
        if not self.authorized(request):
            return Response(status_code=403)
        headers = {"ETag": self.etag, "Cache-Control": "no-store"}
        if request.headers.get("if-none-match") == self.etag:
            return Response(status_code=304, headers=headers)
        return Response(self.body, media_type="application/json", headers=headers)

    def head(self, generation, nonce):
        attr = f' nonce="{escape(nonce, quote=True)}"' if nonce else ""
        group = uuid4().hex
        tags = "".join(f'<style{attr} data-spaday-live-styles="{group}">{css}</style>' for css in self.styles)
        return f"""{tags}<script{attr}>
(() => {{
  const sheets = Array.from(document.currentScript.getRootNode().querySelectorAll('style[data-spaday-live-styles="{group}"]'));
  if (sheets.length !== {len(self.styles)}) return;
  let delay = 500;
  const headers = {{'X-Generation': {_script_json(generation)}, 'If-None-Match': {_script_json(self.etag)}}};
  async function poll() {{
    if (!sheets.every(sheet => sheet.isConnected)) return;
    try {{
      const result = await fetch('{URL}', {{headers, mode: 'same-origin', cache: 'no-store', redirect: 'error'}});
      if (result.status === 403) return;
      if (result.status === 404) {{
        console.warn('Spaday style reload unavailable. Call host.use_styles before adding host.routes.');
        return;
      }}
      if (!result.ok && result.status !== 304) throw new Error(result.statusText);
      if (result.ok) {{
        const styles = await result.json();
        sheets.forEach((sheet, i) => {{
          if (sheet.textContent !== styles[i]) sheet.textContent = styles[i];
        }});
        headers['If-None-Match'] = result.headers.get('ETag');
      }}
      delay = 500;
    }} catch (error) {{
      if (delay === 500) console.warn('Spaday could not refresh styles', error);
      delay = Math.min(delay * 2, 10000);
    }}
    setTimeout(poll, delay);
  }}
  setTimeout(poll, delay);
}})();
</script>"""
