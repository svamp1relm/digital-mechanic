# ParallelOS для Digital Mechanic

## Назначение

`tools/pao_hackathon.py` — тонкий Python-адаптер между нашими фазами G0–G4 и существующим
ParallelOS. Исходники `/home/eleazar/kimi_parallel_os` не изменяются. Адаптер:

- формирует ParallelOS manifest v1 из `hackathon/pao_profile.json`;
- запускает backend-agent, RAG, frontend и QA с `max_parallel=2`;
- связывает фазу с `run_id`, manifest hash и terminal status всех attempts;
- не даёт перейти дальше при running/failed/unknown или неподтверждённой ручной приёмке;
- сохраняет доказательства approvals и хеши исходных материалов;
- создаёт read-only backup перед реальным run.

Адаптер использует только Python stdlib. Для продуктовых тестов профиль вызывает
`python -m pytest tests`; соответствующая команда должна существовать и проходить.

## Подготовка

Требуются Linux, Python 3.12+, Kimi Code CLI и существующий ParallelOS CLI. На этом компьютере
путь уже записан в профиле. На другом компьютере задайте его явно:

```bash
export PARALLEL_AGENTS=/absolute/path/to/parallel-agents
```

Проверка профиля и реального CLI без создания сессий:

```bash
python tools/pao_hackathon.py validate
```

Диагностическая генерация manifest тоже не запускает сессии:

```bash
python tools/pao_hackathon.py manifest g1 --output .pao/manifests/review-g1.json
```

`manifest` существует только для G1–G3. G0 и G4 являются verify-only и никогда не создают
пустой ParallelOS manifest.

## Короткий сценарий

### 1. G0: материалы и внешние контракты

Разместите `data/vehicles.json`, шесть PDF в `data/` и заглушки в `stubs/`. Заполните внешние
контракты по реальным OpenAPI и ответам. Затем:

```bash
python tools/pao_hackathon.py verify g0
```

При первом AUTOMATED=PASS адаптер сохраняет SHA-256 vehicles.json, PDF и stubs в
`.pao/input_baseline.json`. Изменение, удаление или добавление этих защищённых входов позже
блокирует gate во всех фазах, включая повторный G0. Внешние symlink-входы также блокируются.

Если эксперт обнаружил ошибку в исходных материалах, после их исправления задайте новый baseline
явно, а не удаляйте служебный файл вручную:

```bash
python tools/pao_hackathon.py rebaseline-g0 \
  --by "Имя эксперта" --reason "Исправлен исходный PDF" --version "corrected-baseline"
```

Причина и старый/новый хеши сохраняются в baseline history, а прежние G0 approvals инвалидируются.

Отсутствие `УТОЧНИТЬ 26.11` — только эвристика. Эксперт обязан подтвердить реальные OpenAPI,
ответы и обозначения документов:

```bash
read -r -s -p 'OpenAPI evidence: ' evidence_openapi; echo
read -r -s -p 'Document evidence: ' evidence_documents; echo
printf '%s\n' "$evidence_openapi" > g0-openapi.txt
printf '%s\n' "$evidence_documents" > g0-documents.txt
unset evidence_openapi evidence_documents
chmod 600 g0-openapi.txt g0-documents.txt

python tools/pao_hackathon.py approve g0 \
  --check G0-OPENAPI --by "Имя эксперта" \
  --evidence-file g0-openapi.txt --version "baseline"

python tools/pao_hackathon.py approve g0 \
  --check G0-DOCUMENTS --by "Имя эксперта" \
  --evidence-file g0-documents.txt --version "baseline"

python tools/pao_hackathon.py verify g0
```

GATE=ACCEPTED означает, что автоматические и ручные пункты именно этой фазы подтверждены.

### 2. G1–G3: реальные сессии

**Следующая команда запускает независимые Kimi-сессии и расходует квоту:**

```bash
python tools/pao_hackathon.py run g1 --detach
```

До запуска адаптер требует GATE=ACCEPTED предыдущей фазы, создаёт read-only backup и
уникальный manifest. Повторный run активной или принятой фазы блокируется. Unknown требует
сначала ParallelOS stop/resolve. Новый run после failure или completed+PENDING для исправлений
допускается только после ручного просмотра изменений и двух явных флагов. Exit 4 с failed/partial
JSON сохраняет run_id и не теряет историю попытки.

```bash
python tools/pao_hackathon.py run g1 --detach --force-new-run --acknowledge-dirty
```

Это новая сессия, а не автоматический ParallelOS retry.

Результат содержит run_id, manifest/backup paths и готовые команды:

```bash
python tools/pao_hackathon.py status pao-<run_id>
python tools/pao_hackathon.py export pao-<run_id>
python tools/pao_hackathon.py verify g1
```

Вместо run_id в `status`/`export` можно указать фазу: адаптер возьмёт последний записанный
run_id. Session IDs отдельных задач отображаются в `status` после их завершения.

После AUTOMATED=PASS и RUN=completed подтвердите каждый ручной пункт из `verify g1` через
`approve`, затем повторите verify. Только после GATE=ACCEPTED запускайте G2:

```bash
python tools/pao_hackathon.py run g2 --detach
```

G3 запускается аналогично после принятия G2. Для стабилизации передайте файл с подтверждёнными
дефектами, их ID, владельцами и критериями повторной проверки — он будет добавлен в prompts всех
ролей вместо общего задания «исправь ошибки»:

```bash
python tools/pao_hackathon.py run g3 --detach --notes g3-defects.md
```

После completed+PENDING разрешена новая итерация fix→retest с `--force-new-run
--acknowledge-dirty`; старые approvals инвалидируются новым run/digest.

### 3. G4: поставка

Autonomous tasks нет. `verify g4` сначала требует GATE=ACCEPTED для G3, затем проверяет
обязательные paths, входные хеши и тестовую команду. Смысловая приёмка автоматически не
засчитывается. Профиль содержит отдельные ручные ID из `docs/acceptance.md`: S/AG/RAG/T/UI/REL,
включая чистую сборку и видео. Один общий комментарий не заменяет их.

Каждый approval привязан к run_id и digest проверенного состояния. После изменения кода,
контрактов или профиля старое подтверждение становится недействительным. Для повторного
подтверждения того же состояния используйте `--supersede`; история сохраняется.

Для пакетной приёмки создайте JSON с отдельными доказательствами и правами 0600:

```json
[
  {"id": "REL-06", "evidence": "artifacts/demo-review.md", "version": "commit-or-tag"},
  {"id": "RAG-09", "evidence": "artifacts/rebuild-comparison.md", "version": "commit-or-tag"}
]
```

```bash
python tools/pao_hackathon.py approve-batch g4 --file approvals.json --by "Имя эксперта"
```

Общая проверка выполняется один раз для всего файла. Evidence не выводится повторно в stdout.

## Вывод verify

- `AUTOMATED=PASS/FAIL` — хеши, paths, PDF/контракты и test command.
- `RUN=missing/running/completed/failed/partial/unknown/not_required` — состояние связанного run; completed проверяется по текущим attempts и всем задачам manifest.
- `MANUAL=x/y` — число approvals с доказательствами.
- `GATE=PENDING` — переход запрещён, причины перечислены ниже.
- `GATE=ACCEPTED` — можно запускать следующую фазу.

Ожидаемые ошибки содержат phase/check/expected/actual/path/hint и не печатают traceback.

## Данные и восстановление

`.pao/` содержит manifests, state, approvals, baseline и backups. Каталоги получают 0700,
state/manifests — 0600. Backup включает data/stubs и после создания становится read-only
(dirs 0500, files 0400). Симлинки в рабочем проекте отклоняются до backup, чтобы не менять
права внешних целей и не терять содержимое для восстановления. Это не OS sandbox.

Восстановление только ручное: сравните текущие файлы с backup и верните выбранные файлы после
проверки. Не выполняйте автоматический reset/restore поверх непросмотренных изменений.

`allowed_paths` остаётся prompt guardrail ParallelOS, а не файловой изоляцией. Manifest и agents
должны быть trusted. Не вставляйте секреты в prompts, входные материалы или evidence: prompt
виден через argv, а raw logs и Kimi sessions могут содержать чувствительный вывод. Адаптер не
выводит environment или raw logs.

Worktrees не требуются. Общие contracts/README/root manifests меняет только оркестратор.

Заводские PDF и извлечённые RAG-тексты/индексы не коммитятся и не размещаются в открытом
репозитории. Они хранятся отдельно с ограниченным доступом, а подключение выполняется
через конфигурацию (`docs/data_governance.md`).

## Проверки адаптера

```bash
python -m unittest discover -s tools/tests -v
/home/eleazar/kimi_parallel_os/.venv/bin/ruff check tools
/home/eleazar/kimi_parallel_os/.venv/bin/ruff format --check tools
```

Тесты используют fake CLI и не расходуют квоту. Фактический manifest дополнительно проверяется
неизменённым `parallel_agentic_os.manifest.load_manifest`. Реальный end-to-end запуск Kimi
специально не выполняется без отдельного согласия пользователя и поэтому считается непроверенным
сценарием до opt-in smoke.
