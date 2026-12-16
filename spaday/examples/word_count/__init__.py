"""Run with uvicorn spaday.examples.word_count:app."""

from css_pydantic import rule, stylesheet
from starlette.applications import Starlette
from starlette.responses import HTMLResponse
from starlette.routing import Mount as StaticMount, Route
from starlette.staticfiles import StaticFiles

from spaday import element
from spaday.bootstrap import bootstrap, bundles_dir
from spaday.python_handlers import Mount
from spaday.python_handlers.starlette import browser_routes

from . import words

STYLES = stylesheet(
    rule("body", margin="3rem auto", padding="0 1rem", max_width="40rem", font="1rem/1.5 system-ui, sans-serif"),
    rule("textarea", display="block", box_sizing="border-box", padding=".75rem", width="100%", margin=".5rem 0 1rem", font="inherit"),
    rule("button", float_="right", font="inherit"),
    rule("section:not(:has(textarea[inert])) p", display="none"),
)


mount = Mount(browser=words)
counter = element(
    "section",
    element("h1", "Word count"),
    element("label", "Your text", **{"for": "draft"}),
    mount("textarea", id="draft", rows=8).on("input", words.count),
    element("output", "0 words · 0 characters"),
    mount("button", "Select all").on("click", words.select_all),
    element("p", role="status").bind("textContent", "python.status"),
)
root = mount.page(counter)


async def editor(request):
    return HTMLResponse(
        bootstrap(page=root, title="Word count", tree="inline", layout="installed", styles=[STYLES], store={"python": {}}, **mount.runtime())
    )


app = Starlette(
    routes=[
        Route("/", editor),
        *browser_routes(mount),
        StaticMount("/js", StaticFiles(directory=bundles_dir("installed"))),
    ]
)
