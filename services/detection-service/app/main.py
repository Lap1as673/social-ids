from fastapi import FastAPI, HTTPException
from contextlib import asynccontextmanager
from app.model import model
from app.db import init_db, SessionLocal, Alert
from app.schemas import AlertResponse
from prometheus_fastapi_instrumentator import Instrumentator
import uvicorn

@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db()
    yield

app = FastAPI(title="MiniLink Detection Service", lifespan=lifespan)

# Prometheus метрики
Instrumentator().instrument(app).expose(app)

@app.post("/predict", response_model=AlertResponse)
async def predict(flow: dict):
    # 1. Предсказание
    label, confidence = model.predict(flow)
    
    # 2. Если атака — пишем в БД
    message = "Attack detected!" if label == 1 else "Benign"
    
    if label == 1:
        async with SessionLocal() as db:
            alert = Alert(
                src_ip=flow.get("src_ip", "unknown"),
                dst_ip=flow.get("dst_ip", "unknown"),
                label=label,
                confidence=confidence,
                message=message
            )
            db.add(alert)
            await db.commit()
    
    return AlertResponse(label=label, confidence=confidence, message=message)

@app.get("/health")
async def health():
    return {"status": "ok"}

if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=8001)