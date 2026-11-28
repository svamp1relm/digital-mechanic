from dataclasses import dataclass

from backend.models import Diagnostic, Vehicle


@dataclass(frozen=True)
class PolicyDecision:
    state: str
    explanation: str
    reasons: tuple[str, ...]

    @property
    def requires_evidence(self) -> bool:
        return self.state == "EVIDENCE_MISSING" and "confidence_passed" in self.reasons


class DiagnosticSearchPolicy:
    QUERY_HINTS = {
        "F01": "проверка регулировка тепловых зазоров клапанного механизма",
        "F02": "давление масла контрольный манометр система смазки",
        "F03": "система охлаждения охлаждающая жидкость в масле перегрев",
        "F04": "натяжение ремней ремень вентилятора шкив",
        "F05": "генератор подшипник привод кронштейн",
        "F06": "сцепление привод сцепления выжимной",
        "F07": "коробка передач сцепление первичный вал маховик",
        "F08": "топливная аппаратура форсунки топливный насос впрыск",
        "F09": "турбокомпрессор наддув турбина",
        "F10": "компрессор пневмотормозов насос гидроусилителя руля",
        "F11": "рециркуляция отработавших газов EGR",
        "F12": "свечи зажигание катушка",
        "F13": "подача бензина топливный насос давление топлива",
        "F14": "цепь ГРМ гидронатяжитель натяжитель",
    }

    @classmethod
    def queries(
        cls, diagnostic: Diagnostic, engine_model: str | None = None
    ) -> tuple[str, str, str]:
        code = diagnostic.anomaly_type or ""
        title = diagnostic.anomaly_title or code
        procedure_hint = cls.QUERY_HINTS.get(code, diagnostic.description)
        if code == "F01" and engine_model == "ЯМЗ-236М2":
            procedure_hint += (
                " холодный двигатель менее чем через 15 минут "
                "не ранее чем через 15 минут"
            )
        if code == "F02" and engine_model == "ЯМЗ-236М2":
            return title, f"{title} {diagnostic.description}".strip(), "давление масла 400 700 730"
        if code == "F08" and engine_model == "ЯМЗ-236М2":
            return (
                title,
                f"{title} {diagnostic.description}".strip(),
                "проверка регулировка угла опережения впрыска по установочным меткам",
            )
        return (
            title,
            f"{title} {diagnostic.description}".strip(),
            f"{code} {title} {procedure_hint}".strip(),
        )


class DiagnosticPolicy:
    def __init__(self, confidence_low_threshold: float = 0.5) -> None:
        if not 0 <= confidence_low_threshold <= 1:
            raise ValueError("confidence_low_threshold must be between 0 and 1")
        self.confidence_low_threshold = confidence_low_threshold

    def evaluate(
        self, diagnostic: Diagnostic, vehicle: Vehicle | None = None
    ) -> PolicyDecision:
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
        if (
            diagnostic.anomaly_type == "F08"
            and vehicle is not None
            and vehicle.fuel == "бензин"
        ):
            return PolicyDecision(
                "ANOMALY_UNCONFIRMED",
                (
                    f"Результат ML {diagnostic.anomaly_type} «{diagnostic.anomaly_title}» "
                    f"несовместим с бензиновым двигателем {vehicle.engine_model} из карточки "
                    "машины и не является диагнозом. Карточка машины имеет приоритет; код не "
                    "подменяется, дизельные процедуры не ищутся. Рекомендована повторная "
                    "проверка или дефектовка для уточнения данных."
                ),
                ("ml_engine_incompatible", "ticket_forbidden"),
            )
        if diagnostic.confidence is None:
            return PolicyDecision(
                "ANOMALY_UNCONFIRMED",
                "ML не сообщила уверенность: отклонение не подтверждено. Повторите проверку.",
                ("confidence_missing", "ticket_forbidden"),
            )
        if diagnostic.confidence < self.confidence_low_threshold:
            quality_warning = (
                "Запись содержит помехи (signal_quality=warning). "
                if diagnostic.signal_quality == "warning"
                else ""
            )
            return PolicyDecision(
                "ANOMALY_UNCONFIRMED",
                (
                    f"{quality_warning}Уверенность {diagnostic.confidence:.2f} ниже порога "
                    f"{self.confidence_low_threshold:.2f}. Рекомендована повторная проверка."
                ),
                ("confidence_below_threshold", "ticket_forbidden"),
            )
        if diagnostic.signal_quality == "warning":
            explanation = (
                "Запись содержит помехи (signal_quality=warning): уверенность снижена, "
                f"но значение {diagnostic.confidence:.2f} проходит порог "
                f"{self.confidence_low_threshold:.2f}. Требуется применимая инструкция; "
                "результат следует проверить с учётом предупреждения."
            )
            quality_reason = "signal_warning_review_required"
        else:
            explanation = (
                "Отклонение подтверждено по порогу уверенности; "
                "требуется применимая инструкция."
            )
            quality_reason = "signal_quality_accepted"
        return PolicyDecision(
            "EVIDENCE_MISSING",
            explanation,
            ("confidence_passed", quality_reason, "applicable_procedure_required"),
        )

    BASE_URGENCY = {
        "F02": "high",
        "F03": "high",
        "F07": "high",
        "F09": "high",
        "F10": "high",
        "F11": "low",
        "F14": "high",
    }
    URGENCY_ACTIONS = {
        "high": "рекомендуется дефектовка до выпуска в рейс",
        "medium": "дефектовка планируется на ближайшее ТО, машина под наблюдением",
        "low": "машина работает, узел проверяется на следующей проверке",
    }

    def urgency(self, diagnostic: Diagnostic) -> tuple[str, str]:
        base = self.BASE_URGENCY.get(diagnostic.anomaly_type or "", "medium")
        urgency = base
        adjusted = False
        if diagnostic.anomaly_score is not None and diagnostic.anomaly_score >= 0.85:
            urgency = {"low": "medium", "medium": "high", "high": "high"}[base]
            adjusted = urgency != base
        labels = {"low": "низкий", "medium": "средний", "high": "высокий"}
        score = (
            "нет данных"
            if diagnostic.anomaly_score is None
            else f"{diagnostic.anomaly_score:.2f}"
        )
        reason = (
            f"Базовый приоритет для {diagnostic.anomaly_type}: {labels[base]}. "
            f"Оценка отклонения: {score}; порог повышения: 0.85. "
            f"Повышение на одну ступень применено: {'да' if adjusted else 'нет'}. "
            f"Итоговое действие: {self.URGENCY_ACTIONS[urgency]}. "
            "Это рекомендация, а не запрет эксплуатации: запрет допустим только "
            "с прямой цитатой руководства этой модификации."
        )
        return urgency, reason
