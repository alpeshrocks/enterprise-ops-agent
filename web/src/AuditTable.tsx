import type { AuditLog } from "./api";
import { argsText, clock, toolName } from "./format";

export function AuditTable({ log }: { log: AuditLog | null }) {
  if (!log) return <p className="page quiet">Loading the audit log</p>;
  return (
    <section className="page" aria-label="Audit log">
      <p className={log.broken_at === null ? "intact" : "problem"}>
        {log.broken_at === null
          ? `Every entry matches its hash. ${log.entries.length} shown.`
          : `The log was altered at entry ${log.broken_at}.`}
      </p>
      <div className="scroll">
        <table>
          <thead>
            <tr><th>#</th><th>Time</th><th>Person</th><th>Event</th><th>Action</th><th>Details</th><th>Hash</th></tr>
          </thead>
          <tbody>
            {log.entries.map((e) => (
              <tr key={e.seq}>
                <td>{e.seq}</td><td>{clock(e.ts)}</td><td>{e.actor}</td>
                <td><span className={`state ${e.event}`}>{e.event.replace("_", " ")}</span></td>
                <td>{toolName(e.tool)}</td><td>{argsText(e.detail.arguments)}</td>
                <td><code>{e.hash.slice(0, 10)}</code></td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}
