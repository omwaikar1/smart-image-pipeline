"""Web app + REST API, deployed on Cloud Run.

Upload flow (Phase 3):
    1. POST /images            -> create images/{imageId} {status: UPLOADED}, return a signed PUT URL
    2. browser PUTs the file   -> gs://<project>-uploads/raw/{imageId}.{ext} (triggers the pipeline)
    3. GET /images/{imageId}   -> status + signed download URLs once COMPLETED
"""
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

app = FastAPI(title="Smart Image Pipeline")
templates = Jinja2Templates(directory=Path(__file__).parent / "templates")


@app.get("/healthz")
def healthz() -> dict:
    return {"status": "ok"}


@app.get("/", response_class=HTMLResponse)
def index(request: Request):
    return templates.TemplateResponse(request, "index.html")


@app.post("/images")
def create_image():
    # TODO(Phase 3): validate type/size, create the Firestore doc FIRST, then return a signed URL
    raise HTTPException(status_code=501, detail="Not implemented yet (Phase 3)")


@app.get("/images/{image_id}")
def get_image(image_id: str):
    # TODO(Phase 3): read images/{image_id}; add signed download URLs when COMPLETED
    raise HTTPException(status_code=501, detail="Not implemented yet (Phase 3)")
