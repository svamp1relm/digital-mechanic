# Контракт backend ↔ frontend

Это проектная спецификация для моков до реализации. В спринте FastAPI OpenAPI становится
машинно проверяемым источником схем; расхождения устраняются через оркестратора. Frontend
не использует напрямую поля ML и ТОиР заглушек.

## 1. Общие принципы

- Базовый путь: `/api`.
- Идентификаторы машин и проверок — строки из выданных данных.
- Все успешные ответы операций над сессией содержат актуальный SessionSnapshot непосредственно
  или в поле `session`, включая `state` и `revision`. Ошибки используют формат раздела 7 и
  не заменяют актуальный snapshot.
- Длительные операции синхронны для прототипа; UI показывает загрузку и не отправляет
  повторный запрос до завершения текущего.
- Время передаётся в ISO 8601 с часовым поясом.
- Неизвестные значения возвращаются как `null` и отображаются как «Нет данных», а не `0`.

## 2. Машины и проверки

### `GET /api/vehicles`

Возвращает список `Vehicle`:

| Поле | Тип | Смысл |
|---|---|---|
| `vehicle_id` | string | Идентификатор из `vehicles.json` |
| `label` | string | Отображаемое название/идентификатор машины |
| `model` | string | Модель машины |
| `engine_model` | string | Двигатель из карточки |
| `fuel` | `дизель`/`бензин`/null | Топливо из карточки; null только для совместимости со старыми данными |
| `checks` | `CheckRef[]` | Доступные проверки |

`CheckRef`: `session_id`, `checked_at`. Сортировка и подписи фиксируются после получения
файла; идентификаторы не перенумеровываются. Ошибка чтения данных — `503 DATA_UNAVAILABLE`.

## 3. Сессия и диагностика

### `POST /api/conversations`

Запрос: `{ "vehicle_id": "..." }`. Ответ `201`: SessionSnapshot в `NO_CHECK`. Backend сам
получает двигатель из карточки; клиент не задаёт его.

### `POST /api/conversations/{session_id}/diagnostics`

Запрос: `{ "session_id": "...", "expected_revision": 0 }`.

Backend получает диагностику, применяет политику и при необходимости выполняет поиск
процедуры. Ответ `200`: SessionSnapshot. На сессии допускается одна изменяющая операция;
конкурирующий запрос получает `409 OPERATION_IN_PROGRESS`. Перед commit повторно проверяется
revision, поэтому поздний ответ старой операции не перезаписывает новый результат.

После успешной смены `session_id` атомарно очищаются evidence, active_draft, подтверждение и
`ticket_number`; revision увеличивается. При технической ошибке прежний snapshot сохраняется.
Старый номер не отображается как результат новой проверки. Повтор того же `session_id` при уже
успешно загруженной текущей проверке возвращает текущий snapshot без вызова ML/RAG, очистки
draft и изменения revision. После технической ошибки повтор той же операции допустим, поскольку
прежний snapshot не изменился.

Нельзя передать чужую пару машина/проверка: backend проверяет принадлежность проверки и
существование результата у ML.

### `GET /api/conversations/{session_id}`

Возвращает актуальный SessionSnapshot для восстановления после ошибки отображения или
обновления страницы в пределах жизни backend-процесса.

UI сохраняет `conversation_id`. При `SESSION_NOT_FOUND` после перезапуска показывается: «Сессия
недоступна после перезапуска сервера; выберите машину и проверку заново». Старый submit
автоматически не повторяется, номер заявки не выдумывается.

## 4. Снимок состояния

`SessionSnapshot`:

| Поле | Тип | Смысл |
|---|---|---|
| `conversation_id` | string | Идентификатор диалога backend |
| `vehicle` | Vehicle | Выбранная машина |
| `session_id` | string/null | Текущая проверка |
| `state` | string | Состояние из architecture.md |
| `revision` | integer | Версия состояния |
| `diagnostic` | DiagnosticView/null | Нормализованные показатели |
| `explanation` | string/null | Объяснение без скрытия неопределённости |
| `sources` | SourceRef[] | Проверенные references диагностического объяснения; непустой для EVIDENCE_READY |
| `decision_reasons` | string[] | Применённые правила и причина запрета; `applicability_refusal:<reason>` отличает backend semantic refusal от собственного verdict модели |
| `warnings` | string[] | Предупреждения retrieval/OCR и шкалы score; не диагноз и не probability |
| `can_create_draft` | boolean | Производное серверного состояния |
| `active_draft` | TicketDraftView/null | Актуальный проект |
| `submit_outcome_unknown` | boolean | Внешний исход последнего submit неизвестен; сохраняется для предупреждения о дубле |
| `ticket_number` | string/null | Номер только текущей успешно отправленной проверки |
| `inspection_result` | `matches`/`mismatch`/null | Отдельный результат проверки установочных меток; не вердикт ML и не заключение Agent |

`DiagnosticView` содержит `status`, `anomaly_type`, `anomaly_title`, `anomaly_score`, `confidence`,
`signal_quality`, `description`, `model_version`. Для anomaly обязателен валидный код F01–F14;
обязательные внешней схемой заявки значения не могут быть null. Если ML допускает отсутствие
confidence при anomaly, используется `ANOMALY_UNCONFIRMED`. Отсутствие anomaly_score лишь
отключает поправку приоритета.

`SourceRef` содержит обязательные `document` и `page`, а также `quote: string/null`.
Для EvidenceItem и draft quote обязательна; для обычной ссылки в чате она может отсутствовать
только при отсутствии технических нормативов в answer. Число и единица в chat или non-applicable
answer требуют точной quote с этим значением. Document/page всё равно проверяются по реальному hit.
Служебный `chunk_id` может возвращаться для диагностики, но не редактируется клиентом.

## 5. Чат

### `POST /api/conversations/{session_id}/messages`

Запрос:

| Поле | Тип | Обязательность |
|---|---|---|
| `text` | string | да, непустой |
| `expected_revision` | integer | да |

Ответ `200`:

| Поле | Тип | Смысл |
|---|---|---|
| `message_id` | string | Идентификатор ответа |
| `answer` | string | Ответ или явное сообщение об отсутствии данных |
| `sources` | SourceRef[] | Проверенные источники именно этого ответа |
| `session` | SessionSnapshot | Актуальное состояние с прежней revision |

Сообщение не меняет машину, проверку, диагностику и revision, не делает draft устаревшим.
Команды создания/отправки из свободного текста не заменяют отдельные операции и подтверждение.

UI отображает у ответа только `sources` этого сообщения. `session.sources` относится к
диагностике, а `TicketDraftView.references` — к проекту; наборы нельзя взаимозаменять.
Для терминологических вопросов вроде «Что такое OCR?» backend может вернуть короткое общее
пояснение без RAG и с пустым `sources`; текст явно помечается как общий, а не цитата.
Процедуры, нормативы, работы и заявки всегда требуют проверенные источники.

`409 STALE_SESSION` означает, что нужно получить snapshot и повторить вопрос. Это не разрешает
автоматический повтор создания/отправки заявки.

## 6. Отдельный результат осмотра

### `POST /api/conversations/{conversation_id}/inspection-result`

Для F08 на ЯМЗ-236М2 в состояниях `EVIDENCE_READY` и `EVIDENCE_MISSING` механик фиксирует
результат проверки установочных меток:
`{ "result": "matches | mismatch", "expected_revision": 0 }`. Числовой угол не передаётся.
В других состояниях, для другого F-кода или двигателя возвращается `409 INVALID_STATE`.
UI заранее отключает обе кнопки вне двух разрешённых состояний, при busy, active draft и submitted
ticket; для недопустимого состояния показывается пояснение, обращение к API не выполняется.
Операция не меняет revision, `diagnostic.status`, anomaly F08 или заключение Agent. Результат
сохраняется в `SessionSnapshot.inspection_result` отдельно от ML и очищается при смене проверки.
После создания draft или отправки результат нельзя изменить.

При `mismatch` осмотр подтверждает нарушение установки угла, но draft создаётся только при
наличии применимых доказательств. При `matches` гипотеза раннего впрыска не подтверждена:
проверка меток завершена, двигатель не объявляется исправным, диагностика F08 продолжается
по другим причинам. Процедура регулировки угла в этом результате не создаётся; другие
применимые причины F08 не блокируются. Submit по-прежнему требует отдельного подтверждения
актуальной revision механиком.

## 7. Проект и отправка заявки

### `POST /api/conversations/{session_id}/ticket-drafts`

Запрос: `{ "expected_revision": 0 }` с текущей revision.

Допустимо только в `EVIDENCE_READY`. Backend создаёт проект из серверной диагностики и уже
проверенного содержания без повторного вызова LLM. Session revision атомарно меняется с `N`
на `N+1`; draft и snapshot получают одно значение `N+1`.

Ответ `201`: `{ "draft": TicketDraftView, "session": SessionSnapshot }`. `session.state`
равен `DRAFT_READY`, а `draft.revision` равен `session.revision` показанного проекта.

`TicketDraftView`:

| Поле | Тип | Смысл |
|---|---|---|
| `draft_id` | string | Идентификатор проекта |
| `revision` | integer | Revision сессии и показанного проекта |
| `conversation_id` | string | Идентификатор диалога backend |
| `vehicle` | Vehicle | Машина |
| `session_id` | string | Проверка |
| `anomaly_type` | string | Код F01–F14 из диагностики |
| `anomaly_title` | string | Название из диагностики |
| `conclusion` | string | Обоснованный текст |
| `proposed_urgency` | `low / medium / high` | Предложение политики, неизменно для проекта |
| `urgency` | `low / medium / high` | Финальный выбор механика; UI показывает русское название |
| `urgency_overridden` | boolean | Финальный выбор отличается от предложения |
| `urgency_reason` | string | Структурированное основание предложения |
| `operations` | string[] | Непустой список |
| `spare_parts` | string[] | Может быть пустым |
| `references` | SourceRef[] | Непустой проверенный список |

### `POST /api/conversations/{session_id}/ticket-drafts/{draft_id}/urgency`

Запрос: `{ "urgency": "low|medium|high", "expected_revision": 0 }`. Допустимо только для
актуального draft в `DRAFT_READY`. Backend увеличивает revision и меняет только финальный
приоритет; proposed_urgency, operations, references, conclusion и evidence сохраняются.
LLM не вызывается. Ответ `200`: `{ "draft": TicketDraftView, "session": SessionSnapshot }`.
Старая revision и прежнее подтверждение не разрешают submit; дополнительные поля запроса
запрещены схемой. После `SUBMITTED` изменение запрещено.

### `POST /api/conversations/{session_id}/ticket-drafts/{draft_id}/submit`

Запрос: `{ "revision": 0, "confirmed": true }`. В `revision` передаётся session.revision
snapshot, на экране которого механик подтвердил проект.

Backend повторно проверяет состояние, принадлежность проекта, машину, проверку, revision,
применимость и схему. Ответ `200`: `{ "ticket_number": "...", "submitted_at": "...",
"session": ... }`.

На draft допускается один активный submit. Во время первого повтор возвращает
`409 SUBMIT_IN_PROGRESS`, ТОиР повторно не вызывается. После полученного номера —
`409 TICKET_ALREADY_SUBMITTED`. При `confirmed=false` — `400 CONFIRMATION_REQUIRED`.
Frontend не передаёт operations, spare_parts, urgency или источники для отправки.

При `STALE_SESSION` на создании или отправке автоматический повтор запрещён. UI закрывает
экран устаревшего проекта, получает snapshot и показывает актуальные state/revision/draft.
Submit разрешён только после нового явного подтверждения актуального показанного проекта;
старое `confirmed=true` не переносится.

После явно отклонённого submit проект остаётся. После сетевого сбоя, `TOIR_TIMEOUT`,
`TOIR_UNAVAILABLE` или `TICKET_ALREADY_SUBMITTED` UI сначала получает snapshot. При
`SUBMITTED` показывает сохранённый номер; при `DRAFT_READY` требует повторного подтверждения.
Автоматический retry запрещён. Если внешний исход неизвестен, ручной повтор после завершения
первой операции предупреждает о возможном дубле. Backend сохраняет этот признак в
`SessionSnapshot.submit_outcome_unknown` до успешной отправки или смены проверки. Frontend
восстанавливает его после перезагрузки и включает предупреждение сразу после спорного submit,
даже если последующий GET snapshot временно недоступен.

## 8. Ошибки

Единый ответ:

| Поле | Тип | Смысл |
|---|---|---|
| `error.code` | string | Стабильный машинный код |
| `error.message` | string | Понятное сообщение пользователю |
| `error.retryable` | boolean | Можно ли повторить операцию; не разрешает авто-submit |
| `error.details` | object/null | Безопасная техническая информация |

| HTTP | Примеры кодов |
|---|---|
| 400 | `VALIDATION_ERROR`, `CONFIRMATION_REQUIRED` |
| 404 | `SESSION_NOT_FOUND`, `VEHICLE_NOT_FOUND`, `CHECK_NOT_FOUND`, `DRAFT_NOT_FOUND` |
| 409 | `STALE_SESSION`, `INVALID_STATE`, `OPERATION_IN_PROGRESS`, `SUBMIT_IN_PROGRESS`, `TICKET_ALREADY_SUBMITTED` |
| 422 | `TICKET_VALIDATION_FAILED`, `TOIR_REJECTED` (явный отказ 400/404 до создания), `EVIDENCE_INVALID` |
| 502 | `ML_BAD_RESPONSE`, `LLM_BAD_RESPONSE`, `TOIR_BAD_RESPONSE` |
| 503 | `DATA_UNAVAILABLE`, `RAG_UNAVAILABLE`, `LLM_UNAVAILABLE`, `ML_UNAVAILABLE`, `TOIR_UNAVAILABLE` |
| 504 | `ML_TIMEOUT`, `LLM_TIMEOUT`, `TOIR_TIMEOUT` |

Исчерпание фиксированного набора retrieval-запросов без кандидатов или корректный
`insufficient_evidence` — штатное `EVIDENCE_MISSING`, не 5xx. Единичный пустой retrieval не
прекращает оставшиеся попытки.
Сбой индекса — `RAG_UNAVAILABLE`. Нарушение схемы Agent или первичной проверки его ссылок —
`LLM_BAD_RESPONSE`. `EVIDENCE_INVALID` используется при повторной проверке сохранённого draft.
Технические ошибки сохраняют последний корректный state/revision.

## 9. Контрактные сценарии

- Мок frontend и реальный backend возвращают одинаковые обязательные поля.
- `EVIDENCE_READY → draft → сообщение чата → submit` проходит без ложного `STALE_SESSION`.
- Параллельные submit одного draft не вызывают ТОиР дважды на уровне приложения.
- Поздний ответ старой диагностики не меняет новую проверку.
- UI не полагается на `can_create_draft=true` вне `EVIDENCE_READY`.
- Все ошибки имеют единый формат и не содержат stack trace или секреты.
- Изменение проверки во время показа старого проекта приводит к `409`, а не отправке.
- После `STALE_SESSION` требуется новое подтверждение актуального проекта.
- Старые/неизвестные поля внешних заглушек не протекают во frontend-контракт.
