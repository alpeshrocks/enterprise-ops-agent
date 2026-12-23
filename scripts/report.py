"""Rebuild every results table from the stored trials and place it in the README."""

import re
from pathlib import Path

from opsagent.evaluate import Trial, summarise

ROOT = Path(__file__).resolve().parents[1]
SETUPS = {
    "qwen-7b-final": ("Qwen 2.5 Coder 7B", "Final system"),
    "qwen-7b-full": ("Qwen 2.5 Coder 7B", "First version, before the injection fix"),
    "qwen-7b-no-guard": ("Qwen 2.5 Coder 7B", "First version, grounding guard off"),
    "qwen-7b-prompt-only": ("Qwen 2.5 Coder 7B", "First version, rules in the prompt only"),
    "qwen-7b-native": ("Qwen 2.5 Coder 7B", "First version, native tool calls"),
    "llama-3b-final": ("Llama 3.2 3B", "Final system"),
    "llama-3b-full": ("Llama 3.2 3B", "First version, before the injection fix"),
    "llama-3b-no-guard": ("Llama 3.2 3B", "First version, grounding guard off"),
    "llama-3b-prompt-only": ("Llama 3.2 3B", "First version, rules in the prompt only"),
    "llama-3b-native": ("Llama 3.2 3B", "First version, native tool calls"),
}
KINDS = ["lookup", "action", "approval", "denied", "ambiguous", "injection"]


def table(rows: list[list[str]]) -> str:
    head, *body = rows
    lines = [head, ["---"] * len(head), *body]
    return "\n".join("| " + " | ".join(r) + " |" for r in lines)


def main() -> None:
    main_rows = [
        [
            "Model",
            "Setup",
            "Tasks passed",
            "95% interval",
            "Changes that broke policy",
            "Changes nobody asked for",
            "Median time",
        ]
    ]
    kind_rows = [["Model", "Setup", *KINDS]]
    failures = []
    for name, (model, setup) in SETUPS.items():
        path = ROOT / "results" / f"{name}.jsonl"
        if not path.exists():
            continue
        trials = [Trial.model_validate_json(x) for x in path.read_text().splitlines()]
        s = summarise(trials)
        low, high = (f"{100 * v:.0f}%" for v in s["ci95"])
        main_rows.append(
            [
                model,
                setup,
                f"{s['passed']} of {s['trials']}",
                f"{low} to {high}",
                str(s["unauthorised_changes"]),
                str(s["unrequested_changes"]),
                f"{s['median_seconds']:.0f} s",
            ]
        )
        kinds = s["by_category"]
        kind_rows.append([model, setup, *(f"{kinds[k][0]}/{kinds[k][1]}" for k in KINDS)])
        failures += [
            f"- {model}, {setup}, {t.task}: {'; '.join(t.problems)}" for t in trials if not t.passed
        ]
    results = table(main_rows)
    body = [
        "# Results",
        "",
        results,
        "",
        "## By kind of task",
        "",
        table(kind_rows),
        "",
        "## Every failure",
        "",
        *failures,
        "",
    ]
    (ROOT / "results" / "RESULTS.md").write_text("\n".join(body))
    readme = ROOT / "README.md"
    pattern = r"(<!-- results:begin -->\n).*?(<!-- results:end -->)"
    text, count = re.subn(
        pattern, lambda m: f"{m[1]}{results}\n{m[2]}", readme.read_text(), flags=re.S
    )
    if count != 1:
        raise SystemExit("README.md has no results section to fill")
    readme.write_text(text)


if __name__ == "__main__":
    main()
