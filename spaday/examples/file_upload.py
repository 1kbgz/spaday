"""Upload a small UTF-8 text file using a browser form and a Starlette route."""

from starlette.datastructures import UploadFile
from starlette.responses import HTMLResponse
from starlette.routing import Route

from spaday import element, render_html
from spaday.backends.starlette import serve

MAX_BYTES = 64 * 1024


def page(message="Choose a UTF-8 text file up to 64 KiB."):
    return element(
        "main",
        element("h1", "Import text"),
        element("p", message, role="status"),
        element(
            "form",
            element("label", "Text file", element("input", type="file", name="document", accept="text/plain,.txt", required=True)),
            element("button", "Import", type="submit"),
            method="post",
            action="/import",
            enctype="multipart/form-data",
        ),
    )


async def import_text(request):
    async with request.form(max_files=1, max_fields=0) as form:
        document = form.get("document")
        if not isinstance(document, UploadFile):
            message, status = "Choose a file and try again.", 422
        elif len(content := await document.read(MAX_BYTES + 1)) > MAX_BYTES:
            message, status = "File exceeds 64 KiB. Choose a smaller file.", 413
        else:
            try:
                text = content.decode("utf-8")
            except UnicodeDecodeError:
                message, status = "File must contain UTF-8 text. Choose another file.", 422
            else:
                message, status = f"Imported {len(text.splitlines())} lines.", 200
    return HTMLResponse(render_html(page(message)), status_code=status)


app = serve(lambda: page(), routes=[Route("/import", import_text, methods=["POST"])])


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=8000)
