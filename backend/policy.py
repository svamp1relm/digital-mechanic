from dataclasses import dataclass

from backend.models import Diagnostic


@dataclass(frozen=True)
class PolicyDecision:
    state: str
    explanation: str
    reasons: tuple[str, ...]

    @property
    def requires_evidence(self) -> bool:
        return self.state == "EVIDENCE_MISSING" and "confidence_passed" in self.reasons


class DiagnosticPolicy:
    def __init__(self, confidence_low_threshold: float = 0.5) -> None:
        if not 0 <= confidence_low_threshold <= 1:
            raise ValueError("confidence_low_threshold must be between 0 and 1")
        self.confidence_low_threshold = confidence_low_threshold

    def evaluate(self, diagnostic: Diagnostic) -> PolicyDecision:
        if diagnostic.signal_quality == "bad" or diagnostic.status == "check_failed":
            return PolicyDecision(
                "RETRY_REQUIRED",
                "Запись непригодна для диагностики. Нужна новая акустическая проверка.",
                ("recording_unusable", "ticket_forbidden"),
            )
        if diagnostic.status == "normal":
            return PolicyDecision(
                "NORMAL",
                "Отклонений не выявлено. Заявка на дефектовку не требуется.",
                ("normal", "ticket_forbidden"),
            )
        if diagnostic.confidence is None:
            return PolicyDecision(
                "ANOMALY_UNCONFIRMED",
                "ML не сообщила уверенность: отклонение не подтверждено. Повторите проверку.",
                ("confidence_missing", "ticket_forbidden"),
            )
        if diagnostic.confidence < self.confidence_low_threshold:
            return PolicyDecision(
                "ANOMALY_UNCONFIRMED",
                (
                    f"Уверенность {diagnostic.confidence:.2f} ниже порога "
                    f"{self.confidence_low_threshold:.2f}. Рекомендована повторная проверка."
                ),
                ("confidence_below_threshold", "ticket_forbidden"),
            )
        quality_reason = (
            "signal_warning_review_required"
            if diagnostic.signal_quality == "warning"
            else "signal_quality_accepted"
        )
        return PolicyDecision(
            "EVIDENCE_MISSING",
            "Отклонение подтверждено по порогу уверенности; требуется применимая инструкция.",
            ("confidence_passed", quality_reason, "applicable_procedure_required"),
        )

    def urgency(self, diagnostic: Diagnostic) -> tuple[str, str]:
        urgency = "medium"
        reason = (
            f"base={urgency}; anomaly_type={diagnostic.anomaly_type}; "
            "anomaly_score_adjustment=not_calibrated"
        )
        return urgency, reason
