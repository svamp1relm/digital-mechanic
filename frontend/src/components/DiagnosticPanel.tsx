import type { SessionSnapshot } from '../api/types';
import { SourceList } from './SourceList';
import { StateNotice } from './StateNotice';

const statusLabels: Record<string, string> = {
  normal: 'Норма',
  anomaly: 'Обнаружено отклонение',
  check_failed: 'Ошибка записи',
};

const qualityLabels: Record<string, string> = {
  good: 'Хорошее',
  bad: 'Непригодное',
  warning: 'С помехами',
};

function valueOrMissing(value: string | number | null): string {
  return value === null || value === '' ? 'Нет данных' : String(value);
}

function percent(value: number | null): string {
  return value === null ? 'Нет данных' : `${Math.round(value * 100)}%`;
}

export function DiagnosticPanel({ session }: { session: SessionSnapshot }) {
  const diagnostic = session.diagnostic;
  const confidenceWarning = session.state === 'ANOMALY_UNCONFIRMED' || Boolean(
    diagnostic?.status === 'anomaly' && diagnostic.confidence !== null && diagnostic.confidence < 0.5,
  );
  return (
    <div className="diagnostic-stack">
      <StateNotice state={session.state} />
      {diagnostic ? (
        <section className="panel diagnostic-panel" aria-labelledby="diagnostic-title">
          <div className="section-heading">
            <div>
              <span className="eyebrow">Показатели ML · не заключение из PDF</span>
              <h3 id="diagnostic-title">Данные акустической проверки</h3>
            </div>
            <span className="revision">rev. {session.revision}</span>
          </div>
          <dl className="metrics-grid">
            <div>
              <dt>Статус</dt>
              <dd>{statusLabels[diagnostic.status] ?? valueOrMissing(diagnostic.status)}</dd>
            </div>
            <div>
              <dt>Код аномалии</dt>
              <dd>{valueOrMissing(diagnostic.anomaly_type)}</dd>
            </div>
            <div className="metric-wide">
              <dt>Название аномалии</dt>
              <dd>{valueOrMissing(diagnostic.anomaly_title)}</dd>
            </div>
            <div>
              <dt>Оценка аномалии</dt>
              <dd>{percent(diagnostic.anomaly_score)}</dd>
            </div>
            <div>
              <dt>Уверенность</dt>
              <dd>{percent(diagnostic.confidence)}</dd>
            </div>
            <div>
              <dt>Качество сигнала</dt>
              <dd>{diagnostic.signal_quality ? qualityLabels[diagnostic.signal_quality] ?? diagnostic.signal_quality : 'Нет данных'}</dd>
            </div>
            <div>
              <dt>Версия модели</dt>
              <dd>{valueOrMissing(diagnostic.model_version)}</dd>
            </div>
          </dl>
          {confidenceWarning ? (
            <div className="confidence-warning" role="alert">
              <strong>Низкая уверенность в отклонении.</strong>
              <span>Получено: {percent(diagnostic.confidence)}; порог кандидата — 50%. Текущий результат не разрешает создать заявку.</span>
            </div>
          ) : null}
          {session.warnings.length > 0 ? (
            <div className="confidence-warning" role="note">
              <strong>Предупреждения поиска по руководствам.</strong>
              <ul>{session.warnings.map((warning) => <li key={warning}>{warning}</li>)}</ul>
            </div>
          ) : null}
          {diagnostic.description ? <p className="diagnostic-description">{diagnostic.description}</p> : null}
        </section>
      ) : null}

      {session.decision_reasons.length > 0 ? (
        <section className="panel reasons-panel" aria-labelledby="reasons-title">
          <span className="eyebrow">Детерминированная политика backend</span>
          <h3 id="reasons-title">Почему принято это решение</h3>
          <ul className="reason-list">
            {session.decision_reasons.map((reason) => <li key={reason}>{reason}</li>)}
          </ul>
        </section>
      ) : null}

      {session.explanation || session.sources.length > 0 ? (
        <section className="panel explanation-panel" aria-labelledby="explanation-title">
          <span className="eyebrow">Объяснение и руководства</span>
          <h3 id="explanation-title">Что проверить дальше</h3>
          {session.explanation ? <p>{session.explanation}</p> : null}
          <SourceList
            sources={session.sources}
            title="Источники диагностического объяснения"
            emptyText="Для этого объяснения нет ссылок на руководство."
          />
        </section>
      ) : null}
    </div>
  );
}
