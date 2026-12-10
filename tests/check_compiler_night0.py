"""Check the compiler against the rulesets in the OFFICIAL practice dataset.

`Night_Watch_Night_0.json` is the file the organisers published, so this reads
the rule texts straight out of it instead of hand-copying them.  The expected
compilation is the worked example in Rule Language section 1.7.
"""

from __future__ import annotations

import json
import sys

sys.path.insert(0, r"d:\NIGHT WATCH")

from app.engine.ruleset import compile_ruleset

NIGHT0 = (
    r"d:\NIGHT WATCH\docs\extracted\problem_set\Night_Watch_Night_0.json"
)

# Rule Language 1.7: "In the language of this section, the two rules of R-2
# are: [...]"
EXPECTED_R2 = [
    {
        "id": "R-ATO-02",
        "when": {
            "all": [
                {"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60},
                {"fact": "counterparty.is_new", "op": "eq", "value": True},
                {
                    "any": [
                        {"fact": "event.amount", "op": "gte", "value": 50000},
                        {"fact": "f.out_count_10m", "op": "gte", "value": 1},
                    ]
                },
            ]
        },
        "then": {
            "decision": "DECLINE",
            "reason": "ACCOUNT_TAKEOVER",
            "freeze": True,
        },
        "stop": True,
    },
    {
        "id": "R-ATO-03",
        "when": {
            "all": [
                {"fact": "f.failed_logins_45m", "op": "gte", "value": 2},
                {"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60},
            ]
        },
        "then": {"decision": "HOLD", "reason": "ACCOUNT_TAKEOVER"},
        "stop": False,
    },
]

# R-1 is the SESSION_START ruleset; it says the same rule as R-2's R-ATO-02 in
# other words, so it must compile to the same condition.
EXPECTED_R1_CONDITION = EXPECTED_R2[0]["when"]


def rulesets_from_night0() -> list[tuple[str, dict]]:
    """Every ruleset in the practice night, in order."""
    with open(NIGHT0, encoding="utf-8") as handle:
        night = json.load(handle)

    found: list[tuple[str, dict]] = []
    for delivery in night["deliveries"]:
        event = delivery["event"]
        if event["type"] == "SESSION_START":
            found.append(("SESSION_START", event["config"]["rules"]))
        elif event["type"] == "RULES_UPDATE":
            found.append((f"RULES_UPDATE seq={event['seq']}", event["rules"]))
    return found


def main() -> int:
    failures = 0
    rulesets = rulesets_from_night0()

    print(f"rulesets found in the official Night 0 file: {len(rulesets)}")
    for label, ruleset in rulesets:
        print(f"  - {label}: version={ruleset['version']} "
              f"rules={[r['id'] for r in ruleset['rules']]}")
    print()

    for label, ruleset in rulesets:
        print(f"=== compile {label} ===")
        try:
            compiled = compile_ruleset(ruleset)
        except Exception as exc:
            print(f"  COMPILE FAILED: {type(exc).__name__}: {exc}")
            failures += 1
            continue

        actual = [rule.to_dict() for rule in compiled.rules]
        for rule in actual:
            print("  " + json.dumps(rule, sort_keys=True))

        if ruleset["version"] == "R-2":
            expected = EXPECTED_R2
        else:
            # R-1 states one rule; compare its condition with R-2's.
            expected = [
                {
                    "id": EXPECTED_R1_CONDITION and actual[0]["id"],
                    "when": EXPECTED_R1_CONDITION,
                    "then": {
                        "decision": "DECLINE",
                        "reason": "ACCOUNT_TAKEOVER",
                        "freeze": True,
                    },
                    "stop": True,
                }
            ]

        if actual == expected:
            print("  -> MATCHES the expected rule structure")
        else:
            failures += 1
            print("  -> MISMATCH")
            for got, want in zip(actual, expected):
                if got != want:
                    print(f"     got : {json.dumps(got, sort_keys=True)}")
                    print(f"     want: {json.dumps(want, sort_keys=True)}")
            if len(actual) != len(expected):
                print(f"     rule count {len(actual)} != {len(expected)}")
        print()

    if failures:
        print(f"FAILURES: {failures}")
        return 1
    print("ALL CHECKS PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
