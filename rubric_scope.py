"""Resolve step membership before looking at an evaluator's awards."""
from dataclasses import dataclass
from math import isclose


@dataclass(frozen=True)
class StepScope:
    members: tuple[int, ...]
    independent: tuple[int, ...] = ()

    def guidance(self, limit, offset=0):
        optional = [i + offset for i in self.members if i not in self.independent]
        return (f"Score step {self.independent[0] + offset} separately. "
                f"Count up to {limit} of steps {', '.join(map(str, optional))}.")


def step_scope(steps, rules, rule):
    choice = rule.get("choice") or ""
    part = rule.get("part") or ""
    branch = [i for i, s in enumerate(steps) if (s.get("choice") or "") == choice]
    named = any((r.get("choice") or "") == choice and r.get("part")
                and not r.get("select_n") and r.get("kind") != "rubric" for r in rules)
    # A standalone blank rule covers its branch. With named sibling rules
    # and a separate unnamed step it governs only the unnamed component.
    whole = not part and not (named and any(not steps[i].get("part") for i in branch))
    members = tuple(i for i in branch if whole or (steps[i].get("part") or "") == part)
    limit, cap = rule.get("any_n"), rule.get("cap")
    if not limit or not cap or len(members) <= limit + 1:
        return StepScope(members)

    # V6 flattens some mandatory + any-N groups. Only split when the
    # ordinary best N cannot reach the cap and a unique higher-valued
    # component plus N equal choices exactly accounts for it.
    weights = {i: float(steps[i]["marks"]) for i in members}
    high = max(weights, key=weights.get)
    rest = {v for i, v in weights.items() if i != high}
    if (len(rest) == 1 and 0 < min(rest) < weights[high]
            and len({steps[i].get("part") for i in members}) == 1
            and isclose(weights[high] + limit * min(rest), float(cap), abs_tol=1e-9)):
        return StepScope(members, (high,))
    return StepScope(members)


def selection_guidance(scheme):
    for rule in scheme.get("rules") or []:
        if rule.get("any_n"):
            scope = step_scope(scheme["marking_scheme"], scheme["rules"], rule)
            if scope.independent:
                yield scope.guidance(rule["any_n"])
