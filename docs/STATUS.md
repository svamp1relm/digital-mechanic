# Статус digital_mechanic

## Текущее состояние

- Проектирование продукта и ролей завершено; исходные файлы `01`–`05` неизменяемы.
- ParallelOS интегрирован через `tools/pao_hackathon.py` без изменения его исходников.
- Профиль `hackathon/pao_profile.json` описывает G0–G4, четыре роли и `max_parallel=2`.
- Добавлены run_id/terminal gates, baseline/re-baseline, approvals с digest, batch evidence,
  backup, partial/exit4 handling, defect notes и полная ручная G4-матрица.
- G0 принят: фактические контракты и документы подтверждены, baseline зафиксирован,
  OCR Tesseract 5.5.4 с русским языком проверен. G1 выполняется через ParallelOS
  `pao-31562437a760`; backend+agent и RAG запущены, frontend и QA в очереди.
- Заказчик подтвердил 26.11.2026: поиск запчастей, поставщиков, цен и наличия не делаем;
  `spare_parts` в заявке остаётся только из руководств и может быть пустым.
- Форма сдачи сохранена в `docs/submission_form.md`: видео до 3 минут, публичный
  репозиторий, URL стенда и облачный расчёт стоимости одного запроса.
- Получен шаблон `ИИкузница — калькулятор экономики решения.xlsx`; структура проверена,
  фактический расчёт будет выполнен после выбора модели и замера токенов на демо.
- Создан общий план `MASTER_PLAN.md` и PDF `Вопросы_организаторам.pdf`; исходник вопросов
  находится в `docs/organizer_questions.md`. PDF обновлён: подтверждённые ответы вынесены
  в отдельный блок, из списка на отправку они исключены.
- Создан публичный репозиторий https://github.com/svamp1relm/digital-mechanic;
  baseline-коммит и push выполняются после завершения G1.
- Подтверждено ограничение авторских прав: заводские PDF и RAG-индексы/тексты не попадают
  в Git; база знаний хранится отдельно с ограниченным доступом (`docs/data_governance.md`).
- Подтверждено: стенд обязателен и разворачивается на VPS за свои средства с постоянной
  работой; видео — до 3 минут.
- TDD-цикл `docs/cycles/20261126_0105_hackathon-parallelos.md`: REVIEW завершён, COMMIT не выполнялся.

## Проверки

- ParallelOS: 190 passed, 1 opt-in skipped; Ruff passed.
- Адаптер: 23 unittest tests passed; coverage 85% (минимум 80%); Ruff check/format passed.
- Реальный ParallelOS CLI: `validate` проходит.
- G1 manifest принят неизменённым `parallel_agentic_os.manifest.load_manifest`.
- G0 корректно PENDING: отсутствуют vehicles.json, stubs, шесть PDF и заполненные внешние контракты.
- Попытка `run g1` без принятого G0 блокируется до backup и Kimi-сессий.
- Независимый quality-gate после исправлений: PASS, открытых замечаний нет.
- Реальные Kimi smoke-tests не запускались; end-to-end сессии остаются непроверенными до opt-in.
