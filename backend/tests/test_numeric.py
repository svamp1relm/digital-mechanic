import pytest

from backend.numeric import normalize_numeric_subject, numeric_requirements


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("от 40 до 45 Н", {"40 Н", "45 Н"}),
        ("от 421 до 461 Нм (от 42 до 46 кгс·м)", {"421 Н·м", "461 Н·м", "42 кгс·м", "46 кгс·м"}),
        ("421-461 Н*м (43-47 кгс*м)", {"421 Н·м", "461 Н·м", "43 кгс·м", "47 кгс·м"}),
        ("кПа (кгс/см2) при номинальных оборотах 400-730 (4-7,3)", {"400 кПа", "730 кПа", "4 кгс/см2", "7,3 кгс/см2"}),
        ("Н·м (кгс·м) Вертикальные болты 430-470 (43-47)", {"430 Н·м", "470 Н·м", "43 кгс·м", "47 кгс·м"}),
    ],
)
def test_numeric_requirements_cover_range_boundaries_and_source_unit_spellings(text, expected):
    assert expected <= numeric_requirements(text)


def test_range_words_normalize_to_same_conflict_claim():
    assert "421-461" in normalize_numeric_subject("моментом от 421 до 461 Нм")


def test_prefixed_pressure_does_not_treat_document_number_as_pressure():
    values = numeric_requirements(
        "кПа в другом контексте; 236-3902150-Б РЭ; кПа при оборотах 400-730"
    )

    assert "400 кПа" in values
    assert "730 кПа" in values
    assert "236 кПа" not in values
    assert "3902150 кПа" not in values


@pytest.mark.parametrize("separator", ["…", "...", "–"])
def test_all_pdf_range_separators_require_both_boundaries(separator):
    assert numeric_requirements(f"Зазор 0,20{separator}0,40 мм") == {
        "0,20 мм",
        "0,40 мм",
    }


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Мощность 999 кВт", {"999 кВт"}),
        ("Частота вращения 9999 мин-1", {"9999 мин-1"}),
        ("Сопротивление 999 кОм", {"999 кОм"}),
        ("Давление 999 кгс/см2", {"999 кгс/см2"}),
        ("Мощность 100 Вт", {"100 Вт"}),
        ("Рабочий объем 2693 см3", {"2693 см3"}),
        ("Объем 2,7 дм³", {"2,7 дм³"}),
        ("Доворот 90°", {"90 °"}),
        ("Температура 40 ºС", {"40 ºС"}),
    ],
)
def test_compound_units_are_parsed_without_partial_matches(text, expected):
    assert numeric_requirements(text) == expected
