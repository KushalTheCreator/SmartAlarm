"""WakeAlert evaluation harness -- pass@1 and pass^k.

Run from the project root:

    python eval/harness.py            # 13 cases x 3 runs
    python eval/harness.py --k 5      # 5 runs per case

Definitions used here:
  pass@1  = passed runs / total runs. "If I ask once, how often is it right?"
  pass^k  = cases where ALL k runs passed / total cases. "If I ask k times,
            how often is it right EVERY time?" This is the number that matters
            for an agent people rely on: one wrong wake-up time is a missed
            class, however good the average looks.

No API keys needed: every run uses the seeded fake-tool world in cases.py.
"""
from __future__ import annotations

import argparse
import importlib
import json
import sys
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MODE = "rules"            # set by --mode; read by the two runners
sys.path.insert(0, str(ROOT))

import llm                # noqa: E402
import route              # noqa: E402
import tools              # noqa: E402
from eval.cases import CASES, INTAKE_CASES, FakeGeo, FakeWorld   # noqa: E402

OUT = ROOT / "eval" / "results"


def build_trip(spec: dict):
    """Build the Trip, pinned to a fixed 'now' so runs are comparable."""
    now = datetime.now().replace(second=0, microsecond=0)
    if spec["arrive"] == "PAST":
        trip = route.build_trip(spec["origin"], spec["destination"], "09:00",
                                spec["prep"], spec["bedtime"], spec["min_sleep"], now)
        trip.arrive_by = now - timedelta(hours=2)     # deliberately in the past
        return trip
    return route.build_trip(spec["origin"], spec["destination"], spec["arrive"],
                            spec["prep"], spec["bedtime"], spec["min_sleep"], now)


def run_once(case: dict, run_index: int) -> dict:
    """One run of one case against a freshly seeded fake world."""
    importlib.reload(tools)          # restore the real functions before patching
    importlib.reload(route)
    seed = abs(hash(case["id"])) % 10_000 + run_index
    FakeWorld(seed=seed, **case["world"]).install()

    trip = build_trip(case["trip"])
    state, trace = route.run(trip, verbose=False, mode=MODE)

    results = {}
    for check in case["checks"]:
        try:
            results[check.__name__] = bool(check(state, trace))
        except Exception as exc:                      # a crashing check is a failure
            results[check.__name__] = False
            results[check.__name__ + "__error"] = f"{type(exc).__name__}: {exc}"
    passed = all(v for k, v in results.items() if not k.endswith("__error"))
    return {"run": run_index, "passed": passed, "checks": results,
            "verdict": state.critic_verdict,
            "sequence": [t["selected_action"] for t in trace],
            "steps": len(trace), "tool_calls": len(tools.CALL_LOG),
            "question": state.question}


def run_intake_once(case: dict, run_index: int) -> dict:
    """One scripted conversation against the Intake agent."""
    importlib.reload(tools)
    importlib.reload(route)
    import intake
    importlib.reload(intake)
    FakeGeo(**case["geo"]).install()

    bot = intake.IntakeAgent(now=datetime.now().replace(hour=21, minute=0,
                                                        second=0, microsecond=0),
                             mode=MODE)
    transcript = [bot.greet()]
    for line in case["script"]:
        if bot.state.done:
            break
        transcript.append(f"USER: {line}")
        transcript.append(bot.step(line))

    results = {}
    for check in case["checks"]:
        try:
            results[check.__name__] = bool(check(bot.state, transcript))
        except Exception as exc:
            results[check.__name__] = False
            results[check.__name__ + "__error"] = f"{type(exc).__name__}: {exc}"
    passed = all(v for k, v in results.items() if not k.endswith("__error"))
    return {"run": run_index, "passed": passed, "checks": results,
            "verdict": "handoff" if bot.state.trip else "no-handoff",
            "sequence": [t["selected_action"] for t in bot.state.trace],
            "steps": len(bot.state.trace), "tool_calls": len(tools.CALL_LOG),
            "question": transcript[-1][:160] if transcript else None}


def main() -> None:
    ap = argparse.ArgumentParser(description="WakeAlert eval: pass@1 and pass^k")
    ap.add_argument("--k", type=int, default=3, help="runs per case (>=3)")
    ap.add_argument("--mode", choices=["rules", "llm"], default="rules",
                    help="which policy to evaluate")
    args = ap.parse_args()
    k = max(1, args.k)

    global MODE
    MODE = args.mode
    if MODE == "llm":
        if not llm.available():
            print(f"Ollama is not answering at {llm.HOST}. Start it with "
                  "`ollama serve`, or run with --mode rules.")
            sys.exit(2)
        print(f"Evaluating the LLM policy: {llm.MODEL} at {llm.HOST}\n")

    OUT.mkdir(parents=True, exist_ok=True)
    report = []
    total_runs = total_passed = 0
    cases_all_pass = 0

    for case in CASES + INTAKE_CASES:
        runner = run_intake_once if "script" in case else run_once
        runs = [runner(case, i) for i in range(k)]
        n_pass = sum(r["passed"] for r in runs)
        total_runs += k
        total_passed += n_pass
        all_pass = n_pass == k
        cases_all_pass += all_pass
        failed_checks = sorted({name for r in runs for name, ok in r["checks"].items()
                                if ok is False and not name.endswith("__error")})
        report.append({"id": case["id"], "adversarial": case["adversarial"],
                       "desc": case["desc"], "k": k, "passed_runs": n_pass,
                       "pass_at_1": n_pass / k, "pass_pow_k": all_pass,
                       "failed_checks": failed_checks, "runs": runs})
        mark = "PASS^k" if all_pass else f"{n_pass}/{k}"
        kind = "intake" if "script" in case else "route"
        print(f"{case['id']:<28} {mark:<8} {kind:<7} "
              f"{'ADVERSARIAL' if case['adversarial'] else ''}")

    pass_at_1 = total_passed / total_runs
    n_cases = len(CASES) + len(INTAKE_CASES)
    pass_pow_k = cases_all_pass / n_cases
    print(f"\npass@1  = {pass_at_1:.2%}  ({total_passed}/{total_runs} runs)")
    print(f"pass^{k}  = {pass_pow_k:.2%}  ({cases_all_pass}/{n_cases} cases "
          f"passed all {k} runs)")

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    (OUT / f"results_{MODE}_{stamp}.json").write_text(
        json.dumps({"k": k, "mode": MODE,
                    "model": llm.MODEL if MODE == "llm" else None,
                    "pass_at_1": pass_at_1, "pass_pow_k": pass_pow_k,
                    "cases": report}, indent=2, default=str), encoding="utf-8")

    md = [f"# WakeAlert evaluation -- {stamp}", "",
          f"Policy mode: **{MODE}**"
          + (f" (model `{llm.MODEL}`)" if MODE == "llm" else "") + "", "",
          f"{n_cases} cases x {k} runs = {total_runs} runs, "
          f"all against the seeded fake-tool worlds in `eval/cases.py` "
          "(no API key needed to reproduce).", "",
          "| Metric | Value | Meaning |", "|---|---|---|",
          f"| pass@1 | **{pass_at_1:.1%}** | share of individual runs that passed |",
          f"| pass^{k} | **{pass_pow_k:.1%}** | share of cases that passed all {k} runs |",
          "", "## Per case", "",
          "| Case | Adversarial | Passed | pass@1 | pass^k | Failing checks |",
          "|---|---|---|---|---|---|"]
    for r in report:
        md.append(f"| `{r['id']}` | {'yes' if r['adversarial'] else ''} | "
                  f"{r['passed_runs']}/{k} | {r['pass_at_1']:.0%} | "
                  f"{'yes' if r['pass_pow_k'] else 'NO'} | "
                  f"{', '.join(r['failed_checks']) or '-'} |")
    md += ["", "## What each case tests", ""]
    for r in report:
        md.append(f"- **{r['id']}** — {r['desc']}")
    md += ["", "## Action sequences observed (run 0)", ""]
    for r in report:
        md.append(f"- `{r['id']}`: {' -> '.join(r['runs'][0]['sequence'])}")
    (OUT / f"results_{MODE}_{stamp}.md").write_text("\n".join(md), encoding="utf-8")
    print(f"\nSaved eval/results/results_{MODE}_{stamp}.md and .json")


if __name__ == "__main__":
    main()
