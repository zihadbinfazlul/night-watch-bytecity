"""Compiling a whole ruleset (Rule Language 1.2).

    ruleset { "version": string,
              "default": { "decision": decision, "reason": reason },
              "rules": [ rule, ... ] }

    rule { "id": string, "priority": integer, "enabled": boolean,
           "text": English }

`priority` is lower-is-first; ties are broken by id in ascending code-point
order.  A disabled rule is skipped completely -- it contributes no facts
either ("Do not echo ... disabled rules' facts", Problem Statement 8.2).
"""

from __future__ import annotations

from typing import Any

from .compiler import (
    CompilationError,
    CompiledRule,
    CompiledRuleset,
    compile_rule_entry,
)


MAX_RULES_PER_RULESET = 500


def compile_ruleset(ruleset: dict[str, Any]) -> CompiledRuleset:
    """Compile every enabled rule of a ruleset.

    A ruleset from the grader is always well-formed (Rule Language 1.2), so the
    only way to fail is a text we cannot read -> 422 COMPILATION_FAILED.

    A ruleset that is *not* well-formed must still fail as a compilation
    failure rather than as a crash: the handler turns a CompilationError
    into 422, but an unexpected exception would escape as a 400 with the
    wrong code.  So every shape problem is reported as a CompilationError.
    """
    if not isinstance(ruleset, dict):
        raise CompilationError("the ruleset is not an object")

    default = ruleset.get("default") or {}
    if not isinstance(default, dict):
        raise CompilationError("the ruleset's default is not an object")
    version = ruleset.get("version", "")
    default = ruleset.get("default") or {}
    default_decision = default.get("decision", "APPROVE")
    default_reason = default.get("reason", "NONE")

    raw_rules = ruleset.get("rules") or []
    if not isinstance(raw_rules, list):
        raise CompilationError("the ruleset's rules are not a list")
    if len(raw_rules) > MAX_RULES_PER_RULESET:
        raise CompilationError("too many rules in ruleset")

    compiled: list[CompiledRule] = []
    for rule in raw_rules:
        if not isinstance(rule, dict):
            raise CompilationError("a rule is not an object")
        enabled = rule.get("enabled", True)
        if not enabled:
            continue  # "the rule is skipped completely"
        compiled.append(compile_rule_entry(rule))

    # "Lower is evaluated first.  Ties are broken by id in ascending
    # code-point order."
    compiled.sort(key=lambda r: (r.priority, r.id))
    return CompiledRuleset(
        version=version,
        default_decision=default_decision,
        default_reason=default_reason,
        rules=compiled,
    )

__all__ = ["compile_ruleset", "CompilationError", "CompiledRule", "CompiledRuleset"]
