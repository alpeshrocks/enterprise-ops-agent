import type { Run, RunEvent } from "./api";
import { argsText, seconds, toolName } from "./format";

const RESULT: Record<string, string> = {
  ok: "Done", needs_approval: "Sent for approval", denied: "Not allowed", error: "Refused",
};

export function RunView({ run }: { run: Run | null }) {
  if (!run) {
    return (
      <section className="run empty" aria-label="Selected request">
        <p>Pick a request to see each step the agent took.</p>
      </section>
    );
  }
  const models = run.events.filter((e) => e.kind === "model");
  const tokens = models.reduce(
    (sum, e) => sum + (e.data.input_tokens ?? 0) + (e.data.output_tokens ?? 0), 0,
  );
  const time = run.events.reduce((sum, e) => sum + e.latency_ms, 0);
  return (
    <section className="run" aria-label="Selected request">
      <h2>{run.request}</h2>
      <p className="quiet">
        {run.model} · {models.length} model {models.length === 1 ? "call" : "calls"} · {tokens.toLocaleString()} tokens
        {time >= 100 && ` · ${seconds(time)}`}
      </p>
      <ol>
        {run.events.filter((e) => e.kind !== "model").map((e) => <Step key={e.seq} event={e} />)}
        {run.status === "running" && <li className="step working">Thinking about the next step</li>}
        {run.status === "waiting" && (
          <li className="step needs_approval">Paused until a manager decides</li>
        )}
      </ol>
      {run.answer && <p className={`answer ${run.status}`} role="status">{run.answer}</p>}
    </section>
  );
}

function Step({ event }: { event: RunEvent }) {
  const { data, kind } = event;
  if (kind === "error") return <li className="step error">{data.message}</li>;
  if (kind === "approval") {
    return (
      <li className={`step ${data.status}`}>
        <strong>{data.status === "ok" ? "Approved and carried out" : "Not carried out"}</strong>
        {data.message && <span className="note">{data.message}</span>}
      </li>
    );
  }
  const rows = data.data && Object.keys(data.data).length > 0;
  return (
    <li className={`step ${data.status}`}>
      <strong>{toolName(data.tool)}</strong> <span>{argsText(data.arguments)}</span>
      <span className="outcome">{RESULT[data.status ?? ""] ?? data.status}</span>
      {data.message && <span className="note">{data.message}</span>}
      {rows && (
        <details>
          <summary>Show result</summary>
          <pre>{JSON.stringify(data.data, null, 2)}</pre>
        </details>
      )}
    </li>
  );
}
