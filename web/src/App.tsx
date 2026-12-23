import { useCallback, useEffect, useState } from "react";
import { ApiError, call } from "./api";
import type { Approval, AuditLog, Run, RunSummary, User } from "./api";
import { Approvals } from "./Approvals";
import { AuditTable } from "./AuditTable";
import { clock } from "./format";
import { RunView } from "./RunView";

const LABEL = { running: "Working", waiting: "Needs approval", completed: "Done", failed: "Failed" };
const EXAMPLES = [
  "Refund invoice INV-2004 in full, it is a duplicate.",
  "Refund invoice INV-2002 in full, the customer was charged twice.",
  "Read ticket T-305 and tell me what the customer needs.",
];

export function App() {
  const [users, setUsers] = useState<User[]>([]);
  const [session, setSession] = useState<{ user: string; token: string } | null>(null);
  const [runs, setRuns] = useState<RunSummary[]>([]);
  const [approvals, setApprovals] = useState<Approval[]>([]);
  const [selected, setSelected] = useState<string | null>(null);
  const [run, setRun] = useState<Run | null>(null);
  const [audit, setAudit] = useState<AuditLog | null>(null);
  const [view, setView] = useState<"runs" | "audit">("runs");
  const [text, setText] = useState("");
  const [problem, setProblem] = useState("");

  const report = useCallback((error: unknown) => {
    setProblem(error instanceof ApiError ? error.message : "The server cannot be reached.");
  }, []);

  const signIn = useCallback(
    async (user: string) => {
      try {
        const { token } = await call<{ token: string }>("/session", undefined, { user });
        setSession({ user, token });
        setSelected(null);
        setRun(null);
        setAudit(null);
        setView("runs");
        setProblem("");
      } catch (error) {
        report(error);
      }
    },
    [report],
  );

  useEffect(() => {
    call<User[]>("/users").then(setUsers).then(() => signIn("maya")).catch(report);
  }, [signIn, report]);

  const token = session?.token;
  useEffect(() => {
    if (!token) return;
    let live = true;
    const refresh = async () => {
      try {
        const [nextRuns, nextApprovals, nextRun, nextAudit] = await Promise.all([
          call<RunSummary[]>("/runs", token),
          call<Approval[]>("/approvals", token),
          selected ? call<Run>(`/runs/${selected}`, token) : null,
          view === "audit" ? call<AuditLog>("/audit", token) : null,
        ]);
        if (!live) return;
        setRuns(nextRuns);
        setApprovals(nextApprovals);
        setRun(nextRun);
        if (nextAudit) setAudit(nextAudit);
      } catch (error) {
        if (live) report(error);
      }
    };
    void refresh();
    const timer = setInterval(refresh, 1200);
    return () => {
      live = false;
      clearInterval(timer);
    };
  }, [token, selected, view, report]);

  const send = async () => {
    if (!token || text.trim().length < 3) return;
    try {
      const { id } = await call<{ id: string }>("/runs", token, { request: text.trim() });
      setText("");
      setSelected(id);
      setView("runs");
      setProblem("");
    } catch (error) {
      report(error);
    }
  };

  const decide = async (id: string, approve: boolean) => {
    try {
      await call(`/approvals/${id}`, token, { approve });
      setApprovals(await call<Approval[]>("/approvals", token));
      setProblem("");
    } catch (error) {
      report(error);
    }
  };

  const canAudit = session && ["lena", "ravi", "sam"].includes(session.user);
  return (
    <>
      <header>
        <h1>Operations agent</h1>
        <nav aria-label="Views">
          <button aria-current={view === "runs"} onClick={() => setView("runs")}>Requests</button>
          {canAudit && (
            <button aria-current={view === "audit"} onClick={() => setView("audit")}>Audit log</button>
          )}
        </nav>
        <label className="who">
          Signed in as
          <select value={session?.user ?? ""} onChange={(e) => void signIn(e.target.value)}>
            {users.map((u) => (
              <option key={u.id} value={u.id}>{u.id}: {u.title}</option>
            ))}
          </select>
        </label>
      </header>
      {problem && <p className="problem" role="alert">{problem}</p>}
      {view === "audit" ? (
        <AuditTable log={audit} />
      ) : (
        <main>
          <section className="list" aria-label="Requests">
            <form onSubmit={(e) => { e.preventDefault(); void send(); }}>
              <label htmlFor="request">What do you need done?</label>
              <textarea
                id="request" rows={3} value={text} maxLength={2000}
                onChange={(e) => setText(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) void send();
                }}
              />
              <button className="primary" disabled={text.trim().length < 3}>Send request</button>
            </form>
            {runs.length === 0 && (
              <div className="examples">
                <p>Try one of these:</p>
                {EXAMPLES.map((example) => (
                  <button key={example} onClick={() => setText(example)}>{example}</button>
                ))}
              </div>
            )}
            <ul>
              {runs.map((r) => (
                <li key={r.id}>
                  <button aria-current={r.id === selected} onClick={() => setSelected(r.id)}>
                    <span className="request">{r.request}</span>
                    <span className={`state ${r.status}`}>{LABEL[r.status]}</span>
                    <span className="quiet">{r.actor}, {clock(r.ts)}</span>
                  </button>
                </li>
              ))}
            </ul>
          </section>
          <RunView run={run} />
          <Approvals items={approvals} onDecide={decide} />
        </main>
      )}
    </>
  );
}
