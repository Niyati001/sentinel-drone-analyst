import { useEffect, useState } from "react";

const API = import.meta.env.VITE_API_URL || "http://127.0.0.1:8000";

type ExpStats = {
  total_alerts: number;
  security_alerts: number;
  operational_alerts: number;
  vlm_calls: number;
};

type Alert = {
  alert_id: string;
  timestamp: string;
  category: string;
  severity: string;
  rule_id: string;
  zone_id: string | null;
  message: string;
  recommendation: string | null;
  confidence: number;
  evidence_frame_ids: string[];
  tier2_invoked: number;
};

type Coverage = {
  frame_id: string;
  timestamp: string;
  zone_id: string;
  coverage_ratio: number;
  state: "OBSERVED_CLEAR" | "OBSERVED_ACTIVITY" | "NOT_OBSERVED";
  confidence: number;
};

type FrameRow = {
  frame_id: string;
  timestamp: string;
  caption: string;
  matching_detections: { label: string; attributes: string; zone_id: string; confidence: number }[];
};

const STATE_COLORS: Record<string, string> = {
  OBSERVED_ACTIVITY: "#f59e0b",
  OBSERVED_CLEAR: "#10b981",
  NOT_OBSERVED: "#ef4444",
};

const CAT_COLORS: Record<string, string> = {
  security: "#ef4444",
  safety: "#f97316",
  operational: "#3b82f6",
  data_integrity: "#a855f7",
};

export default function App() {
  const [summary, setSummary] = useState("");
  const [compare, setCompare] = useState<Record<string, ExpStats>>({});
  const [alerts, setAlerts] = useState<Alert[]>([]);
  const [catFilter, setCatFilter] = useState("all");
  const [selectedFrame, setSelectedFrame] = useState("F006");
  const [coverage, setCoverage] = useState<Coverage[]>([]);
  const [frames, setFrames] = useState<FrameRow[]>([]);
  const [labelFilter, setLabelFilter] = useState("");
  const [zoneFilter, setZoneFilter] = useState("");
  const [question, setQuestion] = useState("");
  const [qaHistory, setQaHistory] = useState<{ q: string; a: string; evidence: string[] }[]>([]);
  const [error, setError] = useState("");

  useEffect(() => {
    Promise.all([
      fetch(`${API}/api/summary`).then((r) => r.json()),
      fetch(`${API}/api/experiments/compare`).then((r) => r.json()),
      fetch(`${API}/api/alerts?mode=C`).then((r) => r.json()),
      fetch(`${API}/api/frames`).then((r) => r.json()),
    ])
      .then(([s, c, a, f]) => {
        setSummary(s.summary);
        setCompare(c);
        setAlerts(a);
        setFrames(f);
      })
      .catch(() => setError("Cannot reach backend at http://127.0.0.1:8000 — is uvicorn running?"));
  }, []);

  useEffect(() => {
    fetch(`${API}/api/coverage?frame_id=${selectedFrame}`)
      .then((r) => r.json())
      .then(setCoverage)
      .catch(() => {});
  }, [selectedFrame]);

  const searchFrames = () => {
    const params = new URLSearchParams();
    if (labelFilter) params.set("label", labelFilter);
    if (zoneFilter) params.set("zone_id", zoneFilter);
    fetch(`${API}/api/frames?${params.toString()}`)
      .then((r) => r.json())
      .then(setFrames);
  };

  const ask = async (qText?: string) => {
    const query = (qText ?? question).trim();
    if (!query) return;
    const res = await fetch(`${API}/api/qa`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ question: query }),
    });
    const data = await res.json();
    setQaHistory((prev) => [{ q: query, a: data.answer, evidence: data.evidence_frame_ids || [] }, ...prev]);
    if (!qText) setQuestion("");
  };

  const inspectFrame = (frameId: string) => {
    setSelectedFrame(frameId);
    window.scrollTo({ top: 0, behavior: "smooth" });
  };

  const filteredAlerts = catFilter === "all" ? alerts : alerts.filter((a) => a.category === catFilter);

  return (
    <div style={{ minHeight: "100vh", background: "#0b1120", color: "#e2e8f0", fontFamily: "system-ui, sans-serif", padding: "24px" }}>
      <div style={{ maxWidth: 1200, margin: "0 auto", display: "flex", flexDirection: "column", gap: 20 }}>
        <header style={{ display: "flex", justifyContent: "space-between", alignItems: "center", borderBottom: "1px solid #1e293b", paddingBottom: 14 }}>
          <div>
            <h1 style={{ margin: 0, fontSize: 26, letterSpacing: 1 }}>SENTINEL</h1>
            <p style={{ margin: "4px 0 0", color: "#94a3b8", fontSize: 13 }}>
              Coverage-Aware Drone Security Analyst · Missing detections ≠ evidence of safety
            </p>
          </div>
          <span style={{ background: "#064e3b", color: "#6ee7b7", padding: "4px 10px", borderRadius: 999, fontSize: 12, fontWeight: 600 }}>
            ● SIMULATED TELEMETRY
          </span>
        </header>

        {error && <div style={{ background: "#450a0a", border: "1px solid #dc2626", padding: 12, borderRadius: 8 }}>{error}</div>}

        <section style={{ background: "#111827", border: "1px solid #1e293b", borderRadius: 10, padding: 16 }}>
          <div style={{ fontSize: 11, textTransform: "uppercase", color: "#38bdf8", fontWeight: 700, marginBottom: 6 }}>
            Session Summary
          </div>
          <div style={{ fontSize: 15, lineHeight: 1.5 }}>{summary || "Loading summary..."}</div>
        </section>

        <section style={{ display: "grid", gridTemplateColumns: "repeat(3, 1fr)", gap: 14 }}>
          {(["A", "B", "C"] as const).map((m) => {
            const labels: Record<string, string> = {
              A: "Mode A · Stateless Baseline",
              B: "Mode B · Cooldown Baseline",
              C: "Mode C · SENTINEL (Ours)",
            };
            const stats = compare[m];
            const isC = m === "C";
            return (
              <div
                key={m}
                style={{
                  background: isC ? "#0f2942" : "#111827",
                  border: isC ? "1px solid #38bdf8" : "1px solid #1e293b",
                  borderRadius: 10,
                  padding: 16,
                }}
              >
                <div style={{ fontSize: 13, fontWeight: 700, color: isC ? "#38bdf8" : "#cbd5e1", marginBottom: 10 }}>
                  {labels[m]}
                </div>
                {stats ? (
                  <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 8, fontSize: 13 }}>
                    <div><span style={{ color: "#94a3b8" }}>Total Alerts:</span> <strong>{stats.total_alerts}</strong></div>
                    <div><span style={{ color: "#94a3b8" }}>Security:</span> <strong>{stats.security_alerts}</strong></div>
                    <div><span style={{ color: "#94a3b8" }}>Op/Data:</span> <strong>{stats.operational_alerts}</strong></div>
                    <div><span style={{ color: "#94a3b8" }}>VLM Calls:</span> <strong>{stats.vlm_calls}</strong></div>
                  </div>
                ) : (
                  <span style={{ color: "#64748b", fontSize: 12 }}>Loading...</span>
                )}
              </div>
            );
          })}
        </section>

        <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 16 }}>
          <section style={{ background: "#111827", border: "1px solid #1e293b", borderRadius: 10, padding: 16 }}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 12 }}>
              <h2 style={{ margin: 0, fontSize: 16 }}>Zone Coverage State</h2>
              <select
                id="frame-select"
                name="frame-select"
                value={selectedFrame}
                onChange={(e) => setSelectedFrame(e.target.value)}
                style={{ background: "#1e293b", color: "#f8fafc", border: "1px solid #334155", borderRadius: 6, padding: "4px 8px" }}
              >
                {["F001", "F002", "F003", "F004", "F005", "F006", "F007", "F008"].map((id) => (
                  <option key={id} value={id}>{id}</option>
                ))}
              </select>
            </div>
            <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
              {coverage.map((c) => (
                <div
                  key={c.zone_id}
                  style={{
                    display: "flex",
                    justifyContent: "space-between",
                    alignItems: "center",
                    background: "#0b1120",
                    border: `1px solid ${STATE_COLORS[c.state]}`,
                    borderRadius: 8,
                    padding: "10px 12px",
                    gap: 10,
                  }}
                >
                  <div>
                    <div style={{ fontWeight: 600, fontSize: 14 }}>{c.zone_id}</div>
                    <div style={{ fontSize: 12, color: "#94a3b8", marginTop: 2 }}>
                      Overlap: <strong>{(c.coverage_ratio * 100).toFixed(0)}%</strong> ·{" "}
                      Coverage conf: <strong>{c.coverage_ratio.toFixed(2)}</strong> ·{" "}
                      Detection conf:{" "}
                      <strong>
                        {c.state === "OBSERVED_ACTIVITY" ? c.confidence.toFixed(2) : "N/A (no object detected)"}
                      </strong>
                    </div>
                  </div>
                  <span style={{ color: STATE_COLORS[c.state], fontWeight: 700, fontSize: 12, whiteSpace: "nowrap" }}>
                    {c.state}
                  </span>
                </div>
              ))}
            </div>
          </section>

          <section style={{ background: "#111827", border: "1px solid #1e293b", borderRadius: 10, padding: 16, display: "flex", flexDirection: "column", gap: 10 }}>
            <h2 style={{ margin: 0, fontSize: 16 }}>Grounded Analyst Q&A</h2>
            <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
              {[
                "Was there a motorcycle near the garage?",
                "Did the same vehicle enter twice, or were there two different vehicles?",
                "Show all truck events",
                "Which zones were not covered?",
                "Which alert needs attention first?",
              ].map((preset) => (
                <button
                  key={preset}
                  onClick={() => ask(preset)}
                  style={{ background: "#1e293b", color: "#cbd5e1", border: "1px solid #334155", borderRadius: 999, padding: "4px 10px", fontSize: 11, cursor: "pointer" }}
                >
                  {preset}
                </button>
              ))}
            </div>
            <div style={{ display: "flex", gap: 8 }}>
              <input
                id="qa-input"
                name="qa-input"
                value={question}
                onChange={(e) => setQuestion(e.target.value)}
                onKeyDown={(e) => e.key === "Enter" && ask()}
                placeholder="Ask about frames, zones, alerts..."
                style={{ flex: 1, background: "#0b1120", color: "#f8fafc", border: "1px solid #334155", borderRadius: 6, padding: "8px 10px" }}
              />
              <button
                onClick={() => ask()}
                style={{ background: "#0284c7", color: "#fff", border: "none", borderRadius: 6, padding: "8px 14px", fontWeight: 600, cursor: "pointer" }}
              >
                Ask
              </button>
            </div>
            <div style={{ maxHeight: 190, overflowY: "auto", display: "flex", flexDirection: "column", gap: 8 }}>
              {qaHistory.map((item, idx) => (
                <div key={idx} style={{ background: "#0b1120", border: "1px solid #1e293b", borderRadius: 6, padding: 10, fontSize: 13 }}>
                  <div style={{ color: "#38bdf8", fontWeight: 600, marginBottom: 4 }}>Q: {item.q}</div>
                  <div>{item.a}</div>
                  {item.evidence.length > 0 && (
                    <div style={{ marginTop: 6, display: "flex", gap: 6, flexWrap: "wrap", alignItems: "center" }}>
                      <span style={{ fontSize: 11, color: "#94a3b8" }}>Evidence:</span>
                      {item.evidence.map((fid) => (
                        <button
                          key={fid}
                          onClick={() => inspectFrame(fid)}
                          style={{
                            background: "#1e293b",
                            color: "#38bdf8",
                            border: "1px solid #334155",
                            borderRadius: 4,
                            padding: "2px 6px",
                            fontSize: 11,
                            cursor: "pointer",
                          }}
                        >
                          {fid}
                        </button>
                      ))}
                    </div>
                  )}
                </div>
              ))}
            </div>
          </section>
        </div>

        <section style={{ background: "#111827", border: "1px solid #1e293b", borderRadius: 10, padding: 16 }}>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 12 }}>
            <h2 style={{ margin: 0, fontSize: 16 }}>Mode C Alerts ({filteredAlerts.length})</h2>
            <div style={{ display: "flex", gap: 6 }}>
              {["all", "security", "operational", "data_integrity"].map((cat) => (
                <button
                  key={cat}
                  onClick={() => setCatFilter(cat)}
                  style={{
                    background: catFilter === cat ? "#0284c7" : "#1e293b",
                    color: "#fff",
                    border: "none",
                    borderRadius: 6,
                    padding: "4px 10px",
                    fontSize: 12,
                    cursor: "pointer",
                  }}
                >
                  {cat}
                </button>
              ))}
            </div>
          </div>
          <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
            {filteredAlerts.map((a) => (
              <div key={a.alert_id} style={{ background: "#0b1120", borderLeft: `4px solid ${CAT_COLORS[a.category] || "#64748b"}`, borderRadius: 6, padding: 12 }}>
                <div style={{ display: "flex", justifyContent: "space-between", fontSize: 12, marginBottom: 4 }}>
                  <span style={{ fontWeight: 700, color: CAT_COLORS[a.category] || "#e2e8f0" }}>
                    {a.category.toUpperCase()} · {a.rule_id} · {a.severity.toUpperCase()}
                  </span>
                  <span style={{ color: "#94a3b8" }}>{a.timestamp}</span>
                </div>
                <div style={{ fontSize: 14 }}>{a.message}</div>
                {a.recommendation && <div style={{ fontSize: 12, color: "#94a3b8", marginTop: 4 }}>Action: {a.recommendation}</div>}
                <div style={{ fontSize: 11, color: "#64748b", marginTop: 6, display: "flex", gap: 6, flexWrap: "wrap", alignItems: "center" }}>
                  <span>Evidence:</span>
                  {a.evidence_frame_ids.map((fid) => (
                    <button
                      key={fid}
                      onClick={() => inspectFrame(fid)}
                      style={{
                        background: "#1e293b",
                        color: "#38bdf8",
                        border: "1px solid #334155",
                        borderRadius: 4,
                        padding: "1px 6px",
                        fontSize: 11,
                        cursor: "pointer",
                      }}
                    >
                      {fid}
                    </button>
                  ))}
                  <span style={{ marginLeft: 4 }}>· Conf: {a.confidence.toFixed(2)}</span>
                </div>
              </div>
            ))}
          </div>
        </section>

        <section style={{ background: "#111827", border: "1px solid #1e293b", borderRadius: 10, padding: 16 }}>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 12, flexWrap: "wrap", gap: 8 }}>
            <h2 style={{ margin: 0, fontSize: 16 }}>Indexed Frames ({frames.length})</h2>
            <div style={{ display: "flex", gap: 8 }}>
              <input
                id="label-filter"
                name="label-filter"
                value={labelFilter}
                onChange={(e) => setLabelFilter(e.target.value)}
                placeholder="label (e.g. truck)"
                style={{ background: "#0b1120", color: "#f8fafc", border: "1px solid #334155", borderRadius: 6, padding: "4px 8px", fontSize: 12 }}
              />
              <input
                id="zone-filter"
                name="zone-filter"
                value={zoneFilter}
                onChange={(e) => setZoneFilter(e.target.value)}
                placeholder="zone (e.g. garage)"
                style={{ background: "#0b1120", color: "#f8fafc", border: "1px solid #334155", borderRadius: 6, padding: "4px 8px", fontSize: 12 }}
              />
              <button
                onClick={searchFrames}
                style={{ background: "#0284c7", color: "#fff", border: "none", borderRadius: 6, padding: "4px 12px", fontSize: 12, cursor: "pointer" }}
              >
                Filter
              </button>
            </div>
          </div>
          <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(260px, 1fr))", gap: 10 }}>
            {frames.map((f) => (
              <div
                key={f.frame_id}
                onClick={() => inspectFrame(f.frame_id)}
                style={{
                  background: selectedFrame === f.frame_id ? "#0f2942" : "#0b1120",
                  border: selectedFrame === f.frame_id ? "1px solid #38bdf8" : "1px solid #1e293b",
                  borderRadius: 8,
                  padding: 10,
                  fontSize: 13,
                  cursor: "pointer",
                }}
              >
                <div style={{ display: "flex", justifyContent: "space-between", fontWeight: 700, color: "#38bdf8", marginBottom: 4 }}>
                  <span>{f.frame_id}</span>
                  <span style={{ color: "#94a3b8", fontWeight: 400, fontSize: 11 }}>{f.timestamp.split("T")[1]}</span>
                </div>
                <div style={{ fontSize: 12, color: "#cbd5e1" }}>{f.caption}</div>
              </div>
            ))}
          </div>
        </section>
      </div>
    </div>
  );
}