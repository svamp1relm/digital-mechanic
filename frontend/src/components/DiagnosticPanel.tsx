import type { SessionSnapshot } from '../api/types';
import { SourceList } from './SourceList';
import { StateNotice } from './StateNotice';

const statusLabels: Record<string, string> = {
  normal: 'Норма',
  anomaly: 'Обнаружено отклонение',
  recording_error: 'Ошибка записи',
};

const qualityLabels: Record<string, string> = {
  good: 'Хорошее',
  bad: 'Непригодное',
  noisy: 'С помехами',
};

function valueOrMissing(value: string | number | null): string {
  return value === null || value === '' ? 'Нет данных' : String(value);
}

function percent(value: number | null): string {
  return value === null ? 'Нет данных' : `${Math.round(value * 100)}%`;
}

export function DiagnosticPanel({ session }: { session: SessionSnapshot }) {
  const diagnostic = session.diagnostic;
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

      {session.explanation ? (
        <section className="panel explanation-panel" aria-labelledby="explanation-title">
          <span className="eyebrow">Объяснение и руководства</span>
          <h3 id="explanation-title">Что проверить дальше</h3>
          <p>{session.explanation}</p>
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
