from __future__ import annotations

import hmac
import logging
import os
import threading
from typing import Any

from fastapi import BackgroundTasks, FastAPI, Header, HTTPException, Request
from starlette.concurrency import run_in_threadpool
import uvicorn

from . import LAB_VERSION
from .config import LabConfig
from .dataset import validar_payload
from .runner import executar_experimento
from .platt_prospectivo import atualizar_protocolo, resumo_protocolo
from .storage import LabStorage


config = LabConfig.from_env()
storage = LabStorage(config)
app = FastAPI(title="Apostas Research Lab", version=LAB_VERSION)
_run_lock = threading.Lock()


def _auth(authorization: str | None) -> None:
    if not config.ingest_token:
        raise HTTPException(status_code=503, detail="LAB_INGEST_TOKEN não configurado")
    recebido = str(authorization or "")
    esperado = f"Bearer {config.ingest_token}"
    if not hmac.compare_digest(recebido, esperado):
        raise HTTPException(status_code=401, detail="Não autorizado")


def _executar_e_guardar(payload: dict[str, Any]) -> None:
    # Um único treino de cada vez. Um export posterior continuará guardado e
    # pode ser analisado pelo /run se chegar durante uma execução.
    if not _run_lock.acquire(blocking=False):
        return
    try:
        # Primeiro congela previsões futuras e coeficientes, ANTES da análise
        # histórica demorada. Falhas SHADOW não bloqueiam o Research Lab normal.
        try:
            anterior = storage.get_json("shadow/platt_prospectivo_v1.json", default=None)
            novo = atualizar_protocolo(anterior, payload)
            storage.put_json("shadow/platt_prospectivo_v1.json", novo)
        except Exception:
            logging.exception("PLATT_SHADOW | falhou atualização isolada (sem alterar produção)")
        report = executar_experimento(payload, config)
        storage.guardar_relatorio(report)
    finally:
        _run_lock.release()


@app.get("/health")
def health():
    return {
        "ok": True,
        "lab_version": LAB_VERSION,
        "storage": "s3" if config.s3_configurado else "local",
        "mlflow": bool(config.mlflow_tracking_uri),
    }


@app.post("/ingest")
def ingest(
    payload: dict[str, Any],
    background_tasks: BackgroundTasks,
    authorization: str | None = Header(default=None),
):
    _auth(authorization)
    try:
        validar_payload(payload)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    caminho = storage.guardar_dataset(payload)
    background_tasks.add_task(_executar_e_guardar, payload)
    return {
        "accepted": True,
        "records": int(payload.get("records_count") or 0),
        "sha256": str(payload.get("records_sha256") or ""),
        "dataset_object": caminho,
        "analysis": "scheduled",
        "production_unchanged": True,
    }


@app.post("/run")
def run_latest(
    background_tasks: BackgroundTasks,
    authorization: str | None = Header(default=None),
):
    _auth(authorization)
    payload = storage.get_json("datasets/latest.json")
    if not payload:
        raise HTTPException(status_code=404, detail="Ainda não existe dataset.")
    background_tasks.add_task(_executar_e_guardar, payload)
    return {"accepted": True, "analysis": "scheduled"}


@app.post("/pb1/evaluate")
async def pb1_evaluate(request: Request, authorization: str | None = Header(default=None)):
    """Dormant, bounded pilot endpoint, separate from /ingest and /run."""
    _auth(authorization)
    if os.getenv("PB1_TRANSPORT_ENABLED")!="1":
        raise HTTPException(status_code=503,detail="PB1 inactive")
    from datetime import date
    from pathlib import Path
    from .pb_transport import decode,MAX_ENVELOPE
    from .pb_service import execute,ClaimRejected
    python=os.getenv("PB1_WORKER_PYTHON") or ""
    archive=os.getenv("PB1_ARCHIVE_PATH") or ""
    try:
        start=date.fromisoformat(os.getenv("PB1_START") or "")
        end=date.fromisoformat(os.getenv("PB1_END") or "")
        # Explicit paths and window; no accidental activation using /tmp.
        if not Path(python).is_absolute() or not Path(archive).is_absolute() or not Path(archive).parent.is_dir():
            raise ValueError("configuration")
    except (ValueError,TypeError):
        raise HTTPException(status_code=503,detail="PB1 unconfigured") from None
    if request.headers.get("content-type","").split(";")[0].strip().lower()!="application/json":
        raise HTTPException(status_code=415,detail="PB1 requires JSON")
    raw=bytearray()
    async for chunk in request.stream():
        if len(raw)+len(chunk)>MAX_ENVELOPE:
            raise HTTPException(status_code=413,detail="PB1 payload too large")
        raw.extend(chunk)
    try:
        packet=decode(bytes(raw),MAX_ENVELOPE)
    except (ValueError,TypeError):
        raise HTTPException(status_code=422,detail="PB1 invalid JSON") from None

    def process():
        # Never fit concurrently with the normal Lab experiment.
        if not _run_lock.acquire(blocking=False):
            raise HTTPException(status_code=409,detail="Lab busy")
        try:
            return execute(packet,archive,python,start,end)
        except ClaimRejected:
            raise HTTPException(status_code=409,detail="PB1 claim rejected") from None
        except (ValueError,TypeError,KeyError,OverflowError,AttributeError):
            raise HTTPException(status_code=422,detail="PB1 invalid or unsupported packet") from None
        except Exception:
            logging.warning("PB1 | isolated execution unavailable")
            raise HTTPException(status_code=503,detail="PB1 worker unavailable") from None
        finally:
            _run_lock.release()

    return await run_in_threadpool(process)


@app.get("/status")
def status(authorization: str | None = Header(default=None)):
    _auth(authorization)
    payload = storage.get_json("datasets/latest.json", default={}) or {}
    report = storage.get_json("reports/latest.json", default=None)
    try:
        platt = resumo_protocolo(
            storage.get_json("shadow/platt_prospectivo_v1.json", default=None)
        )
    except Exception:
        logging.exception("PLATT_SHADOW | estado não consultável")
        platt = {"estado": "INDISPONÍVEL"}
    return {
        "lab_version": LAB_VERSION,
        "dataset": {
            "records": int(payload.get("records_count") or 0),
            "sha256": str(payload.get("records_sha256") or ""),
            "generated_at": payload.get("generated_at"),
        },
        "report": report,
        "platt_prospectivo": platt,
        "analysis_running": _run_lock.locked(),
    }


if __name__ == "__main__":
    port = int(os.getenv("PORT") or "8000")
    uvicorn.run(app, host="0.0.0.0", port=port)
