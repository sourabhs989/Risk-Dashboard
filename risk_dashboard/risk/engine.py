from dataclasses import dataclass
from typing import List
from .rules import RuleResult, rule_max_used_margin

@dataclass(frozen=True)
class RiskReport:
    used_margin_pct: float
    results: List[RuleResult]

def run_risk_checks(used_margin_pct: float, max_used_margin_pct: float) -> RiskReport:
    results = [rule_max_used_margin(used_margin_pct, max_used_margin_pct)]
    return RiskReport(used_margin_pct=used_margin_pct, results=results)
