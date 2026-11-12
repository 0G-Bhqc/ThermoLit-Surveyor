"""
api.py — 最小 FastAPI 服务(可选依赖 server:pip install 'thermolit-surveyor[server]')。

  POST /survey      提交调研任务(后台线程执行)→ {job_id}
  GET  /jobs/{id}   查询任务状态与产物(报告/审计/假说/方案/指标)
  GET  /health      存活探针

启动:uvicorn thermolit.api:app --port 8000
"""
from __future__ import annotations

import asyncio
import os
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from typing import Any, Dict, Literal, Optional

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

try:
    from thermolit import __version__
except ImportError:  # pragma: no cover
    __version__ = "0.0.0"

_jobs: Dict[str, Dict[str, Any]] = {}
_jobs_lock = threading.Lock()
_max_running = int(os.getenv("THERMOLIT_MAX_RUNNING", "2"))
_max_queued = int(os.getenv("THERMOLIT_MAX_QUEUED", "8"))
_completed_ttl_seconds = int(os.getenv("THERMOLIT_JOB_TTL_SECONDS", "86400"))
_max_completed_jobs = int(os.getenv("THERMOLIT_MAX_COMPLETED_JOBS", "200"))
if _max_running < 1 or min(_max_queued, _completed_ttl_seconds, _max_completed_jobs) < 0:
    raise ValueError("任务容量、保留时间和保留数量配置无效")
_executor: Optional[ThreadPoolExecutor] = ThreadPoolExecutor(
    max_workers=_max_running, thread_name_prefix="thermolit")
_capacity = threading.BoundedSemaphore(_max_running + _max_queued)
_accepting = True


@asynccontextmanager
async def _lifespan(_app: FastAPI):
    global _executor, _accepting
    with _jobs_lock:
        if _executor is None:
            _executor = ThreadPoolExecutor(max_workers=_max_running, thread_name_prefix="thermolit")
        _accepting = True
    try:
        yield
    finally:
        with _jobs_lock:
            _accepting = False
            executor = _executor
            _executor = None
        if executor is not None:
            await asyncio.to_thread(executor.shutdown, wait=True)


app = FastAPI(title="ThermoLit-Surveyor", version=__version__,
              description="缺口驱动、物理约束的研究闭环智能体", lifespan=_lifespan)


def _prune_completed_jobs(now: float) -> None:
    """Called with _jobs_lock held. Running and queued jobs are never removed."""
    completed = sorted(
        ((job_id, job["_completed_at"]) for job_id, job in _jobs.items()
         if job.get("status") in ("done", "error") and "_completed_at" in job),
        key=lambda item: item[1],
    )
    expired = {job_id for job_id, finished in completed
               if now - finished >= _completed_ttl_seconds}
    remaining = [job_id for job_id, _ in completed if job_id not in expired]
    expired.update(remaining[:max(0, len(remaining) - _max_completed_jobs)])
    for job_id in expired:
        del _jobs[job_id]


class SurveyRequest(BaseModel):
    query: str = Field(min_length=3, description="初始检索查询")
    profile: Literal["thermoelectric"] = "thermoelectric"
    top_k: Optional[int] = Field(default=None, ge=1, le=20)
    followup: Optional[int] = Field(default=None, ge=0, le=8)
    check_dois: bool = True


def _run_job(job_id: str, req: SurveyRequest) -> None:
    try:
        from thermolit.graph import run_agent
        from thermolit.profiles import THERMOELECTRIC_PROFILE
        with _jobs_lock:
            _jobs[job_id]["status"] = "running"
        state = run_agent(req.query, profile=THERMOELECTRIC_PROFILE,
                          top_k=req.top_k, num_followup=req.followup,
                          check_dois=req.check_dois)
        result = {
            "status": "done",
            "material_system": state.get("material_system"),
            "report": state.get("deep_gap_report", ""),
            "audit_table_md": state.get("audit_table_md", ""),
            "hypotheses": state.get("hypotheses", []),
            "experiment_plan": state.get("experiment_plan", {}),
            "doi_check": state.get("doi_check", {}),
            "metrics": state.get("metrics", {}),
        }
    except Exception as e:  # 后台任务兜底:任何异常都落到 job 状态,不炸线程
        result = {"status": "error", "error": str(e)}
    with _jobs_lock:
        _jobs[job_id].update(result)
        _jobs[job_id]["_completed_at"] = time.monotonic()
        _prune_completed_jobs(time.monotonic())


def _run_with_capacity(job_id: str, req: SurveyRequest) -> None:
    try:
        _run_job(job_id, req)
    finally:
        _capacity.release()


@app.post("/survey")
def submit_survey(req: SurveyRequest) -> Dict[str, str]:
    with _jobs_lock:
        if not _accepting or _executor is None:
            raise HTTPException(status_code=503, detail="服务正在停止")
    if not _capacity.acquire(blocking=False):
        raise HTTPException(status_code=429, detail="任务队列已满", headers={"Retry-After": "30"})
    job_id = uuid.uuid4().hex[:12]
    try:
        with _jobs_lock:
            if not _accepting or _executor is None:
                raise HTTPException(status_code=503, detail="服务正在停止")
            _prune_completed_jobs(time.monotonic())
            _jobs[job_id] = {"status": "queued"}
            _executor.submit(_run_with_capacity, job_id, req)
    except Exception:
        with _jobs_lock:
            _jobs.pop(job_id, None)
        _capacity.release()
        raise
    return {"job_id": job_id, "status": "queued"}


@app.get("/jobs/{job_id}")
def job_status(job_id: str) -> Dict[str, Any]:
    with _jobs_lock:
        _prune_completed_jobs(time.monotonic())
        job = dict(_jobs[job_id]) if job_id in _jobs else None
    if job is None:
        raise HTTPException(status_code=404, detail="job not found")
    job.pop("_completed_at", None)
    return job


@app.get("/health")
def health() -> Dict[str, str]:
    return {"status": "ok", "version": __version__}
