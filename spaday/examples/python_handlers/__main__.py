import uvicorn

from .app import create_app

app = create_app()
for token, (tenant, write) in app.state.sessions.items():
    role = "editor" if write else "viewer"
    print(f"{tenant} ({role}) http://127.0.0.1:8006/login/{token}", flush=True)
uvicorn.run(app, host="127.0.0.1", port=8006, access_log=False)
