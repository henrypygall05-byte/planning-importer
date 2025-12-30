# app.py
from fastapi import FastAPI
from pydantic import BaseModel
from fastapi.middleware.cors import CORSMiddleware

from nottingham_importer import import_nottingham_application

app = FastAPI()

# Allow the Lovable app (and anything else) to call this API
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],          # later you can lock this down
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

class ImportRequest(BaseModel):
    ref: str

@app.post("/import-nottingham")
def import_nottingham_endpoint(payload: ImportRequest):
    summary, files, folder = import_nottingham_application(payload.ref)

    return {
        "reference": payload.ref,
        "summary": summary,
        "files": [str(p) for p in files],
        "download_folder": str(folder),
    }
