from dataclasses import dataclass
from enum import Enum


class Intent(str, Enum):
    DIAGNOSE = "diagnose"
    ASK = "ask"
    HISTORY = "history"
    PREPARE_TICKET = "prepare_ticket"
    SUBMIT_TICKET = "submit_ticket"
    RECORD_INSPECTION = "record_inspection"


class Tool(str, Enum):
    DIAGNOSE = "diagnose"
    RETRIEVE_MANUAL = "retrieve_manual"
    ANSWER_QUESTION = "answer_question"
    VEHICLE_HISTORY = "vehicle_history"
    PREPARE_TICKET = "prepare_ticket"
    SUBMIT_TICKET = "submit_ticket"
    RECORD_INSPECTION_RESULT = "record_inspection_result"


@dataclass(frozen=True)
class EvidenceContext:
    has_evidence: bool = False
    has_draft: bool = False
    evidence_current: bool = True
    confirmed: bool = False


@dataclass(frozen=True)
class ToolContext:
    intent: Intent
    state: str
    evidence: EvidenceContext


@dataclass(frozen=True)
class ToolRule:
    intent: Intent
    tool: Tool
    states: frozenset[str] | None = None
    requires_evidence: bool = False
    requires_draft: bool = False
    requires_current_evidence: bool = False
    requires_confirmation: bool = False

    def matches(self, context: ToolContext) -> bool:
        evidence = context.evidence
        return (
            context.intent == self.intent
            and (self.states is None or context.state in self.states)
            and (not self.requires_evidence or evidence.has_evidence)
            and (not self.requires_draft or evidence.has_draft)
            and (not self.requires_current_evidence or evidence.evidence_current)
            and (not self.requires_confirmation or evidence.confirmed)
        )


ALL_STATES = frozenset(
    {
        "NO_CHECK",
        "RETRY_REQUIRED",
        "NORMAL",
        "ANOMALY_UNCONFIRMED",
        "EVIDENCE_MISSING",
        "EVIDENCE_READY",
        "DRAFT_READY",
        "SUBMITTED",
    }
)

TOOL_RULES = (
    ToolRule(Intent.DIAGNOSE, Tool.DIAGNOSE, ALL_STATES),
    ToolRule(Intent.ASK, Tool.ANSWER_QUESTION, ALL_STATES),
    ToolRule(
        Intent.RECORD_INSPECTION,
        Tool.RECORD_INSPECTION_RESULT,
        frozenset({"EVIDENCE_READY", "EVIDENCE_MISSING"}),
    ),
    ToolRule(Intent.HISTORY, Tool.VEHICLE_HISTORY, ALL_STATES),
    ToolRule(
        Intent.PREPARE_TICKET,
        Tool.PREPARE_TICKET,
        frozenset({"EVIDENCE_READY"}),
        requires_evidence=True,
        requires_current_evidence=True,
    ),
    ToolRule(
        Intent.SUBMIT_TICKET,
        Tool.SUBMIT_TICKET,
        frozenset({"DRAFT_READY"}),
        requires_evidence=True,
        requires_draft=True,
        requires_current_evidence=True,
        requires_confirmation=True,
    ),
)


class ToolSelectionError(ValueError):
    pass


class DeclarativeToolOrchestrator:
    def __init__(self, rules: tuple[ToolRule, ...] = TOOL_RULES) -> None:
        self._rules = rules

    def select(self, context: ToolContext) -> Tool:
        for rule in self._rules:
            if rule.matches(context):
                return rule.tool
        raise ToolSelectionError(
            f"Нет разрешённого инструмента для intent={context.intent.value}, "
            f"state={context.state}"
        )
