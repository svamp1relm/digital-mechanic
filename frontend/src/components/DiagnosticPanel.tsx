import type { ReactNode } from 'react';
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

interface DiagnosticPanelProps {
  session: SessionSnapshot;
  children?: ReactNode;
}

export function DiagnosticPanel({ session, children }: DiagnosticPanelProps) {
  const diagnostic = session.diagnostic;
  const incompatible = session.decision_reasons.includes('ml_engine_incompatible');
  const lowConfidence = !incompatible && Boolean(
    diagnostic?.status === 'anomaly'
    && (diagnostic.confidence === null || diagnostic.confidence < 0.5),
  );

  return (
    <div className="diagnostic-stack">
      <StateNotice state={session.state} reasons={session.decision_reasons} />
      {diagnostic ? (
        <section className="panel diagnostic-panel" aria-labelledby="diagnostic-title">
          <div className="section-heading">
            <div>
              <span className="eyebrow">Результат анализа записи</span>
              <h3 id="diagnostic-title">Что обнаружено</h3>
            </div>
          </div>
          <dl className="metrics-grid metrics-grid-primary">
            <div>
              <dt>Статус</dt>
              <dd>{statusLabels[diagnostic.status] ?? valueOrMissing(diagnostic.status)}</dd>
            </div>
            <div>
              <dt>Код отклонения</dt>
              <dd>{valueOrMissing(diagnostic.anomaly_type)}</dd>
            </div>
            <div className="metric-wide">
              <dt>Название отклонения</dt>
              <dd>{valueOrMissing(diagnostic.anomaly_title)}</dd>
            </div>
            <div>
              <dt>Уверенность в результате</dt>
              <dd>{percent(diagnostic.confidence)}</dd>
              <p className="metric-note">При значении ниже 50% заявка не создаётся.</p>
            </div>
            <div>
              <dt>Качество записи</dt>
              <dd>{diagnostic.signal_quality ? qualityLabels[diagnostic.signal_quality] ?? diagnostic.signal_quality : 'Нет данных'}</dd>
            </div>
          </dl>
          {lowConfidence ? (
            <div className="confidence-warning" role="alert">
              <strong>Низкая уверенность в отклонении.</strong>
              <span>Получено: {percent(diagnostic.confidence)}; минимум для создания заявки — 50%. Рекомендуется новая проверка.</span>
            </div>
          ) : null}
          {incompatible ? (
            <div className="confidence-warning" role="alert">
              <strong>Результат анализа несовместим с карточкой машины.</strong>
              <span>Это не диагноз и не вопрос уверенности модели. Нужна повторная проверка или дефектовка для уточнения данных.</span>
            </div>
          ) : null}
        </section>
      ) : null}

      {session.explanation || session.sources.length > 0 ? (
        <section className="panel explanation-panel" aria-labelledby="explanation-title">
          <span className="eyebrow">Рекомендация и руководства</span>
          <h3 id="explanation-title">Что проверить на машине</h3>
          {session.explanation ? <p>{session.explanation}</p> : null}
          {children}
          <SourceList
            sources={session.sources}
            title="Источники рекомендации"
            emptyText="Для этой рекомендации нет ссылок на руководство."
          />
        </section>
      ) : null}

      {!session.explanation && session.sources.length === 0 ? children : null}

      {diagnostic ? (
        <details className="panel technical-details diagnostic-details">
          <summary>Технические подробности проверки</summary>
          <dl className="metrics-grid">
            <div>
              <dt>Оценка отклонения</dt>
              <dd>{percent(diagnostic.anomaly_score)}</dd>
              <p className="metric-note">Степень отличия записи от нормы; не определяет допуск к заявке.</p>
            </div>
            <div>
              <dt>Версия модели</dt>
              <dd>{valueOrMissing(diagnostic.model_version)}</dd>
            </div>
          </dl>
          {diagnostic.description ? (
            <div className="technical-description">
              <h4>Описание результата анализа</h4>
              <p className="diagnostic-description">{diagnostic.description}</p>
            </div>
          ) : null}
          {session.decision_reasons.length > 0 ? (
            <div className="technical-reasons">
              <h4>Почему система приняла такое решение</h4>
              <ul className="reason-list">
                {session.decision_reasons.map((reason) => <li key={reason}>{reason}</li>)}
              </ul>
            </div>
          ) : null}
          {session.warnings.length > 0 ? (
            <div className="technical-warnings">
              <h4>Сведения о поиске по руководствам</h4>
              <ul>{session.warnings.map((warning) => <li key={warning}>{warning}</li>)}</ul>
            </div>
          ) : null}
        </details>
      ) : null}
    </div>
  );
}
