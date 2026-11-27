# Статус digital_mechanic

## Текущее состояние

- Проектирование продукта и ролей завершено; исходные файлы `01`–`05` неизменяемы.
- ParallelOS интегрирован через `tools/pao_hackathon.py`; обработчик скалярного tool output
  исправлен в его отдельном репозитории. Профиль описывает G0–G4 и `max_parallel=2`.
- G0 и G1 приняты. G2 автоматически пройден; все пять ручных проверок подтверждены.
  Индекс `rag-eeb5cbcf0ca134aef83c374c`: 6 PDF, 1743 страницы, 2376 чанков.
- AG-01 проверен реальным `deepseek/deepseek-v4.1-flash-1017` через Polza.ai:
  F01 → EVIDENCE_READY → draft → подтверждение → `TKT-0002`. Наблюдения, гипотезы,
  риски, процедура и источники разделены; UI восстановил SUBMITTED без повторного submit.
- Заказчик допустил confidence 0.50. Он установлен в backend, показан в UI и проверен на
  границах 0.49/0.50/0.51. При `bad` выводов и заявки нет; при `warning` предупреждение
  обязательно, а отправка требует осознанного подтверждения механика.
- Приоритеты: базовая критичность F-кода и повышение максимум на одну ступень при score ≥ 0.85.
  Запрет эксплуатации — только с прямой цитатой руководства; иначе рекомендация.
- Осмотр конкретного узла допускается. Числа и порядок работ требуют точных страниц;
  матрица — `docs/anomaly_matrix.md`. Поиск запчастей не выполняется.
- Экономика сценария и пересчёт на парк — `docs/costing.md`: все вызовы и embeddings,
  100 проверок и 200–300 вопросов за четыре недели, индексация отдельно. Денежный расчёт
  ожидает фактические замеры токенов на выбранной модели.
- Форма сдачи сохранена в `docs/submission_form.md`: видео до 3 минут, публичный
  репозиторий, обязательный URL постоянного VPS-стенда и облачный расчёт стоимости.
- Обновлены `MASTER_PLAN.md` и `Вопросы_организаторам.pdf`; A3 и B1–B4 получены,
  A4 снят, остаются только дополнительные вопросы.
- Публичный репозиторий: https://github.com/svamp1relm/digital-mechanic;
  baseline `ed620d8` отправлен в `main` после G1.
- Заводские PDF и RAG-индексы/тексты не попадают в Git; база знаний хранится отдельно
  с ограниченным доступом (`docs/data_governance.md`). `.env` и секреты исключены.
- TDD-цикл `docs/cycles/20261126_0105_hackathon-parallelos.md`: REVIEW завершён, COMMIT не выполнялся.

## Проверки

- ParallelOS: 191 passed, 1 opt-in skipped, включая регрессионный тест скалярного tool output.
- Адаптер: 23 unittest tests passed; coverage 85% (минимум 80%); Ruff check/format passed.
- Полный Python-набор после реального LLM и маршрутизации чата: 225 passed, 5 subtests passed.
- UX-ROUTING реализован и проверен на Polza: OCR объясняется только как распознавание текста,
  без O2-датчика и без источников; отказ EGR показывает выполненные проверки и дефектовку.
- Frontend: 37 passed, typecheck и production build успешны. Подписи подсказок переведены
  в короткие вопросы; F05 спрашивает о стуке генератора и проверке подшипника. Добавлена контекстная подсказка
  F01–F14: кнопка формирует и отправляет вопрос по аномалии и двигателю. На реальном F07
  подтверждены отправка одним нажатием, ответ без выдуманных источников и неизменная revision.
- Все 195 ML-проверок проходят Diagnostic Policy; retrieval для 66 отклонений выше 0.50
  дал кандидатов в 61 случае, 5 завершились `no_candidates` без подмены источника.
- F04/S-0015 теперь проходит EVIDENCE_READY → DRAFT_READY (201) с процедурой натяжения
  ремней; исправлены предметные термины F01–F14 и объединение всех трёх поисковых запросов.
- Golden set: 19/19 на двух независимых сборках; page recall/facts/references/refusal = 1.0.
  Две чистые сборки совпали; SHA-256 исходных PDF не изменился.
- Многостраничная процедура 269–271, OCR-числа и таблица PDF 586 визуально сверены;
  доказательство — `.pao/evidence/g2-rag-manual.md`.
- RAG-12: реальный F01 показывает РЭ 31 и РК 269, отмечает противоречие и допускает
  обращение к производителю; применено консервативное правило только на холодном двигателе.
  Доказательство — `.pao/evidence/rag12-cold-vs-15min.md`.
- Реальный ML/PDF/RAG → детерминированный AgentResult → draft → ТОиР проверен отдельно;
  реальный DeepSeek/Polza проверен сквозным сценарием до `TKT-0002`.

## Повторный аудит 26.11.2026

- Исправлены Evidence Validator и sanitizer: число и единица должны быть в цитате, диапазоны
  требуют обе границы, `answer` входит в проверку; невалидные ссылки дают `LLM_BAD_RESPONSE`.
  Чат и диагностика имеют общий bounded retry без повторных ML/RAG. OCR quote recovery сохраняет
  порядок токенов, числа и отрицания.
- F01 merge сохраняет РЭ 31 и РК 269/276 с фильтром ЯМЗ-236М2. Все 66 retrieval-сценариев
  повторены: 61 с кандидатами, 5 no_candidates; средний контекст 10244 → 13325 символов,
  F01 6901 → 8833. Golden 19/19, page recall/fact references/refusal = 1.0. Статические ручные
  отметки отделены в `declared_manual_review_coverage` и не выдаются за semantic metric.
- LLM payload содержит `temperature=0` и `reasoning.enabled=false`; usage, finish_reason,
  provider status, длительность и retry attempt сохраняются во внутренних метриках. Поддержка
  temperature выбранной конфигурацией Polza повторно не проверена: ключа в окружении нет.
- Проверки после исправлений: 248 Python passed + 5 subtests; 37 frontend passed, typecheck и
  production build успешны; 195 сетевых Mock ML + Diagnostic Policy: 111 NORMAL, 15
  RETRY_REQUIRED, 3 ANOMALY_UNCONFIRMED, 66 допущены к retrieval.
- Bad, низкая confidence и фактический no_candidates повторены по HTTP 3/3 с ожидаемыми
  state/revision и без draft/ТОиР. Мобильный headless UI на 360 px прошёл диагностику → draft →
  чат → подтверждение → номер, а также RETRY_REQUIRED без draft; горизонтального overflow нет.
## Финальный повторный аудит реального LLM

- Реализованы структурированное `ApplicabilityAssessment`, предметные запреты F01/F02 и conditional
  JSON Schema. F02 без манометра/нормы и F07 без прямой процедуры создают только EVIDENCE_MISSING.
  Чат и non-applicable answers проверяют технические числа по quote. Процедурный retrieval находит
  РК 269–271 и процедуру ремённого привода. Метрики связаны с conversation/operation/retry.
- Финальная матрица: F01 3/3 DRAFT_READY с обеими формулировками 15 минут, конфликтом,
  уточнением специалиста и работой только на холодном двигателе; F04 3/3 DRAFT_READY;
  F12 2/3 EVIDENCE_MISSING и 1/3 DRAFT_READY без LLM_BAD_RESPONSE; F02/F05/F07/F11 —
  корректные EVIDENCE_MISSING без небезопасных drafts. OCR 3/3, процедурный чат 3/3 с
  РК 269–271 и quotes. Bad, low confidence и no_candidates сохраняют прежние корректные исходы.
- Реальные F01 и F04 прошли EVIDENCE_READY → draft → chat → submit: `TKT-0001` и `TKT-0003`.
  Создание draft не вызвало новый LLM; чаты сохранили revision и получили собственные источники;
  submit выполнен после подтверждения актуальной revision, по одному вызову ТОиР на заявку.
- Финальная выборка: 28 LLM-вызовов, 1 retry; usage 220547 prompt + 25489 completion =
  246036 total tokens. Денежная стоимость не рассчитана: актуальный прайс Polza не зафиксирован.
- Проверки: 267 Python passed + 5 subtests; 37 frontend passed, typecheck и production build;
  195 сетевых Mock ML, 61/66 retrieval с кандидатами и прежние 5 no_candidates, golden 19/19.
  Мобильная приёмка 360 px подтверждает полный путь и RETRY_REQUIRED без draft без overflow.


## Стабилизация DeepSeek

- Добавлены Н/кН/кгс и Нм как вариант Н·м с проверкой обеих границ. Diagnostic sources
  формируются из проверенных references без нового LLM, поэтому EVIDENCE_READY не имеет пустой
  набор. F01-инструкции отделены от F04/F05. Chat проверяет порядок цилиндров и собственные
  SourceRef обеих формулировок 15 минут; неподтверждённая третья формулировка запрещена.
- Финальная матрица без LLM_BAD_RESPONSE: F01 3/3 DRAFT_READY, F04 2/3 DRAFT_READY и 1/3
  EVIDENCE_MISSING, F05 и F12 3/3 DRAFT_READY; F02/F07/F11 корректно EVIDENCE_MISSING.
  Процедурный чат 3/3 показывает обе формулировки и РК 271. F04 chat получает собственные
  источники; при невозможности подтвердить числа используется описание процедуры без нормативов.
- F01 и F04 прошли полный flow до `TKT-0002` и `TKT-0003`. Повторный submit — 409
  TICKET_ALREADY_SUBMITTED; snapshot сохраняет номер и не создаёт новый submit. Создание draft
  не вызывает новый LLM; revision чата не меняется.
- Финальные вызовы: 36 LLM calls, 6 retry; usage 287168 prompt + 40076 completion =
  327244 total tokens. Денежная стоимость не рассчитана без актуального прайса Polza.
- Проверки: 275 Python passed + 5 subtests, 37 frontend passed, typecheck/build, 195 сетевых
  Mock ML, 61/66 retrieval и golden 19/19. Desktop 1440, масштаб 200% и mobile 360 px:
  источники до/после draft, RETRY_REQUIRED без draft, aria-live/keyboard, отсутствие overflow.
  Snapshot restore F01/F04 выполнен без нового submit.


## Стабилизация V2

- F05 replacement-only запрещён: procedure/works и quotes обязаны подтверждать проверку генератора,
  подшипника, привода или крепления. Все реальные F05 завершились EVIDENCE_MISSING без 502.
  F02-инструкции добавляются только для F02.
- Числовые helpers вынесены в `backend/numeric.py`; subprocess-тесты обоих порядков импорта и
  чистый backend проходят. F01 prompt выделен и сокращён; applicability связывается с любыми
  проверенными EvidenceItem. Подтверждён конфликт диапазонов 0,20–0,40 и 0,20–0,35 с
  собственными SourceRef.
- Финальные серии без LLM_BAD_RESPONSE: F01 1 DRAFT_READY + 2 EVIDENCE_MISSING,
  F04 1 DRAFT_READY + 2 EVIDENCE_MISSING, F12 3/3 DRAFT_READY. Отказы являются безопасным
  результатом строгой проверки, а не принудительным draft. F02/F07/F11 также EVIDENCE_MISSING.
- Полный flow F01 завершился `TKT-0001`, F04 — `TKT-0002`; повторный submit 409, snapshot restore
  не создаёт новый submit. Создание draft не вызывает LLM; revision чата не меняется.
- Финальные вызовы всех серий: 53 LLM calls, 12 retry; usage 433461 prompt + 64929 completion =
  498390 total tokens. Денежная стоимость не рассчитана без актуального прайса Polza.
- Проверки: 283 Python passed + 5 subtests, 37 frontend passed, typecheck/build, 195 сетевых
  Mock ML, 61/66 retrieval, golden 19/19. Desktop 1440, масштаб 200% и mobile 360 px: sources
  до/после draft, RETRY_REQUIRED без draft, aria-live/keyboard, отсутствие overflow.


## Стабилизация V3

- F01 получает обе пары диапазонов и обе временные формулировки с разными chunk_id. Retrieval
  сохраняет до четырёх разных document/page на запрос; контекст 66 сценариев — в среднем 17257,
  максимум 31971 символ. F04/F12 prompts разделяют проверку узла и окончательную причину. Retry
  получает структурированные details validator-ошибки, по-прежнему не более одного повтора.
- Финальный F04: 3/3 DRAFT_READY, F12: 3/3 DRAFT_READY, F07: 3/3 EVIDENCE_MISSING без
  направления к стороннему специалисту. F05 ранее в этой приёмке: 3/3 EVIDENCE_MISSING,
  replacement-only отсутствует. F02/F11 остаются EVIDENCE_MISSING; bad/low confidence/
  no_candidates — RETRY_REQUIRED/ANOMALY_UNCONFIRMED/EVIDENCE_MISSING без drafts.
- **P1 не закрыт, G3 не завершён.** Последняя серия компактного F01: 1/3 DRAFT_READY и
  2/3 LLM_BAD_RESPONSE из-за неполных numeric EvidenceItem. Успешный F01 содержит 0,20–0,40,
  0,20–0,35, обе формулировки 15 минут, холодный двигатель и только обращение к производителю.
  Статистика не выдаётся за стабильный F01; validator и numeric/quote checks не ослаблены.
- Полный F01: draft без нового LLM, чат HTTP 200 с собственными источниками и неизменной
  revision 2, submit `TKT-0005`, snapshot restore без submit. F04 на mobile 360: 7 источников
  до/после draft, `TKT-0004`, restore без submit. Повторный submit запрещён контрактом и тестами.
- UI: desktop 1440 (`scrollWidth=1425`), mobile 360 (`scrollWidth=360`), масштаб 200%,
  aria-live=3 и keyboard skip-link. RETRY_REQUIRED, ANOMALY_UNCONFIRMED и EVIDENCE_MISSING
  показаны на обоих размерах без draft и overflow. F01/F04 SUBMITTED восстановлены без `/submit`.
- Проверки: 288 Python passed + 5 subtests; 37 frontend passed, typecheck и production build;
  collect-only и `git diff --check` успешны. Ранее в V3: 195 сетевых Mock ML (111 NORMAL,
  15 RETRY_REQUIRED, 3 ANOMALY_UNCONFIRMED, 66 retrieval), 61/66 retrieval с кандидатами,
  golden 19/19, subprocess imports 4/4.
- Финальные серии F01/F04/F12/F07 и F04 UI: 23 LLM calls, 6 retry; usage 258078 prompt +
  34384 completion = 292462 total tokens, суммарное время LLM 230224 мс. Стоимость не рассчитана
  без актуального прайса Polza. G4 не начинался; commit/push не выполнялись.


## Завершение основного продукта 27.11.2026

- P0 реализован до RAG: Vehicle содержит fuel. F08 на бензиновом двигателе даёт
  `ANOMALY_UNCONFIRMED` с `ml_engine_incompatible`, `ticket_forbidden`, объяснением ошибки ML и
  запретом draft. Реальный Y652CK98/S-0132: RAG=0, LLM=0, ТОиР=0, F13 не подставляется.
  Синтетический высокий confidence/good и совместимый дизельный F08 проверены отдельно.
- Финальные реальные серии: F01 3/3 DRAFT_READY с наблюдением, гипотезами, рисками, проверкой,
  ремонтом, ограничениями, обеими парами диапазонов и временными формулировками; F04 3/3;
  F12 3/3 без неподтверждённого 1,0 мм; F02 3/3 EVIDENCE_MISSING с конфликтом давления;
  F05/F07/F11 3/3 EVIDENCE_MISSING. Bad/low/no_candidates — 3/3 ожидаемых отказов.
- Приоритет разделён на proposed_urgency и финальный urgency. Отдельный POST …/urgency меняет
  только low/medium/high с expected_revision, увеличивает revision и требует новое подтверждение;
  works/references/conclusion/evidence неизменны, LLM не вызывается. Реальный F04: medium→low,
  rev.2→3, stale submit 409, ТОиР приняла low, повтор 409. Frontend-mock повторяет поведение.
- Pressure chat 3/3 HTTP 200: 400–700/400–730 кПа с контекстами и отдельными SourceRef,
  минимум 400 не повышен, безопасное правило 400–700. Torque chat 3/3: 421–461/430–470 Н·м,
  два/не менее трёх приёмов, несогласованность 42–46 кгс·м, приоритет сборки обозначен как
  обоснование команды. РК 12/41/248/267/286 и РЭ 19/68 визуально сверены с PDF.
- Numeric parser покрывает обе границы «от … до …», Н·м/Нм/Н*м, кгс·м/кгс*м и табличные
  единицы перед значением. Recovery расширяет точную quote только в пределах того же chunk;
  конфликт нельзя скрыть общим ответом, убрать источники или объявить один устаревшим.
- Полные flows: F04 — draft без нового LLM, chat HTTP 200 с собственными источниками и rev.2,
  `TKT-0005`, повтор 409. F01 — полное объяснение, chat с источниками и rev.2, `TKT-0006`,
  повтор 409, browser restore без `/submit`. UI override F04 medium→low получил `TKT-0003`.
- UI 360/1440: P0 и его причина/fuel видны, RETRY_REQUIRED/ANOMALY_UNCONFIRMED/EVIDENCE_MISSING
  без draft, выбор приоритета, sources до/после draft, keyboard/aria-live, масштаб 200%,
  overflow отсутствует (`scrollWidth=360/1425`). Snapshot восстанавливает SUBMITTED без submit.
- Автоматика: 320 Python passed + 5 subtests, 39 frontend passed, typecheck/build, collect-only,
  subprocess imports 4/4, `git diff --check`. Golden 21/21, page recall/facts/references/refusal
  = 1.0. Все 195 сетевых ML: 111 NORMAL, 15 RETRY_REQUIRED, 4 ANOMALY_UNCONFIRMED,
  65 допущены к retrieval; 61/65 candidates, 4 no_candidates, S-0132 в RAG не попал.
- Финальные принятые серии и flows (34 conversations): 43 LLM calls, 7 retry;
  472784 prompt + 47667 completion = 520451 total tokens, суммарное время LLM 399832 мс.
  Денежная стоимость без актуального прайса Polza не рассчитана. Коммит/push не выполнялись.


## FINAL_CORE_FIX 27.11.2026

- F05 получил отдельный prompt с разрешёнными hits числами, запретом моментов из соседних
  таблиц и обязательным отказом без чисел. Реальные 3/3: HTTP 200, EVIDENCE_MISSING,
  revision 1, sources=[], works/parts=[], без 39,2 Н·м и replacement-only. Unit и retry
  подтверждают отказ без нового RAG.
- Torque primary/retry упрощены до четырёх частей с отдельными короткими SourceRef для
  каждого момента и числа приёмов. Реальные 3/3 HTTP 200: 421–461/430–470 Н·м, два и
  не менее трёх приёмов, несогласованность 42–46 кгс·м, приоритет сборки как обоснование
  команды. Unit отклоняет отсутствие claims/sources; retry исправляет их без нового RAG.
- Контрольный F01 выявил numeric subject «менее чем через 15 минут». Sanitizer теперь
  нормализует subject только при ровно одном числе с единицей, сохраняя quote/chunk и
  диапазоны. После этого F01 прошёл draft → chat → submit с полным объяснением,
  собственными источниками и revision 2. Первый 502 не скрыт; следующие E2E успешны.
- Контроли: P0 Y652CK98/S-0132 остаётся ANOMALY_UNCONFIRMED, RAG=LLM=ТОиР=0.
  F04 override medium→low: rev.2→3, stale submit 409, `TKT-0001`, повтор 409. F01 control
  `TKT-0002`, F01 после sanitizer `TKT-0003`. Pressure control HTTP 200 с обеими нормами.
- Автоматика: 328 Python passed + 5 subtests, 39 frontend passed, typecheck/build,
  collect-only, subprocess imports 4/4, `git diff --check`. Все 195 сетевых ML: 111 NORMAL,
  15 RETRY_REQUIRED, 4 ANOMALY_UNCONFIRMED, 65 retrieval; 61/65 candidates, 4 no_candidates.
  Golden 21/21 с recall/facts/references/refusal=1.0. UI 360/1440 показывает P0 без draft
  и overflow, масштаб 200% работает.
- Финальные F05/torque и контроли: 19 LLM calls, 3 retry; 193695 prompt + 17706 completion =
  211401 total tokens, суммарное время LLM 143094 мс. Draft и изменение приоритета новых
  LLM-вызовов не создают. Открытых P0/P1 в этой матрице нет; G4 и commit/push не выполнялись.


## FINAL_TORQUE_QUOTE_FIX 27.11.2026

- Torque primary/retry требуют `normalize_quote(source.quote) in normalize_quote(hit.text)`,
  запрещают пропуск слов/строк и склейку заголовка таблицы с числовой ячейкой через другой текст.
  `repair_quote` и conflict validators не изменялись. Отдельно обязателен термин
  «консервативный вариант», поскольку в первой серии модель его опустила.
- Regression `backend/tests/test_torque_quotes.py`: склеенный «Момент затяжки Н·м (кгс·м)»
  отклоняется; непрерывный заголовок с «Резьбовое соединение» принимается; retry получает
  chunk_id и исходную quote и не повторяет RAG. Числа, единицы и отрицания сохраняются.
- Финальные torque 3/3 HTTP 200, revision 0, без retry: 421–461 и 430–470 Н·м, два и не менее
  трёх приёмов, несогласованность 42–46 кгс·м, РК 41/248/286 и РЭ 68, приоритет сборки как
  обоснование команды. SourceRef непрерывные; table quote без пропущенного заголовка.
- Контроли: F05 HTTP 200 EVIDENCE_MISSING без чисел; P0 остаётся ANOMALY_UNCONFIRMED,
  RAG=LLM=ТОиР=0; pressure HTTP 200 с обеими нормами; F01 HTTP 200 с обеими парами диапазонов
  и временными формулировками, `TKT-0001`; F04 override medium→low, rev.2→3, stale 409,
  `TKT-0002`, повтор 409. Draft и override новых LLM-вызовов не создают.
- Автоматика: 330 Python passed + 5 subtests, 39 frontend passed, typecheck/build,
  collect-only, subprocess imports 4/4 и `git diff --check` успешны. Финальные torque и
  контроли: 8 LLM calls, 1 retry; 81620 prompt + 8129 completion = 89749 total tokens,
  время LLM 60921 мс. Открытых P0/P1 в этой матрице нет; G4/commit/push не выполнялись.


## Финальная стабилизация цитат и UX 27.11.2026

- LLM-инструкции используют только числа из фактических hits; retry при неполном доказательстве
  завершается безопасным `insufficient_evidence/uncertain` без выдуманных нормативов и заявки.
  Многострочные табличные quotes разделяются только на независимо подтверждённые строки.
- Добавлена пользовательская справка с порядком работы и терминами; техническая подпись
  «Получить snapshot» заменена на «Обновить данные». Поведение восстановления и защиты от
  повторного submit сохранено.
- Перед коммитом: 337 Python passed + 5 subtests, 40 frontend passed, typecheck и production
  build успешны; `git diff --check` без ошибок.
