import pytest

from agent.models import ApplicabilityAssessment, EvidenceItem, SourceRef
from backend.errors import AppError
from backend.evidence import EvidenceValidator, InsufficientApplicability
from backend.tests.factories import make_applicable_result, make_hit, make_retrieval

ENGINE_MODEL = "ЯМЗ-236М2"


def angle_hit(**changes):
    values = {
        "chunk_id": "angle-255",
        "document": "236.01.01 РК",
        "page": 255,
        "text": (
            "5.12.1 Установка топливного насоса высокого давления на двигатель и регулировка угла "
            "опережения впрыскивания топлива. Метка Е на муфте должна находиться "
            "в зоне указателя начала подачи топлива."
        ),
    }
    values.update(changes)
    return make_hit(**values)


def continuation_hit():
    return make_hit(
        chunk_id="angle-257",
        document="236.01.01 РК",
        page=257,
        text=(
            "Совместить метку на шкиве коленчатого вала с меткой указателя "
            "установочного угла опережения впрыска топлива."
        ),
    )


def rebuild_hit():
    return make_hit(
        chunk_id="rebuild-268",
        document="236.01.01 РК",
        page=268,
        text="При выделяющихся стуках двигатель подвергнуть переборке для определения причин.",
    )


def valid_angle_result(procedure_hit=None, work_hit=None):
    procedure_hit = procedure_hit or angle_hit()
    work_hit = work_hit or procedure_hit
    procedure_source = SourceRef(
        document=procedure_hit.document,
        page=procedure_hit.page,
        chunk_id=procedure_hit.chunk_id,
        quote=procedure_hit.text,
    )
    work_source = SourceRef(
        document=work_hit.document,
        page=work_hit.page,
        chunk_id=work_hit.chunk_id,
        quote=work_hit.text,
    )
    conclusion = "Возможно нарушение установки угла опережения впрыска; требуется проверка по меткам."
    procedure = "Проверить и отрегулировать угол опережения впрыска по установочным меткам."
    work = "Проверить положение установочной метки Е и совместить её с указателем подачи топлива."
    base = make_applicable_result(procedure_hit)
    return base.model_copy(
        update={
            "answer": "Возможная причина отклонения требует проверки установочных меток.",
            "applicability": ApplicabilityAssessment(
                node="Угол опережения впрыска и установочные метки топливного насоса высокого давления",
                symptom="Жёсткая работа со стуком и дымным выхлопом",
                action=procedure,
                engine_model=procedure_hit.engine_models[0],
                direct_procedure=True,
                sources=(procedure_source, work_source),
            ),
            "conclusion": conclusion,
            "procedure": procedure,
            "works": (work,),
            "parts": (),
            "evidence": (
                EvidenceItem(kind="conclusion", subject=conclusion, sources=(procedure_source,)),
                EvidenceItem(kind="procedure", subject=procedure, sources=(procedure_source,)),
                EvidenceItem(kind="work", subject=work, sources=(work_source,)),
            ),
            "sources": (procedure_source, work_source),
        }
    )


def validate(result, hits):
    return EvidenceValidator().validate_diagnostic(
        result,
        make_retrieval(hits=hits),
        ENGINE_MODEL,
        anomaly_type="F08",
    )


def test_angle_procedure_with_its_own_quotes_is_accepted():
    result = valid_angle_result(work_hit=continuation_hit())

    references = validate(result, (angle_hit(), continuation_hit(), rebuild_hit()))

    assert {(source.document, source.page) for source in references} == {
        ("236.01.01 РК", 255),
        ("236.01.01 РК", 257),
    }


def test_general_rebuild_does_not_replace_available_angle_procedure():
    general = rebuild_hit()
    result = make_applicable_result(general)

    with pytest.raises(InsufficientApplicability) as error:
        validate(result, (angle_hit(), general))

    assert str(error.value) == "anomaly_content_mismatch"


def test_angle_result_requires_angle_node_and_action():
    result = valid_angle_result().model_copy(
        update={
            "applicability": valid_angle_result().applicability.model_copy(
                update={
                    "node": "Общий стук двигателя",
                    "action": "Выполнить общую переборку двигателя.",
                }
            )
        }
    )

    with pytest.raises(InsufficientApplicability) as error:
        validate(result, (angle_hit(), rebuild_hit()))

    assert str(error.value) == "anomaly_content_mismatch"


def test_rebuild_quote_cannot_spoof_angle_page():
    general = rebuild_hit()
    forged_source = SourceRef(
        document="236.01.01 РК",
        page=255,
        chunk_id="angle-255",
        quote=general.text,
    )
    result = valid_angle_result().model_copy(
        update={
            "sources": (forged_source,),
            "evidence": (
                valid_angle_result().evidence[0].model_copy(update={"sources": (forged_source,)}),
                *valid_angle_result().evidence[1:],
            ),
        }
    )

    with pytest.raises(AppError) as error:
        validate(result, (angle_hit(), general))

    assert error.value.code == "LLM_BAD_RESPONSE"


def test_glued_quote_from_angle_pages_is_rejected():
    continuation = continuation_hit()
    glued_quote = f"{angle_hit().text} {continuation.text}"
    forged_source = SourceRef(
        document="236.01.01 РК",
        page=255,
        chunk_id="angle-255",
        quote=glued_quote,
    )
    result = valid_angle_result().model_copy(
        update={"sources": (forged_source,)}
    )

    with pytest.raises(AppError) as error:
        validate(result, (angle_hit(), continuation))

    assert error.value.code == "LLM_BAD_RESPONSE"


def test_angle_applicability_sources_must_be_inside_procedure_or_work_evidence():
    continuation = continuation_hit()
    unrelated_source = SourceRef(
        document=continuation.document,
        page=continuation.page,
        chunk_id=continuation.chunk_id,
        quote=continuation.text,
    )
    original = valid_angle_result()
    result = original.model_copy(
        update={
            "applicability": original.applicability.model_copy(
                update={"sources": (unrelated_source,)}
            )
        }
    )

    with pytest.raises(AppError) as error:
        validate(result, (angle_hit(), continuation))

    assert error.value.code == "LLM_BAD_RESPONSE"
    assert "Обоснование применимости" in error.value.message


def test_angle_evidence_from_other_engine_is_rejected():
    foreign = angle_hit(chunk_id="foreign-angle", engine_models=("ЯМЗ-536",))
    result = valid_angle_result(procedure_hit=foreign)

    with pytest.raises(AppError) as error:
        validate(result, (foreign,))

    assert error.value.code == "LLM_BAD_RESPONSE"


def test_f08_still_rejects_oil_pressure_despite_fuel_pump_wording():
    oil_hit = make_hit(
        chunk_id="oil-pressure",
        text=(
            "Проверить давление масла контрольным манометром в системе "
            "топливного насоса высокого давления."
        ),
    )
    result = make_applicable_result(oil_hit)

    with pytest.raises(InsufficientApplicability) as error:
        validate(result, (oil_hit, angle_hit()))

    assert str(error.value) == "anomaly_content_mismatch"
