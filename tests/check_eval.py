import sys
sys.path.insert(0, r"d:\NIGHT WATCH")
import app.main, app.orchestrator, app.pipeline, app.validation
from app.engine.ruleset import compile_ruleset
from app.engine.evaluator import evaluate_ruleset, facts_read_by
import json

# R-2 from the official dataset
night = json.load(open(r"d:\NIGHT WATCH\docs\extracted\problem_set\Night_Watch_Night_0.json", encoding="utf-8"))
rs = None
for d in night["deliveries"]:
    e = d["event"]
    if e["type"] == "RULES_UPDATE":
        rs = e["rules"]
compiled = compile_ruleset(rs)
print("rules:", [r.id for r in compiled.rules])
print("facts read:", sorted(facts_read_by(compiled)))

# The Night 0 seq-6 event facts: expected per the official expected body
facts = {
    "f.mins_since_sim_swap": 15,
    "counterparty.is_new": True,
    "f.out_count_10m": 0,
    "f.failed_logins_45m": 2,
}
out = evaluate_ruleset(compiled, facts)
print("decision:", out.decision, "| reasons:", out.reason, "| matched:", out.matched_rules, "| freeze:", out.freeze)
assert out.decision == "HOLD", out.decision
assert out.matched_rules == ["R-ATO-03"], out.matched_rules
print("OK: Night 0 seq-6 evaluates to HOLD by R-ATO-03")

# R-ATO-02 must NOT match (amount 15000 < 50000, out_count 0)
facts2 = dict(facts); facts2["event.amount"] = 15000
out2 = evaluate_ruleset(compiled, facts2)
print("with amount 15000 ->", out2.decision, out2.matched_rules)
assert out2.matched_rules == ["R-ATO-03"], out2.matched_rules
print("OK: R-ATO-02 correctly does not match")
