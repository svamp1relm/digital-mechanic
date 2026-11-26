from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ToolContext:
    intent: str
    state: str
    evidence: frozenset[str] = frozenset()
    anomaly_type: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "evidence", frozenset(self.evidence))


@dataclass(frozen=True, slots=True)
class ToolRule:
    rule_id: str
    intents: frozenset[str]
    states: frozenset[str]
    required_evidence: frozenset[str]
    forbidden_evidence: frozenset[str]
    candidate_tool: str

    def __post_init__(self) -> None:
        for field_name in (
            "intents",
            "states",
            "required_evidence",
            "forbidden_evidence",
        ):
            object.__setattr__(self, field_name, frozenset(getattr(self, field_name)))

    def matches(self, context: ToolContext) -> bool:
        state_matches = "*" in self.states or context.state in self.states
        return (
            context.intent in self.intents
            and state_matches
            and self.required_evidence <= context.evidence
            and not self.forbidden_evidence & context.evidence
        )


@dataclass(frozen=True, slots=True)
class ToolDecision:
    candidate_tool: str | None
    rule_id: str | None

    @property
    def allowed(self) -> bool:
        return self.candidate_tool is not None


TOOL_RULES = (
    ToolRule(
        rule_id="diagnose-selected-check",
        intents=frozenset({"diagnose"}),
        states=frozenset(
            {
                "NO_CHECK",
                "RETRY_REQUIRED",
                "NORMAL",
                "ANOMALY_UNCONFIRMED",
                "EVIDENCE_MISSING",
            }
        ),
        required_evidence=frozenset(
            {"vehicle_selected", "check_selected", "revision_current"}
        ),
        forbidden_evidence=frozenset({"operation_in_progress"}),
        candidate_tool="diagnose",
    ),
    ToolRule(
        rule_id="retrieve-confirmed-anomaly",
        intents=frozenset({"find_procedure"}),
        states=frozenset({"EVIDENCE_MISSING"}),
        required_evidence=frozenset({"anomaly_confirmed", "engine_filter_ready"}),
        forbidden_evidence=frozenset({"applicable", "operation_in_progress"}),
        candidate_tool="retrieve_manual",
    ),
    ToolRule(
        rule_id="retrieve-for-question",
        intents=frozenset({"question"}),
        states=frozenset({"*"}),
        required_evidence=frozenset({"engine_filter_ready", "revision_current"}),
        forbidden_evidence=frozenset({"retrieval_hits", "retrieval_exhausted"}),
        candidate_tool="retrieve_manual",
    ),
    ToolRule(
        rule_id="answer-with-hits",
        intents=frozenset({"question"}),
        states=frozenset({"*"}),
        required_evidence=frozenset({"retrieval_hits", "revision_current"}),
        forbidden_evidence=frozenset({"retrieval_exhausted"}),
        candidate_tool="answer_question",
    ),
    ToolRule(
        rule_id="answer-after-exhausted-retrieval",
        intents=frozenset({"question"}),
        states=frozenset({"*"}),
        required_evidence=frozenset({"retrieval_exhausted", "revision_current"}),
        forbidden_evidence=frozenset({"retrieval_hits"}),
        candidate_tool="answer_question",
    ),
    ToolRule(
        rule_id="history-for-selected-vehicle",
        intents=frozenset({"vehicle_history"}),
        states=frozenset({"*"}),
        required_evidence=frozenset({"vehicle_selected"}),
        forbidden_evidence=frozenset(),
        candidate_tool="vehicle_history",
    ),
    ToolRule(
        rule_id="prepare-validated-ticket",
        intents=frozenset({"prepare_ticket"}),
        states=frozenset({"EVIDENCE_READY"}),
        required_evidence=frozenset(
            {
                "applicable",
                "references_valid",
                "operations_complete",
                "revision_current",
            }
        ),
        forbidden_evidence=frozenset({"operation_in_progress"}),
        candidate_tool="prepare_ticket",
    ),
    ToolRule(
        rule_id="submit-confirmed-current-draft",
        intents=frozenset({"submit_ticket"}),
        states=frozenset({"DRAFT_READY"}),
        required_evidence=frozenset(
            {
                "applicable",
                "references_valid",
                "draft_current",
                "revision_current",
                "confirmed",
            }
        ),
        forbidden_evidence=frozenset({"operation_in_progress", "submit_in_progress"}),
        candidate_tool="submit_ticket",
    ),
)


class DeclarativeToolSelector:
    def __init__(self, rules: tuple[ToolRule, ...] = TOOL_RULES) -> None:
        self._rules = rules

    def select(self, context: ToolContext) -> ToolDecision:
        matches = [rule for rule in self._rules if rule.matches(context)]
        if len(matches) > 1:
            rule_ids = ", ".join(rule.rule_id for rule in matches)
            raise ValueError(f"ambiguous tool rules: {rule_ids}")
        if not matches:
            return ToolDecision(candidate_tool=None, rule_id=None)
        rule = matches[0]
        return ToolDecision(candidate_tool=rule.candidate_tool, rule_id=rule.rule_id)
