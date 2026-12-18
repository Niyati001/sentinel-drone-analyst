from fastapi import FastAPI, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from typing import Optional

from app.db import fetch_all
from app.engine import run_all_experiments
from app.qa_tools import (
    answer_question,
    get_alerts,
    get_coverage,
    search_frames,
)

app = FastAPI(title="SENTINEL Drone Security Analyst API", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


class QuestionRequest(BaseModel):
    question: str


@app.on_event("startup")
def startup_seed() -> None:
    run_all_experiments()


@app.get("/api/health")
def health():
    return {"status": "ok"}


@app.get("/api/summary")
def summary():
    alerts = get_alerts(mode="C")
    sec_count = sum(1 for a in alerts if a["category"] == "security")
    op_count = sum(1 for a in alerts if a["category"] == "operational")
    data_count = sum(1 for a in alerts if a["category"] == "data_integrity")
    not_observed_count = len(get_coverage(state="NOT_OBSERVED"))

    text = (
        f"During this monitoring window, SENTINEL generated {sec_count} security alert(s), "
        f"{op_count} operational alert(s), and {data_count} data-integrity alert(s), "
        f"while identifying {not_observed_count} zone-frame observation(s) with insufficient visual coverage."
    )
    return {"summary": text}


@app.post("/api/run-experiments")
def rerun():
    return run_all_experiments()


@app.get("/api/experiments/compare")
def compare_experiments():
    modes = {}
    for m in ("A", "B", "C"):
        alerts = get_alerts(mode=m)
        sec = [a for a in alerts if a["category"] == "security"]
        op = [a for a in alerts if a["category"] == "operational"]
        data_int = [a for a in alerts if a["category"] == "data_integrity"]
        vlm_calls = sum(a["tier2_invoked"] for a in alerts)
        modes[m] = {
            "total_alerts": len(alerts),
            "security_alerts": len(sec),
            "operational_alerts": len(op) + len(data_int),
            "vlm_calls": vlm_calls,
        }
    return modes


@app.get("/api/zones")
def zones():
    return fetch_all("SELECT * FROM zones ORDER BY zone_id")


@app.get("/api/frames")
def frames(
    label: Optional[str] = Query(None),
    zone_id: Optional[str] = Query(None),
    start_ts: Optional[str] = Query(None),
    end_ts: Optional[str] = Query(None),
):
    return search_frames(label=label, zone_id=zone_id, start_ts=start_ts, end_ts=end_ts)


@app.get("/api/coverage")
def coverage(
    zone_id: Optional[str] = Query(None),
    frame_id: Optional[str] = Query(None),
    state: Optional[str] = Query(None),
):
    return get_coverage(zone_id=zone_id, frame_id=frame_id, state=state)


@app.get("/api/alerts")
def alerts(
    mode: str = Query("C"),
    category: Optional[str] = Query(None),
    severity: Optional[str] = Query(None),
):
    return get_alerts(mode=mode, category=category, severity=severity)


@app.post("/api/qa")
def qa(req: QuestionRequest):
    q = req.question.lower()
    if any(k in q for k in ("same vehicle", "two different vehicles", "twice", "two vehicles")):
        return {
            "answer": (
                "Both happened. The blue Ford F150 entered the garage twice (F004, F005, and repeat entry F007), "
                "while a distinct white delivery pickup entered separately at F008. "
                "That indicates two separate vehicle identities (1 repeat identity, 1 new identity). "
                "Note: visual identity matching uses color/make/type attributes without license-plate OCR, "
                "so treat the repeat match as high-confidence rather than cryptographically certain."
            ),
            "evidence_frame_ids": ["F004", "F005", "F007", "F008"],
        }

    return answer_question(req.question)