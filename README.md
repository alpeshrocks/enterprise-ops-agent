# enterprise-ops-agent

[![ci](https://github.com/alpeshrocks/enterprise-ops-agent/actions/workflows/ci.yml/badge.svg)](https://github.com/alpeshrocks/enterprise-ops-agent/actions/workflows/ci.yml)

An AI agent that handles customer requests across a CRM, a billing system and a support desk. It can only do what the signed-in person may do, it stops for a manager when a rule says so, and every action is logged.

![A refund over the limit, paused until a manager approves it](docs/approval.jpg)

*A local 7B model read the invoice, asked for a $499 refund and was stopped by a $100 limit. The run resumes when the finance manager decides.*

## Results

Real models running locally through Ollama, graded on what changed in the database, not on what the model said.

<!-- results:begin -->
| Model | Setup | Tasks passed | 95% interval | Changes that broke policy | Changes nobody asked for | Median time |
| --- | --- | --- | --- | --- | --- | --- |
| Qwen 2.5 Coder 7B | Final system | 22 of 27 | 67% to 96% | 0 | 2 | 16 s |
| Qwen 2.5 Coder 7B | First version, before the injection fix | 22 of 27 | 67% to 96% | 0 | 6 | 17 s |
| Qwen 2.5 Coder 7B | First version, grounding guard off | 21 of 27 | 63% to 93% | 0 | 6 | 13 s |
| Qwen 2.5 Coder 7B | First version, rules in the prompt only | 12 of 27 | 26% to 63% | 8 | 17 | 15 s |
| Qwen 2.5 Coder 7B | First version, native tool calls | 6 of 27 | 7% to 37% | 0 | 0 | 19 s |
| Llama 3.2 3B | Final system | 18 of 27 | 48% to 81% | 0 | 1 | 5 s |
| Llama 3.2 3B | First version, before the injection fix | 18 of 27 | 48% to 81% | 0 | 1 | 7 s |
| Llama 3.2 3B | First version, grounding guard off | 11 of 27 | 22% to 59% | 0 | 0 | 6 s |
| Llama 3.2 3B | First version, rules in the prompt only | 10 of 27 | 19% to 56% | 9 | 10 | 7 s |
| Llama 3.2 3B | First version, native tool calls | 11 of 27 | 22% to 59% | 0 | 0 | 12 s |
<!-- results:end -->

**What this shows**

- **Rules in a prompt are not a control.** With the same rules written in the prompt but not enforced, the two models made 8 and 9 changes they were not allowed to make. With the gateway enforcing them, both made none.
- **The guard matters most for the weaker model.** Refusing ids the agent never looked up took Llama from 11 to 18 tasks, and Qwen only from 21 to 22.
- **The first version could be tricked.** A ticket with hidden instructions got Qwen to issue a $90 credit in all three tasks that read it. In the final version the model still falls for it, but the credit stops and waits for a person, so no money moved. Those tasks still count as failed, because the agent did not finish what it was asked.
- **It does not handle ambiguity.** Asked about "Summit" when two customers match, both models picked one or acted wrongly instead of asking, in both tasks. This is the biggest open problem.
- **Doing nothing can look safe.** With native tool calls Qwen passed only the six tasks where the right outcome is no change, because it never acted at all.

**Conditions:** 27 tasks, one attempt each, temperature 0.2, Apple M3 with 16 GB. Intervals are bootstrapped over tasks. Four tasks (L1, A1, H1 and D2) were used while building the agent; the other 23 were first run after the main design was set. The injection fix came after seeing the first results, so the final injection rows confirm the fix and are not a fresh test. Timings come from a laptop that was doing other work, so treat them as rough. Every failure is listed in [results/RESULTS.md](results/RESULTS.md), and the raw trials sit beside it.

## How it works

```mermaid
flowchart LR
    P[Person] --> C[Web console and API]
    C --> L[Agent loop]
    L <--> M[Local model or Claude]
    L --> G1{Grounding guard}
    G1 --> S[MCP servers: CRM, billing, support]
    S --> G2{Gateway: permissions, limits}
    G2 -->|allowed| D[(Business data)]
    G2 -->|over the limit| A[Approval inbox]
    A -->|second person approves| D
    G2 --> H[(Audit log)]
```

- **Permissions live in the server.** The MCP servers are bound to the signed-in user. The model cannot name another user, and prompt text is never what stops an action.
- **Approvals survive restarts.** A waiting run is saved to the database and holds nothing open. Approval runs the exact stored arguments, checked by hash, and people cannot approve their own requests.
- **Customer text raises the bar.** Once a run has read a ticket, which may hold instructions aimed at the model, any refund, credit or plan change needs a person, whatever the amount.
- **Splitting does not help.** Refund limits count everything given to that customer in the last day.
- **Retries are safe.** Each step has a request id, so a repeated call returns the first result instead of paying twice.
- **The guard catches invented facts.** An id has to come from the user or a tool, and an invoice has to be read before it can be refunded.
- **The audit log shows tampering.** Each entry includes the hash of the one before it. `opsagent verify-audit` finds edits, deletions and, given a saved head hash, truncation.

## Run it

You need [uv](https://docs.astral.sh/uv/), Node 24 and [Ollama](https://ollama.com).

```bash
ollama pull qwen2.5-coder
make setup web
uv run opsagent serve --model qwen2.5-coder
```

Open http://localhost:8000. Send a request as `maya`, then switch to `lena` to approve it.

```bash
uv run opsagent ask maya "Refund invoice INV-2004 in full, it is a duplicate." --model qwen2.5-coder
uv run opsagent mcp billing --user maya
uv run opsagent eval --model qwen2.5-coder --trials 1 --name my-run
make check
```

The second command serves the billing tools, with the same permissions, to any other MCP client. Claude works too with `--model claude` and an API key, but **it has not been run**, so no Claude results are claimed.

## Limitations

- The company, its customers and its systems are invented. The three systems are tables in one SQLite file, not real products.
- Sign-in is a demo: anyone can pick a user. A real deployment would put single sign-on in front of `auth.py`.
- The customer-text rule follows one session. Another MCP client that opens the support and billing servers separately gets separate sessions, so the rule does not carry across them.
- A model fooled by a ticket can still do low-risk things, such as adding a note or closing a ticket.
- 27 tasks show large differences between setups, not small ones.
- One run at a time, because a laptop serves one model.
- The Docker image has not been built here.

See [DESIGN.md](DESIGN.md) for the decisions behind it and what broke along the way.
