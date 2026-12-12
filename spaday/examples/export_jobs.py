"""Run one CSV export at a time and follow it across page reloads."""

import asyncio
import logging
from contextlib import asynccontextmanager
from uuid import uuid4

from pydantic import BaseModel
from starlette.responses import JSONResponse
from starlette.routing import Route, WebSocketRoute
from transports import Hub, autosync, ws_endpoint

from spaday import CallEndpoint, If, Request, Sequence, SetField, Text, Wire, all_, any_, element, eq, field, item, not_
from spaday.backends.starlette import serve
from spaday.components import Each


class Export(BaseModel):
    id: str
    status: str = "queued"
    completed: int = 0
    message: str = ""


class Exports(BaseModel):
    jobs: list[Export]


def page():
    def start(sample):
        return Sequence(
            CallEndpoint("POST", "/exports", sample, result="started", request=Request("start", pending="starting")),
            If(field("started.ok"), SetField("selected", field("started.body.id"))),
        )

    return element(
        "main",
        element("h1", "CSV exports"),
        element("button", "Export sample").on("click", start("complete")).bind("disabled", "starting"),
        element("button", "Export incomplete sample").on("click", start("incomplete")).bind("disabled", "starting"),
        element("p").bind("textContent", "started.body.error"),
        element("p", "Export unavailable. It may have expired.", id="unavailable").compute(
            "hidden", not_(all_(field("selected"), field("exports.jobs")))
        ),
        Each(
            element(
                "section",
                element("h2", "Selected export"),
                element("output", Text(item("status"))),
                element("p", "Rows exported: ", Text(item("completed"))),
                element("pre", Text(item("message"))),
                element("button", "Cancel export")
                .on("click", CallEndpoint("POST", "/exports/cancel", item("id"), result="cancelled"))
                .compute("disabled", not_(any_(eq(item("status"), "queued"), eq(item("status"), "running")))),
            ).compute("hidden", not_(eq(item("id"), field("selected")))),
            field="exports.jobs",
            key="id",
        ),
        element("p").bind("textContent", "cancelled.body.error"),
    )


async def sample_batches(sample):
    for row in [("pens", 4), ("pads", None if sample == "incomplete" else 2), ("clips", 9)]:
        await asyncio.sleep(0.75)  # Simulate reading a batch from the data source.
        yield row


def create_app(batches=sample_batches):
    hub = Hub(key=lambda connection: "demo")
    jobs: dict[str, Export] = {}
    model = hub.share(Exports(jobs=[]))
    hub.subscribe("demo", model)
    slot = asyncio.Semaphore(1)
    tasks: dict[str, asyncio.Task] = {}

    def publish():
        hub.set_shared(model, Exports(jobs=list(jobs.values())))

    async def export(job, sample):
        async with slot:
            job.status = "running"
            publish()
            lines = ["item,quantity"]
            try:
                async for name, quantity in batches(sample):
                    if quantity is None:
                        job.status, job.message = "failed", f"Missing quantity for {name}."
                        publish()
                        return
                    lines.append(f"{name},{quantity}")
                    job.completed += 1
                    publish()
            except Exception:
                logging.getLogger(__name__).exception("Export %s failed while reading batches", job.id)
                job.status, job.message = "failed", "Could not read the export data."
                publish()
                return
            job.status, job.message = "succeeded", "\n".join(lines)
            publish()

    async def start(request):
        sample = await request.json()
        if sample not in ("complete", "incomplete"):
            return JSONResponse({"error": "Unknown sample"}, status_code=422)
        if len(jobs) >= 32:
            oldest = next((key for key in jobs if key not in tasks), None)
            if oldest is None:
                return JSONResponse({"error": "Export queue is full"}, status_code=429)
            del jobs[oldest]
        job = Export(id=uuid4().hex)
        jobs[job.id] = job
        publish()
        task = asyncio.create_task(export(job, sample))
        tasks[job.id] = task
        task.add_done_callback(lambda _: tasks.pop(job.id, None))
        return JSONResponse({"id": job.id}, status_code=202)

    async def cancel(request):
        key = await request.json()
        job = jobs.get(key) if isinstance(key, str) else None
        if job is None:
            return JSONResponse({"error": "Unknown export"}, status_code=404)
        if job.status in ("queued", "running"):
            tasks[key].cancel()
            job.status = "cancelled"
            publish()
        return JSONResponse({"id": key, "status": job.status})

    @asynccontextmanager
    async def lifespan(app):
        sync_task = asyncio.create_task(autosync(hub))
        try:
            yield
        finally:
            pending = [sync_task, *tasks.values()]
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)

    return serve(
        page,
        store={"selected": "", "starting": False},
        url={"selected": "job"},
        wire=Wire("/ws", model=model, namespace="exports", reconnect=True),
        routes=[
            Route("/exports", start, methods=["POST"]),
            Route("/exports/cancel", cancel, methods=["POST"]),
            WebSocketRoute("/ws", ws_endpoint(hub)),
        ],
        styles=["main:has(section:not([hidden])) #unavailable { display: none; }"],
        lifespan=lifespan,
    )


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(create_app(), host="127.0.0.1", port=8000)
