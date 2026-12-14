"""Development-only updates for styles exported by a trusted Python module."""

import asyncio
import logging
from hashlib import sha256
from html import escape
from pathlib import Path

from starlette.responses import JSONResponse, Response

from spaday.bootstrap import _script_json

URL = "/_spaday/styles"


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
        self.source = self.path.read_bytes()
        self.update(initial)

    def update(self, styles):
        self.styles = styles
        self.body = JSONResponse(styles).body
        self.etag = '"' + sha256(self.body).hexdigest() + '"'

    def refresh(self):
        source = self.source
        try:
            source = self.path.read_bytes()
            if self.source == source:
                return source, None
            # A fresh namespace excludes deleted exports and avoids mutating the
            # running app. Compile the bytes directly even for same-size saves.
            namespace = self.namespace.copy()
            exec(compile(source, str(self.path), "exec"), namespace)
            return source, read_styles(namespace, self.names)
        except Exception:
            logging.getLogger(__name__).exception("Could not reload styles from %s", self.path)
            return source, None

    def authorized(self, request):
        session = self.current(request)
        return session is not None and session.generation == request.headers.get("x-generation")

    async def poll(self, request):
        if not self.authorized(request):
            return Response(status_code=403)
        async with self.lock:
            self.source, styles = await asyncio.to_thread(self.refresh)
            if styles is not None:
                self.update(styles)
        if not self.authorized(request):
            return Response(status_code=403)
        headers = {"ETag": self.etag, "Cache-Control": "no-store"}
        if request.headers.get("if-none-match") == self.etag:
            return Response(status_code=304, headers=headers)
        return Response(self.body, media_type="application/json", headers=headers)

    def script(self, generation, nonce):
        attr = f' nonce="{escape(nonce, quote=True)}"' if nonce else ""
        # bootstrap puts these style elements immediately before the head markup.
        return f"""<script{attr}>
(() => {{
  const sheets = [];
  let cursor = document.currentScript;
  for (let i = 0; i < {len(self.styles)}; ++i) {{
    cursor = cursor.previousElementSibling;
    sheets.unshift(cursor);
  }}
  const headers = {{'X-Generation': {_script_json(generation)}, 'If-None-Match': {_script_json(self.etag)}}};
  async function poll() {{
    if (!sheets.every(sheet => sheet.isConnected)) return;
    try {{
      const result = await fetch('{URL}', {{headers, mode: 'same-origin', cache: 'no-store', redirect: 'error'}});
      if (result.status === 403 || result.status === 404) return;
      if (result.ok) {{
        const styles = await result.json();
        sheets.forEach((sheet, i) => {{
          if (sheet.textContent !== styles[i]) sheet.textContent = styles[i];
        }});
        headers['If-None-Match'] = result.headers.get('ETag');
      }}
    }} catch (error) {{
      console.warn('Spaday could not refresh styles', error);
    }}
    setTimeout(poll, 500);
  }}
  setTimeout(poll, 500);
}})();
</script>"""
