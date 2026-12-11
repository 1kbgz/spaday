"""Run one example for Playwright visual smoke tests."""

import importlib
import sys

import uvicorn


def _app(example: str):
    module = importlib.import_module(f"spaday.examples.{example}")
    if example == "export_jobs":
        import asyncio

        from starlette.responses import Response
        from starlette.routing import Route

        next_batch = asyncio.Queue()

        async def batches(sample):
            async for row in module.sample_batches(sample):
                if await next_batch.get() == "fail":
                    raise OSError("Simulated batch read failure")
                yield row

        async def advance(request):
            next_batch.put_nowait(request.query_params.get("batch", "ready"))
            return Response(status_code=204)

        app = module.create_app(batches)
        app.router.routes.insert(0, Route("/test/advance", advance, methods=["POST"]))
        return app
    if hasattr(module, "create_app"):
        return module.create_app()
    if hasattr(module, "app"):
        return module.app

    from spaday.backends.starlette import serve

    if example == "widget":
        return serve(module.build)
    if example == "devices":
        return serve(lambda: module.panel(module.DEVICES), store=module.DEVICES)
    raise ValueError(f"example {example!r} has no browser entry point")


if __name__ == "__main__":
    uvicorn.run(_app(sys.argv[1]), host="127.0.0.1", port=int(sys.argv[2]), log_level="warning")
