"""Team image server: the API under /api and the built web app on every other path, from one process.

The web app is a single-page application, so a path that is not a file (/data, /flow, a chat link) returns
index.html and the app's router takes over. Paths under /api never fall back to the page.
"""

from __future__ import annotations

import os
from pathlib import Path

import uvicorn
from starlette.exceptions import HTTPException
from starlette.staticfiles import StaticFiles

from eai.api.main import app

WEB = Path(os.environ.get("EAI_WEB_DIST", "/app/web"))


class SinglePageApp(StaticFiles):
    async def get_response(self, path: str, scope):
        try:
            response = await super().get_response(path, scope)
        except HTTPException as exc:
            if exc.status_code != 404 or path.startswith(("api/", "metrics")):
                raise
            response = await super().get_response("index.html", scope)
        if response.media_type == "text/html":
            response.headers["Cache-Control"] = "no-cache"  # always load the current app shell
        return response


app.mount("/", SinglePageApp(directory=WEB, html=True), name="web")


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("EAI_PORT", "8080")))
