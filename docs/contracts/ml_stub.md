# Контракт Mock ML и нормализованной диагностики

Источник: `stubs/openapi_ml.json`, `stubs/mock_ml/app.py`, `stubs/README.md` и ТЗ v6,
раздел 5. Проверено реальными HTTP-вызовами 26.11.2026.

## 1. Внешний контракт

- Base URL: `http://127.0.0.1:8001` (меняется через `MOCK_ML_URL`).
- `POST /diagnose`.
- Health: `GET /health`.
- OpenAPI: `stubs/openapi_ml.json`.
- Запрос:

```json
{
  "vehicle_id": "M333YK47",
  "session_id": "S-0005"
}
```

Ответ `200`:

```json
{
  "vehicle_id": "M333YK47",
  "session_id": "S-0005",
  "status": "anomaly",
  "anomaly_type": "F08",
  "anomaly_title": "Дизельная топливоподача",
  "anomaly_score": 0.76,
  "confidence": 0.73,
  "signal_quality": "good",
  "description": "Жёсткая работа с резким стуком в цилиндрах, дымный выхлоп",
  "model_version": "mock-v1"
}
```

Допустимые значения:

| Поле | Правило |
|---|---|
| `status` | `normal`, `anomaly`, `check_failed` |
| `anomaly_type` | F01–F14 или `null`; при `normal` и `check_failed` — `null` |
| `anomaly_title` | Название из `fault_types.json` или `null` |
| `anomaly_score` | 0..1 или `null`; при `check_failed` — `null` |
| `confidence` | 0..1 или `null`; при `check_failed` — `null` |
| `signal_quality` | `good`, `warning`, `bad`; при `check_failed` — `bad` |
| `description` | Текст признаков от модели |
| `model_version` | `mock-v1` |

Ошибки: 404 — неизвестная машина/проверка или проверка другой машины; 422 — схема
запроса; 400 — тело не разобрано, обычно кодировка. Аудио и модель двигателя в
запрос/ответ не входят. Двигатель берётся только из `vehicles.json`.

## 2. Внутренняя модель `Diagnostic`

Имена совпадают с Mock ML, чтобы не плодить маппинги:

| Поле | Тип | Правило |
|---|---|---|
| `vehicle_id` | string | Из выбранной машины |
| `session_id` | string | Существует у этой машины |
| `status` | `normal / anomaly / check_failed` | Нормализуется напрямую |
| `anomaly_type` | string/null | F01–F14; обязателен при `anomaly` |
| `anomaly_title` | string/null | Из ответа ML |
| `anomaly_score` | number/null | Не отменяет `status`; используется для приоритета после калибровки |
| `confidence` | number/null | При `anomaly` и `null` — `ANOMALY_UNCONFIRMED` |
| `signal_quality` | `good / warning / bad` | `bad` имеет приоритет над остальными полями |
| `description` | string | Описание признаков для объяснения и поиска |
| `model_version` | string | Версия модели |
| `raw` | object | Только внутренняя диагностика/тесты; frontend не нужен |

`warning` означает запись с помехами и сниженную уверенность. Неизвестные статус,
quality или тип F-кода дают `ML_BAD_RESPONSE`, а не `normal`.

## 3. Правила адаптера

1. Машина и `session_id` проверяются до интерпретации результата.
2. HTTP 200 с неожиданной схемой — `ML_BAD_RESPONSE`.
3. Таймаут, недоступность и невалидный JSON различаются.
4. Повтор уже загруженной проверки идемпотентен и не очищает draft.
5. Модель двигателя берётся только из карточки машины.
6. Retry допустим только для безопасного чтения с ограничением и таймаутом.
7. Неизвестное `anomaly_type` при `normal`/`check_failed` не должно приводить к заявке.

## 4. Проверенные примеры

- `M333YK47 / S-0005`: anomaly F08, score 0.76, confidence 0.73, good.
- `M739BA198 / S-0103`: anomaly F01, score 0.56, confidence 0.48, warning.
- `P456AT178 / S-0003`: check_failed; anomaly fields и score/confidence — null, bad.

## 5. Обязательные контрактные тесты

- Все 195 ответов совпадают с `vehicles.json` и имеют ожидаемые поля.
- Каждый реальный статус/quality корректно нормализуется.
- `bad` имеет приоритет над остальными полями.
- Неизвестный статус/quality/F-код отклоняется явно.
- `normal` без F-кода не вызывает ошибку; `anomaly` без F-кода вызывает ошибку.
- Проверка другой машины и неизвестный `session_id` отклоняются.
- Значения ниже/равно/выше принятого confidence-порога покрыты тестами.
- Аудио не передаётся, двигатель из ML не ожидается.
