from dataclasses import dataclass
from typing import Literal

Severity = Literal["OK", "WARN", "BREACH"]

@dataclass(frozen=True)
class RuleResult:
    rule_id: str
    severity: Severity
    message: str
    value: float
    threshold: float

def rule_max_used_margin(used_pct: float, max_pct: float) -> RuleResult:
    if used_pct >= max_pct:
        return RuleResult(
            rule_id="MAX_USED_MARGIN_PCT",
            severity="BREACH",
            message=f"Used margin is {used_pct:.1%} which breaches limit {max_pct:.0%}.",
            value=used_pct,
            threshold=max_pct,
        )
    if used_pct >= (0.9 * max_pct):
        return RuleResult(
            rule_id="MAX_USED_MARGIN_PCT",
            severity="WARN",
            message=f"Used margin is {used_pct:.1%} approaching limit {max_pct:.0%}.",
            value=used_pct,
            threshold=max_pct,
        )
    return RuleResult(
        rule_id="MAX_USED_MARGIN_PCT",
        severity="OK",
        message=f"Used margin is {used_pct:.1%} within limit {max_pct:.0%}.",
        value=used_pct,
        threshold=max_pct,
    )
