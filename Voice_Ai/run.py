import uvicorn

if __name__ == "__main__":
    uvicorn.run("app.main:app", host="192.168.1.16", port=8000, reload=True,  ws_ping_interval=None,   # ← tắt ping
        ws_ping_timeout=None  )