import type { Approval } from "./api";
import { argsText, toolName } from "./format";

type Props = { items: Approval[]; onDecide: (id: string, approve: boolean) => Promise<void> };

export function Approvals({ items, onDecide }: Props) {
  const pending = items.filter((a) => a.status === "pending");
  const decided = items.filter((a) => a.status !== "pending").slice(0, 8);
  return (
    <section className="approvals" aria-label="Approvals">
      <h2>Approvals</h2>
      {pending.length === 0 && <p className="quiet">Nothing is waiting.</p>}
      {pending.map((a) => (
        <article key={a.id}>
          <h3>{toolName(a.tool)}</h3>
          <p>{a.customer}: {argsText(a.arguments)}</p>
          {a.arguments.reason && <p>“{a.arguments.reason}”</p>}
          <p className="quiet">Asked by {a.actor}, {a.reason}</p>
          {a.can_decide ? (
            <div className="buttons">
              <button className="primary" onClick={() => void onDecide(a.id, true)}>Approve</button>
              <button onClick={() => void onDecide(a.id, false)}>Reject</button>
            </div>
          ) : (
            <p className="quiet">Someone else has to decide this.</p>
          )}
        </article>
      ))}
      {decided.length > 0 && (
        <ul>
          {decided.map((a) => (
            <li key={a.id}>
              {toolName(a.tool)}, {argsText(a.arguments)}
              <span className="quiet"> {a.status} by {a.decided_by}</span>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
