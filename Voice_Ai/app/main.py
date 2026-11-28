from fastapi import FastAPI
from app.api.websocket import router
from app.services import music_service
app = FastAPI()

app.include_router(router)
app.include_router(music_service.router)

@app.get("/")
def root():
    return {"status": "Server running"}
print("[APP] routes:", [r.path for r in app.routes])