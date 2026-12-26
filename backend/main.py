from fastapi import FastAPI

app = FastAPI(
    title="KHArecapMM Backend",
    version="0.1.0"
)

@app.get("/")
def root():
    return {
        "app": "KHArecapMM",
        "status": "online",
        "dubbing_enabled": False
    }

@app.get("/health")
def health():
    return {
        "status": "ok"
    }

@app.get("/api/status")
def status():
    return {
        "dubbing_enabled": False,
        "message": "AI dubbing is not connected yet"
    }
