<p align="center">
  <img src="docs/banner.svg" alt="SENTINEL: missing detections are not evidence of safety" width="100%">
</p>

<p align="center">
  <a href="https://sentinel-drone-analyst.vercel.app"><img alt="Live demo" src="https://img.shields.io/badge/LIVE%20DEMO-open%20the%20dashboard-14b8a6?style=for-the-badge"></a>
  <a href="https://docs.google.com/document/d/1Gu-wMCwgdW3m60zYuQ3MM7jyh4ezwbSGSJNYrySnMFs/edit?usp=sharing"><img alt="Technical report" src="https://img.shields.io/badge/TECHNICAL%20REPORT-read-0ea5e9?style=for-the-badge"></a>
</p>

<p align="center">
  <img alt="Python" src="https://img.shields.io/badge/python-3.12-3776ab?logo=python&logoColor=white">
  <img alt="FastAPI" src="https://img.shields.io/badge/FastAPI-backend-009688?logo=fastapi&logoColor=white">
  <img alt="React" src="https://img.shields.io/badge/React%20%2B%20Vite-dashboard-61dafb?logo=react&logoColor=black">
  <img alt="Benchmark" src="https://img.shields.io/badge/benchmark-seeded%20%26%20reproducible-14b8a6">
  <img alt="Tests" src="https://img.shields.io/badge/pytest-3%20passing-22c55e">
</p>

---

A drone that is pointed at the main gate has told you nothing about the garage.

Most AI security demos forget that. They run a model on every frame, fire an alert for everything it sees, and read silence as safety. At one dock that is annoying. At 200 docks it buries the operator in noise and hides the blind spots that matter most.

**SENTINEL** is the layer that sits between raw detections and a human. It turns frames into events, remembers what it has seen, and refuses to call a zone clear unless the camera was actually looking at it.

<table align="center">
  <tr>
    <td align="center"><h2>89%</h2>fewer alerts than<br>alerting on every detection</td>
    <td align="center"><h2>0.87</h2>precision<br>(stateless baseline: 0.10)</td>
    <td align="center"><h2>0.99</h2>incident recall<br>kept while the noise dropped</td>
    <td align="center"><h2>1.15</h2>alerts per real incident<br>(stateless baseline: 10.4)</td>
  </tr>
</table>

<p align="center"><sub>Mean of 20 simulated 24-hour days, 10% random detection dropout. The data is synthetic, so read this as behaviour under known conditions, not real-world accuracy. Details and caveats below.</sub></p>

---

## The idea in one picture

A camera on a drone sees a footprint, not the whole property. At any minute some zones are in view and some are not. If a person walks through a zone the camera cannot see, a normal pipeline detects nothing and reports nothing. That silence looks exactly like safety.

<p align="center">
  <img src="docs/coverage_timeline.png" alt="Coverage timeline: three zones, with a hidden person in a NOT_OBSERVED window" width="92%">
</p>

SENTINEL gives every zone, at every frame, one of three explicit states:

| State | Meaning |
| :--- | :--- |
| `OBSERVED_ACTIVITY` | The zone was in view and something was detected. |
| `OBSERVED_CLEAR` | The zone was in view and nothing was there. Only now is "clear" a real claim. |
| `NOT_OBSERVED` | The zone was out of view. SENTINEL says "unknown", not "safe". |

The state comes from a deterministic geometric model: the camera footprint (position, heading, gimbal, field of view) intersected with the property zones.

---

## What it does differently

**1. Events, not frames.** A person who stands at the gate for six minutes is one incident, not six alerts. A truck that returns two hours later is one pattern. SENTINEL merges consecutive sightings into a track with a start, an end and a dwell time, and remembers vehicles across the whole night.

**2. Blind spots are first-class.** Coverage is stored as data. Ask the agent about a zone it could not see and it tells you so, instead of inventing a clean bill of health.

**3. Four kinds of alert, kept apart.** Security, safety, drone operational and data integrity. A low battery or a GPS fault is not an intruder, and an operator who sees them mixed together learns to ignore both.

**4. Answers that cite their evidence.** The Q&A panel retrieves from the indexed frames and returns the frame IDs it used. If the index has nothing, it says "no matching events". It does not guess.

---

## Proof: a 24-hour benchmark

Eight hand-built frames show the logic runs. They do not show it holds up, so I built a harder test: 1,440 frames (one per minute) across 20 random seeds, with 10% of detections randomly dropped.

Every day plants 3 after-hours loitering incidents and 3 repeat-vehicle incidents, plus the things that break naive systems: staff lingering at the gate in daytime, passers-by, one-off deliveries, two different blue Ford F150s that look identical to the system, and two windows where a real person is present in a zone the camera cannot see.

Three approaches see exactly the same input. The baseline is not a straw man: it is a per-zone cooldown plus an after-hours filter, swept from 5 to 60 minutes.

<p align="center">
  <img src="docs/alert_noise.png" alt="Security alerts per night for each approach" width="92%">
</p>

Every cooldown setting trades recall for quiet. A long cooldown is quiet but starts swallowing real incidents. A short one keeps recall but fires more than twice as many alerts as SENTINEL. SENTINEL sits above and to the left of the whole curve:

<p align="center">
  <img src="backend/recall_vs_alerts.png" alt="Recall against security alerts: cooldown curve versus SENTINEL" width="80%">
</p>

| Approach | Alerts / night | Precision | Recall | Alerts per real incident | Mean alert delay |
| :--- | :---: | :---: | :---: | :---: | :---: |
| Alert on every detection | 61.6 | 0.10 | 0.99 | 10.4 | 0.1 min |
| Cooldown, 5 min | 15.6 | 0.38 | 0.98 | 2.65 | 0.1 min |
| Cooldown, 10 min | 13.6 | 0.42 | 0.95 | 2.40 | 0.1 min |
| Cooldown, 60 min | 10.3 | 0.43 | 0.73 | 2.35 | 0.2 min |
| **SENTINEL** | **6.85** | **0.87** | **0.99** | **1.15** | 1.3 min |

### What it costs, and where it fails

I would rather you hear this from me.

- **It is slower.** A loitering alert needs three minutes of dwell, so it arrives about 2.5 minutes after the behaviour starts. The baselines alert almost instantly and are wrong far more often.
- **It merges lookalike vehicles.** Matching is on colour, make and type, with no plate reading. The two identical F150s get merged into one false repeat alert in 18 of 20 days, and that merge is every false positive SENTINEL raises. License-plate reading is the obvious fix.
- **The coverage result is a capability, not an accuracy score.** The baselines have no concept of coverage, so they silently treat blind windows as clear. SENTINEL flags them. That is a difference in what the systems know, not a measured win in detection.

### I audited my own benchmark

My first version made SENTINEL look worse than it was. It showed 20% of repeat vehicles missed and alerts arriving 87 minutes late. Instead of guessing, I wrote a diagnostic for every miss. Nine of twelve misses were my generator labelling daytime second visits as incidents that my own after-hours rule ignores by design. The baselines were also being credited for alerts that fired before a repeat had even happened, and my coverage metric was hardcoded. I fixed all three and the numbers above come from the corrected version. The full story is in the report.

---

## Try it in 60 seconds

Open the **[live dashboard](https://sentinel-drone-analyst.vercel.app)**. Everything is labelled `SIMULATED TELEMETRY`, and it runs a deterministic 8-frame overnight scenario (`F001` to `F008`).

1. **Switch the alert mode** between A, B and C on the same input: 10 alerts, then 7, then 5. Mode C's five split into 2 security, 2 operational and 1 data integrity.
2. **Open the coverage inspector at `F006`.** `main_gate` is `OBSERVED_CLEAR` at 81% overlap. `garage` and `rear_perimeter` are `NOT_OBSERVED` at 0%.
3. **Ask:** *Was there a motorcycle near the garage?* It reports zero detections and lists the frames where the garage was out of view, so it does not claim the zone was clear.
4. **Ask:** *Did the same vehicle enter twice, or were there two different vehicles?* It separates the repeat blue F150 (`F004`, `F005`, `F007`) from the white delivery pickup (`F008`) and notes that without plate reading the match is attribute-based.

---

## How it works

```mermaid
flowchart LR
  A["Telemetry<br/>position, heading, battery, wind"] --> C
  B["Frame detections<br/>objects, zones, timestamps"] --> C
  C{{"Tier 1: deterministic engine<br/>tracking, dwell, repeat visits, coverage"}} -->|rule fires| D["Tier 2: deeper check<br/>simulated in this prototype"]
  C --> E[("SQLite index<br/>frames, tracks, alerts, coverage")]
  D --> E
  E --> F["Dashboard"]
  E --> G["Grounded Q&A<br/>answers cite frame IDs"]
```

Tier 1 is cheap and runs on everything. Tier 2 is only meant to run when a rule fires, which is the point: a model call per alert instead of a model call per frame. Telemetry is a real input, not a label stuck onto video: it feeds its own rules and the coverage model.

### Built for a fleet of docks

Docked drones run unattended, so the value is in the filter, not the feed. State is small and local to one dock (open tracks, repeat-visit memory, coverage log), which means the system partitions cleanly by dock. The prototype uses SQLite behind a narrow boundary so the store and ingestion can later become Postgres and a stream such as Redis Streams without touching the reasoning logic.

A linear projection from the per-dock benchmark, assuming each dock behaves like the simulated site (real fleets will not):

| Docks | Alert on every detection | Best-recall cooldown (5 min) | SENTINEL |
| :---: | :---: | :---: | :---: |
| 1 | 62 | 16 | 7 |
| 20 | 1,232 | 311 | 137 |
| 200 | 12,320 | 3,110 | 1,370 |

Security alerts per night. At 200 docks that is roughly 1,700 fewer alerts a night than even a tuned cooldown.

---

<details>
<summary><b>Honest scope</b></summary>

- Telemetry, detections and frame captions are simulated, not a live video stream. The second tier is simulated too, so I have not measured real model latency or cost.
- Vehicle matching uses colour, make and type. There is no plate reading.
- The Q&A is rule-based routing over the indexed records. It cannot invent events, but it can misroute an oddly phrased question.
- The dwell time, the 180-minute repeat window and the telemetry thresholds are choices I made, not tuned values. For example, 3.8 m of GPS drift is within normal GPS noise, so a real rule needs a smarter threshold.
- I planted one lookalike pair and two blind windows a night. They show a behaviour, and I would not quote them as rates.
- On Vercel the SQLite file lives in `/tmp` and is rebuilt from the seeded scenario on each cold start.

</details>

<details>
<summary><b>Run it yourself</b></summary>

The benchmark needs only Python 3 (I used 3.12). Matplotlib is optional and draws the chart. It is seeded, so you should see the same table.

```bash
cd backend
python eval_scale.py        # 24h x 20-seed benchmark, writes the JSON, CSV and chart
pytest -v                   # 3 automated tests, run on an isolated temporary SQLite database
```

The app:

```bash
# backend
cd backend
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8000

# frontend (second terminal)
cd frontend
npm install
npm run dev
```

Open http://localhost:5173. Locally the frontend calls the backend on port 8000. On Vercel it uses same-origin `/api/*` routes, so no keys or CORS setup are needed.

</details>

<details>
<summary><b>Project layout</b></summary>

```text
sentinel-drone-analyst/
├── api/index.py                  serverless Python entrypoint
├── backend/
│   ├── app/                      FastAPI routes, alert engine, Q&A tools, SQLite store
│   ├── tests/                    pytest suite (alert categories, F006 coverage, blind-spot Q&A)
│   ├── eval_scale.py             24h x 20-seed benchmark
│   ├── eval_scale_results.json   full benchmark output
│   ├── eval_scale_summary.csv    summary table
│   └── recall_vs_alerts.png      recall vs alerts figure
├── frontend/src/App.tsx          React + Vite dashboard
├── docs/                         README figures
└── vercel.json                   routes /api/* to the backend, everything else to the frontend
```

</details>

<p align="center"><sub>Built by <b>Niyati</b> for the FlytBase Agentic AI Engineer assignment.</sub></p>
