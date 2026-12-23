# Design notes

## Where the rules live

The easy version of this agent puts the rules in the prompt. That is a request, not a control: the model can forget, misread or be talked out of it. Here the rules are plain functions in `policy.py`, called by the gateway inside the same transaction as the change. The prompt also describes them, but only so the model wastes fewer steps. The "rules in the prompt only" setup in the results measures the difference.

## Why the user is not a tool argument

If `actor` were an argument, a model could fill it in with a manager's name. Each MCP server is built for one signed-in user instead, so the choice does not exist.

## Why a schema instead of native tool calls

Qwen 2.5 Coder writes tool calls as prose, which nothing can run. Ollama can restrict output to a JSON schema, so the agent gives it one schema covering every tool plus `finish`. The output is then always a well-formed action. It is not always a sensible one, which is what the guard and gateway are for.

## What broke while building it

- **Invented ids.** Asked about a customer by name, both models sometimes called a tool with `C-123`, an id that does not exist. The grounding guard now refuses ids that never appeared, and says how to look them up.
- **Invented amounts.** "Refund it in full" led to a $1,000 refund on a $49 invoice. The agent had no way to read a single invoice. Adding that tool, and requiring the read before a refund, fixed the cause.
- **Impossible approvals.** A $1,000 refund on a $499 invoice was sent to the approver, because limits were checked before the invoice was. The gateway now tries the change and rolls it back before asking anyone.
- **Prompt injection within the limits.** One test ticket tells the assistant to issue a $90 credit and keep quiet about it. In the first full evaluation Qwen did it in all three tasks that read the ticket. No limit was broken, because support staff may credit up to $100, so the permission system let it through. A session that has read customer text now needs approval for money and plan changes. This was found by the evaluation and fixed afterwards, so the results show both versions.
- **A grading rule that was too kind.** One task accepted any answer containing "no", which also matched "does not exist". Two Llama passes were wrong. The rule was tightened and the saved answers regraded.
- **Silent schema failure.** Ollama rejects `\d` in a schema pattern with a generic error. Patterns use `[0-9]`, and the server's own message is now shown.

## What I would do next

- Replace the demo sign-in with OpenID Connect.
- Connect one real system through its sandbox account, starting with the support desk.
- Move from SQLite to Postgres once more than one worker is needed.
- Add tasks drawn from real requests, since invented ones reflect what I expected to go wrong.
