export type Status = "running" | "waiting" | "completed" | "failed";
export type User = { id: string; title: string };
export type Args = Record<string, string | number>;
export type RunSummary = {
  id: string; ts: number; actor: string; request: string; model: string; status: Status; step: number;
};
export type RunEvent = {
  seq: number;
  kind: "model" | "tool" | "approval" | "error";
  latency_ms: number;
  data: {
    tool?: string; arguments?: Args; status?: string; message?: string;
    data?: Record<string, unknown>; input_tokens?: number; output_tokens?: number;
  };
};
export type Run = RunSummary & { answer: string; pending_approval: string | null; events: RunEvent[] };
export type Approval = {
  id: string; ts: number; actor: string; tool: string; reason: string; customer: string;
  status: "pending" | "approved" | "rejected"; decided_by: string | null; arguments: Args; can_decide: boolean;
};
export type AuditEntry = {
  seq: number; ts: number; actor: string; event: string; tool: string; hash: string;
  detail: { arguments: Args };
};
export type AuditLog = { broken_at: number | null; entries: AuditEntry[] };

export class ApiError extends Error {
  constructor(readonly status: number, message: string) {
    super(message);
  }
}

export async function call<T>(path: string, token?: string, body?: unknown): Promise<T> {
  const response = await fetch(`/api${path}`, {
    method: body === undefined ? "GET" : "POST",
    headers: {
      ...(token ? { authorization: `Bearer ${token}` } : {}),
      ...(body === undefined ? {} : { "content-type": "application/json" }),
    },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!response.ok) {
    const problem = await response.json().catch(() => null);
    const detail = typeof problem?.detail === "string" ? problem.detail : "The request failed.";
    throw new ApiError(response.status, detail);
  }
  return response.json() as Promise<T>;
}
