import re


NUMERIC_VALUE = r"[+\-–−]?\d+(?:[.,]\d+)?"
NUMERIC_RANGE_SEPARATOR = r"(?:[–—−-]|…|\.{3})"
NUMERIC_UNIT = (
    r"кН·м|Н·м|кНм|Нм|Н\*м|кгс\*м|МПа|кПа|Па|бар|кгс/см2|кгс/см²|"
    r"кгс·м|кгс·см|об/мин|мин-1|км/ч|кВт|Вт|кОм|мм|см3|см³|дм3|дм³|м3|м³|см|км|мл|"
    r"минут(?:а|ы|у)?|мин|кгс|кН|Н|кг|м|л|г|т|с|ч|В|А|Ом|°C|°С|ºC|ºС|°|шт\.?|%"
)
NUMERIC_RANGE_WORDS = re.compile(
    rf"\bот\s+(?P<start>{NUMERIC_VALUE})\s+до\s+(?P<end>{NUMERIC_VALUE})"
    rf"\s*(?P<unit>{NUMERIC_UNIT})(?![\w-])"
)
NUMERIC_REQUIREMENT = re.compile(
    rf"(?<![\w])(?P<start>{NUMERIC_VALUE})"
    rf"(?:\s*{NUMERIC_RANGE_SEPARATOR}\s*(?P<end>{NUMERIC_VALUE}))?"
    rf"\s*(?P<unit>{NUMERIC_UNIT})(?![\w-])"
)
PREFIXED_PRESSURE_RANGE = re.compile(
    rf"(?P<unit>кПа)(?:\s*\((?P<alt_unit>кгс/см2)\))?"
    rf"(?P<context>[^\d]{{0,100}}?)(?P<start>{NUMERIC_VALUE}){NUMERIC_RANGE_SEPARATOR}(?P<end>{NUMERIC_VALUE})"
    rf"(?!\s*(?:{NUMERIC_UNIT})(?![\w-]))"
    rf"(?:\s*\((?P<alt_start>{NUMERIC_VALUE}){NUMERIC_RANGE_SEPARATOR}(?P<alt_end>{NUMERIC_VALUE})\))?"
    rf"(?![\w-])"
)
PREFIXED_TORQUE_RANGE = re.compile(
    rf"(?P<unit>Н·м|Нм|Н\*м)(?:\s*\((?P<alt_unit>кгс·м|кгс\*м)\))?"
    rf"(?P<context>[^\d]{{0,100}}?)(?P<start>{NUMERIC_VALUE}){NUMERIC_RANGE_SEPARATOR}(?P<end>{NUMERIC_VALUE})"
    rf"(?!\s*(?:{NUMERIC_UNIT})(?![\w-]))"
    rf"(?:\s*\((?P<alt_start>{NUMERIC_VALUE}){NUMERIC_RANGE_SEPARATOR}(?P<alt_end>{NUMERIC_VALUE})\))?"
    rf"(?![\w-])"
)
PREFIXED_UNIT_RANGES = (PREFIXED_PRESSURE_RANGE, PREFIXED_TORQUE_RANGE)
ML_PERCENT_CONTEXT = re.compile(
    r"(?:confidence|anomaly_score)\s*=\s*$|"
    r"(?:уверенност\w*|confidence|anomaly_score)"
    r"(?:\s+(?:ml|модел\w*|машинн\w*))?\s*$",
    flags=re.IGNORECASE,
)


def normalize_quote(value: str) -> str:
    return re.sub(r"\s+", " ", value.replace("\u00a0", " ")).strip()


def normalize_numeric_subject(value: str) -> str:
    normalized = NUMERIC_RANGE_WORDS.sub(
        lambda match: f"{match['start']}-{match['end']} {match['unit']}",
        normalize_quote(value),
    )
    normalized = re.sub(
        rf"\s*{NUMERIC_RANGE_SEPARATOR}\s*", "-", normalized
    )
    normalized = re.sub(r"\bкНм\b", "кН·м", normalized)
    normalized = re.sub(r"\bНм\b", "Н·м", normalized)
    normalized = re.sub(r"\bН\*м\b", "Н·м", normalized)
    normalized = re.sub(r"\bкгс\*м\b", "кгс·м", normalized)
    return re.sub(r"\bминут(?:а|ы|у)?\b", "мин", normalized)


def numeric_subject_covered(required: str, actual: set[str]) -> bool:
    if required in actual:
        return True
    required_match = re.fullmatch(
        r"([+-]?\d+(?:[.,]\d+)?)(?:\s+)(.+)", required
    )
    if required_match is None:
        return False
    required_value, required_unit = required_match.groups()
    for candidate in actual:
        candidate_match = re.fullmatch(
            r"([+-]?\d+(?:[.,]\d+)?)-([+-]?\d+(?:[.,]\d+)?)(?:\s+)(.+)",
            candidate,
        )
        if candidate_match is None:
            continue
        start, end, unit = candidate_match.groups()
        if required_unit == unit and required_value in {start, end}:
            return True
    return False


def numeric_requirements(*values: str) -> set[str]:
    requirements = set()
    for value in values:
        for pattern in PREFIXED_UNIT_RANGES:
            for match in pattern.finditer(value):
                requirements.add(normalize_numeric_subject(f"{match['start']} {match['unit']}"))
                requirements.add(normalize_numeric_subject(f"{match['end']} {match['unit']}"))
                if match["alt_unit"] and match["alt_start"] and match["alt_end"]:
                    requirements.add(
                        normalize_numeric_subject(f"{match['alt_start']} {match['alt_unit']}")
                    )
                    requirements.add(
                        normalize_numeric_subject(f"{match['alt_end']} {match['alt_unit']}")
                    )
        normalized_value = NUMERIC_RANGE_WORDS.sub(
            lambda match: f"{match['start']}-{match['end']} {match['unit']}", value
        )
        for match in NUMERIC_REQUIREMENT.finditer(normalized_value):
            start, end, unit = match.group("start", "end", "unit")
            if unit == "%" and ML_PERCENT_CONTEXT.search(
                normalized_value[: match.start()]
            ):
                continue
            requirements.add(normalize_numeric_subject(f"{start} {unit}"))
            if end is not None:
                requirements.add(normalize_numeric_subject(f"{end} {unit}"))
    return requirements
