"""The rule engine: evaluate the live ruleset against an event's facts.

Rule Language 1.1:

    "The ruleset in force for an event is the one from SESSION_START or from
     the latest RULES_UPDATE before it."

Evaluation order (Problem Statement 10.2, step 4, and Rule Language 1.2):

  * rules are tried in priority order (lower first, ties by id);
  * the first rule whose condition is true decides;
  * a rule with `stop: true` ends the evaluation -- no later rule is evaluated;
  * a rule with `stop: false` keeps going, but the *first* matching rule still
    supplies the decision, and further matching rules are added to
    `matched_rules`.

Wait -- re-reading Rule Language 1.3 and Problem Statement 10.2: a stop rule
that matches ends the pipeline; a non-stop rule that matches sets the
decision but "keep checking the rest".  What does a later matching rule do then?

Problem Statement 8.2 says `matched_rules` is "Rule ids in evaluation order".
Rule Language 1.7 says a rule whose outcome says "keep checking the rest"
means the evaluation continues.  The natural reading, and the one the Night 0
practice night confirms: the *first* matching rule decides the decision; later
matching rules are also recorded in `matched_rules`; the evaluation ends at
the first rule that matches AND says to stop.

Rule Language 1.8's Night 0 example makes this concrete: in R-2, R-ATO-03
holds and says "keep checking the rest", and the expected answer is
`matched_rules: ["R-ATO-03"]` with decision HOLD -- R-ATO-02 did not match
there.  If both had matched, both would be listed.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping

from .conditions import collect_facts, evaluate
from .compiler import CompiledRuleset


@dataclass
class RuleOutcome:
    """The result of evaluating the live ruleset against one event."""

    decision: str
    reason: str
    matched_rules: list[str] = field(default_factory=list)
    freeze: bool = False
    facts: dict[str, Any] = field(default_factory=dict)


def evaluate_ruleset(
    ruleset: CompiledRuleset, facts: Mapping[str, Any]
) -> RuleOutcome:
    """Evaluate the ruleset and return the outcome.

    `facts` is the fact map built from the keywords the enabled rules read.
    """
    matched: list[str] = []
    decision: str | None = None
    reason: str | None = None
    freeze = False

    for rule in ruleset.rules:
        if not evaluate(rule.when, facts):
            continue

        matched.append(rule.id)

        if decision is None:
            # The first matching rule decides.
            decision = rule.then["decision"]
            reason = rule.then["reason"]
            freeze = bool(rule.then.get("freeze", False))

        if rule.stop:
            # "If this rule matches, no later rule is evaluated."
            break

    if decision is None:
        # No rule matched: the ruleset's default applies.
        decision = ruleset.default_decision
        reason = ruleset.default_reason

    return RuleOutcome(
        decision=decision,
        reason=reason,
        matched_rules=matched,
        freeze=freeze,
    )


def facts_read_by(ruleset: CompiledRuleset) -> set[str]:
    """Every fact keyword the enabled rules read (disabled rules read none)."""
    names: set[str] = set()
    for rule in ruleset.rules:
        names |= collect_facts(rule.when)
    return names
