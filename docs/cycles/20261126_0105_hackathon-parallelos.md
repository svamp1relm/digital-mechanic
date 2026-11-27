---
feature: hackathon-parallelos-integration
cycle: 20261126_0105_hackathon-parallelos
phase: DONE
created: 2026-11-26 01:05
updated: 2026-11-27 18:49
---

# Hackathon ParallelOS Integration

## Scope Definition

### In Scope
- [ ] Python-адаптер внутри `digital_mechanic`, использующий существующий ParallelOS CLI без изменения его исходников.
- [ ] Единый профиль фаз G0–G4 с ролями backend-agent, RAG, frontend и QA, `max_parallel=2` и непересекающимися зонами записи.
- [ ] Генерация совместимых manifests, preflight предыдущей фазы, run/status/export и автоматические проверки.
- [ ] Проверка неизменности файлов `01`–`05`, входных материалов G0 и явное отделение автоматических проверок от ручной приёмки.
- [ ] Unit/contract tests через fake CLI без реальных Kimi-сессий и расхода квоты.
- [ ] Документация запуска на этом компьютере и переносимая конфигурация через переменные окружения.

### Out of Scope
- Изменения `/home/eleazar/kimi_parallel_os` (пользователь разрешил менять только наш проект).
- GUI, автоматический merge/commit/push/retry и автоматическое раскрытие секретов.
- Доказательство смыслового качества RAG/заявок или полной готовности G4 одними автоматическими проверками.
- Обязательные worktrees: текущий проект пока не является Git-репозиторием.
- Реальный smoke с расходом квоты до отдельного решения пользователя.

### Files to Change (target: 10 or less)
- `tools/pao_hackathon.py` (new)
- `tools/tests/test_pao_hackathon.py` (new)
- `hackathon/pao_profile.json` (new)
- `docs/parallelos.md` (new)
- `docs/STATUS.md` (new)
- `.gitignore` (new)
- `README.md` (edit)
- `docs/cycles/20261126_0105_hackathon-parallelos.md` (new)

## Environment

### Scope
- Layer: Backend / Python CLI.
- Plugin: tdd-python.
- Risk: 40 (WARN): локальная архитектурная интеграция без нового внешнего API или изменения БД.

### Runtime
- Language: Python 3.14.8 на машине интеграции; адаптер использует только stdlib и Python >=3.12, совместимый с ParallelOS.
- ParallelOS: `/home/eleazar/kimi_parallel_os`, существующий CLI 0.1.0, исходники не изменяются.

### Dependencies (key packages)
- Kimi Code CLI: 2.7.2.
- ParallelOS: 190 passed, 1 opt-in skipped; Ruff passed на момент разведки.
- Adapter tests: unittest, fake CLI; никаких новых runtime dependencies.

### Risk Interview
- Alternatives: выбран тонкий адаптер вместо глубокой переработки или конфигурации без проверок.
- Impact: пользователь разрешил изменять только `digital_mechanic`.
- Errors: preflight не запускает следующую фазу при провале предыдущей; реальные сессии не используются в тестах.

## Context & Dependencies

### Reference Documents
- `docs/architecture.md`, `docs/policies.md`, `docs/contracts/`, `docs/acceptance.md` — содержание задач и gates.
- `roles/` — владельцы зон и ограничения.
- `/home/eleazar/kimi_parallel_os/README.md` — существующий CLI и ограничения.
- `/home/eleazar/kimi_parallel_os/src/parallel_agentic_os/manifest.py` — фактический manifest v1.

### Dependent Features
- G0 зависит от выданных PDF, vehicles.json, stubs и реальных внешних контрактов.
- G1–G4 зависят от предыдущих проверок; ручные пункты не подменяются exit code.

## Test List

### DONE
- [x] TC-01: профиль G0–G4 загружается, неизвестные поля и неправильные зоны отклоняются.
- [x] TC-02: SHA-256 исходных `01`–`05` проверяется; изменение любого файла блокирует запуск.
- [x] TC-03: G0 требует vehicles.json, stubs, шесть PDF и отсутствие незаполненных внешних контрактов.
- [x] TC-04: manifest содержит динамический project, max_parallel=2, ожидаемые задачи/пути/prompt и только поля ParallelOS v1.
- [x] TC-05: при провале предыдущего gate run не вызывает CLI и не создаёт новую сессию.
- [x] TC-06: успешный run атомарно сохраняет manifest и вызывает CLI с ожидаемыми argv, включая --detach --json.
- [x] TC-07: verify выполняет тестовую команду и возвращает failure при ненулевом коде; stderr не подменяется ложным успехом.
- [x] TC-08: G4 сообщает ручные проверки и не объявляет смысловую приёмку доказанной.
- [x] TC-09: status/export пробрасываются существующему CLI без запуска задач.
- [x] TC-10: фактический сгенерированный manifest принимается неизменённым ParallelOS load_manifest.
- [x] TC-11: running/failed/unknown предыдущего run блокируют следующую фазу; только completed attempts допускают manual approval и переход.
- [x] TC-12: approve требует известный check ID, by/evidence/version; GATE остаётся PENDING до всех ручных пунктов.
- [x] TC-13: повторный run активной/принятой фазы запрещён; failure требует acknowledgement; snapshots не перезаписываются.
- [x] TC-14: baseline обнаруживает изменение/удаление/добавление vehicles/PDF/stubs после G0; полный read-only backup создаётся до run, а ручной diff/restore возможен.
- [x] TC-15: G0/G4 verify-only не создают пустой manifest и не вызывают run CLI.
- [x] TC-16: запуск из другого cwd разрешает paths от project-root; ошибка содержит phase/check/expected/actual/path/hint без traceback.
- [x] TC-17: run печатает manifest path и готовые status/export/verify команды; status по phase использует сохранённый run_id.

### DISCOVERED
(none)

## Implementation Notes

### Goal
Интегрировать существующий ParallelOS в наш 48-часовой workflow, сохранив его ядро неизменным и добавив проектные фазы, профиль и проверки готовности.

### Background
ParallelOS уже предоставляет надёжные process/session lifecycle, manifest v1, workspace leases и recovery, но не знает наши фазы и контракты. Пользователь разрешил менять только `digital_mechanic`, поэтому адаптер строится как отдельный stdlib Python CLI, который вызывает существующий `/home/eleazar/kimi_parallel_os/.venv/bin/parallel-agents`. Путь можно переопределить через `PARALLEL_AGENTS`.

### Design Approach
`hackathon/pao_profile.json` хранит profile version 1, max_parallel=2, SHA-256 неизменяемых файлов и фазы G0–G4. Для каждой task профиль содержит id, prompt и allowed_paths; адаптер добавляет динамический absolute project и формирует только поля ParallelOS manifest v1. Задачи backend-agent, rag, frontend и qa имеют непересекающиеся зоны. Общие contracts/README/root manifests остаются у оркестратора.

`tools/pao_hackathon.py` предоставляет `validate`, `manifest`, `run`, `status`, `export`, `verify` и `approve`. Все относительные пути и test command разрешаются от явного `--project-root`, по умолчанию от родителя `tools/`, независимо от cwd. ParallelOS CLI выбирается через `PARALLEL_AGENTS`, затем profile; `validate` проверяет binary/help и поддерживаемые команды до создания сессий.

G0 и G4 являются verify-only: пустой ParallelOS manifest не создаётся, run возвращает понятную ошибку. Для G1–G3 каждый snapshot получает уникальное имя и SHA-256, не перезаписывается. State в `.pao/state.json` связывает phase, run_id, manifest hash, backup и попытки. После foreground/detached run адаптер читает `status RUN_ID --json`; следующая фаза допускается только когда все attempts предыдущего run completed. Running/failed/unknown блокируют переход; unknown сначала требует stop/resolve и подтверждения отсутствия живых attempts. Повторный run активной/принятой фазы запрещён; новый run после failure требует явного dirty-workspace acknowledgement и никогда не заменяет ParallelOS stop/resolve/retry. Проверка состояния и запуск защищаются per-phase `fcntl.flock`, исключающим два одновременных run одной фазы.

Verify разделяет `automatic`, `run` и `manual`. Общие automatic checks: хеши `01`–`05`, required paths и настроенная test command. G0 дополнительно требует vehicles.json, stubs, шесть PDF и заполненные внешние контракты; после первого automatic pass сохраняет SHA-256 vehicles/PDF/stubs в `.pao/input_baseline.json`. Последующие verify обнаруживают изменение/удаление/добавление защищённых входов. Строковый marker является лишь эвристикой: G0 требует ручного подтверждения реальных OpenAPI/ответов и document IDs.

Каждая фаза содержит acceptance IDs и manual checks. `approve PHASE --check ID --by ... --evidence ... --version ...` принимает только ID из профиля и сохраняет человека, время, доказательство и версию. Итог выводится как AUTOMATED=PASS/FAIL, RUN=..., MANUAL=x/y, GATE=PENDING/ACCEPTED. Следующая фаза требует GATE=ACCEPTED предыдущей. Автоматический PASS никогда не выдаётся за смысловую или полную приёмку.

Перед реальным run создаётся локальный snapshot всего проекта в `.pao/backups`, включая data/stubs и исключая только `.git`, `.pao` и caches. После копирования backup переводится в read-only (dirs 0500/files 0400), чтобы снизить риск случайного изменения; это не OS sandbox, поэтому manifest и agents считаются trusted. Путь к исходной копии сохраняется, ручной diff/restore проверяется тестом; автоматическое восстановление запрещено. `.pao`, state, evidence и backups получают owner-only permissions. Секреты запрещены в prompts, входах и evidence; prompt виден через argv, а raw logs/Kimi sessions могут содержать чувствительный вывод и не выводятся адаптером. `status/export` принимают run_id или однозначную phase и пробрасываются CLI. Run печатает manifest path и готовые команды status/export/verify.

Ошибки оператора не содержат traceback и включают phase/check, expected/actual, path и одно действие. Тесты используют временные roots и fake CLI, включая running/failed/unknown status, поэтому quota не расходуется. Бесплатная интеграция проверяет реальный binary/help и load_manifest. Отдельный opt-in real Kimi smoke остаётся вне автоматического suite и явно отмечается как непроверенный до согласия пользователя.

## Progress Log

### 2026-11-26 01:05 - INIT
- Пользователь выбрал тонкий hackathon-слой, только наш проект, Backend/Python.
- Существующий цикл ParallelOS находится в REVIEW и не блокирует новый.
- Hooks в `~/.claude/settings.json` не настроены; глобальные настройки не изменяются.
- Создан новый Cycle doc и минимальный `docs/STATUS.md`.

### 2026-11-26 01:05 - PLAN
- Сформирован адаптер без изменений ParallelOS, профиль фаз и первичный Test List.
- plan-review BLOCK (max score 96): отсутствовали связь gate с terminal run, фиксация ручных приёмок, baseline входов, идемпотентность и rollback.
- В PLAN добавлены run_id/manifest hash, completed attempts, approve/evidence, input hashes, unique snapshots, backup, явные ошибки и тесты running/failed/unknown.
- Повторный risk review: замечаний нет; architecture/product/usability reviewers подтвердили закрытие блокеров. PLAN принят.

### 2026-11-26 01:05 - RED
- Начато написание failing tests до реализации адаптера.
- `python -m unittest discover -s tools/tests -v`: ожидаемый ModuleNotFoundError для tools.pao_hackathon.

### 2026-11-26 01:05 - GREEN
- Добавлены stdlib adapter, профиль G0–G4, manifest generation, state/locks, approvals, baseline и backup.
- 13 unittest tests passed. Исправлен реальный CLI validate.

### 2026-11-26 01:05 - REFACTOR
- Форматирование Ruff, executable bit и очистка read-only test backups; warnings устранены.
- 13 tests, Ruff check и format check проходят.
- Реальный ParallelOS load_manifest принял G1 manifest с 4 задачами и max_parallel=2.

### 2026-11-26 01:05 - REVIEW
- Обновлены README, docs/parallelos.md и docs/STATUS.md. Реальные Kimi sessions не запускались.
- Первый quality-gate BLOCK: exit4/partial, stale approvals, G4 bypass, G0 baseline, symlink, acceptance IDs и CLI errors.
- Добавлены regression tests и исправления: terminal run tracking, latest attempts, state digest/supersede/batch, re-baseline, containment, evidence files, defect notes и полная G4-матрица.
- Повторные correctness/performance/security/guidelines/product/usability reviews: открытых замечаний нет.

### 2026-11-26 10:16 - REVIEW Complete
- 23 unittest tests passed; coverage 85%; Ruff check и format check passed.
- Реальный ParallelOS CLI validate и load_manifest passed; G0 без входных материалов корректно PENDING.
- quality-gate PASS. Реальный Kimi smoke не выполнялся; это явно оставленное ограничение проверки.
- Коммит не выполнялся.

### 2026-11-27 18:49 - COMMIT
- Пользователь запросил коммит и push актуальной системы в GitHub.
- Перед коммитом: 337 Python passed + 5 subtests, 40 frontend passed, typecheck и production
  build успешны.

---

## Next Steps

1. [Done] INIT
2. [Done] PLAN
3. [Done] RED
4. [Done] GREEN
5. [Done] REFACTOR
6. [Done] REVIEW
7. [Done] COMMIT по отдельному решению пользователя
