from argparse import ArgumentParser

import uvicorn

from .app import create_app

parser = ArgumentParser()
parser.add_argument("--watch-styles", action="store_true", help="Apply edits to styles.py in open tabs")
app = create_app(watch_styles=parser.parse_args().watch_styles)
for token, (tenant, write) in app.state.accounts.items():
    role = "editor" if write else "viewer"
    print(f"{tenant} ({role}) http://127.0.0.1:8006/login/{token}", flush=True)
uvicorn.run(app, host="127.0.0.1", port=8006, access_log=False)
