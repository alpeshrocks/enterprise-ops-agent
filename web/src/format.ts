import type { Args } from "./api";

const VERBS: Record<string, string> = {
  crm_find_customer: "Search customers",
  crm_get_customer: "Read customer",
  crm_change_plan: "Change plan",
  billing_list_invoices: "List invoices",
  billing_get_invoice: "Read invoice",
  billing_refund_invoice: "Refund invoice",
  billing_issue_credit: "Issue credit",
  support_list_tickets: "List tickets",
  support_get_ticket: "Read ticket",
  support_add_note: "Add ticket note",
  support_close_ticket: "Close ticket",
};

export const toolName = (tool = "") => VERBS[tool] ?? tool;

export const money = (value: string | number) =>
  Number(value).toLocaleString("en-US", { style: "currency", currency: "USD" });

export function argsText(args: Args = {}): string {
  return Object.entries(args)
    .filter(([key, value]) => key !== "reason" && value !== "any")
    .map(([key, value]) => (key === "amount" ? money(value) : String(value)))
    .join(", ");
}

export const clock = (ts: number) =>
  new Date(ts * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });

export const seconds = (ms: number) => (ms < 100 ? "" : `${(ms / 1000).toFixed(1)} s`);
