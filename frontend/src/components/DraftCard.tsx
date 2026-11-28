import type { SessionSnapshot, Urgency } from '../api/types';
import { SourceList } from './SourceList';

const urgencyLabels: Record<Urgency, string> = {
  low: 'Низкий',
  medium: 'Средний',
  high: 'Высокий',
};

const urgencyActions: Record<Urgency, string> = {
  low: 'Машина работает; узел проверяется на следующей проверке.',
  medium: 'Дефектовка планируется на ближайшее ТО; машина работает под наблюдением.',
  high: 'Рекомендуется провести дефектовку до выпуска в рейс.',
};

interface DraftCardProps {
  session: SessionSnapshot;
  onConfirm: () => void;
  onUrgencyChange: (urgency: Urgency) => void;
  busy: boolean;
}

export function DraftCard({ session, onConfirm, onUrgencyChange, busy }: DraftCardProps) {
  const draft = session.active_draft;
  if (!draft) return null;
  const submitted = session.state === 'SUBMITTED' && Boolean(session.ticket_number);

  return (
    <section className="panel draft-card" aria-labelledby="draft-title">
      <div className="section-heading">
        <div>
          <span className="eyebrow">Проверенные данные и доказательства сохранены</span>
          <h2 id="draft-title">Заявка на обслуживание</h2>
        </div>
        <span className={`urgency urgency-${draft.urgency}`}>{urgencyLabels[draft.urgency]} приоритет</span>
      </div>

      {submitted ? (
        <div className="ticket-success" role="status">
          <span>Номер заявки</span>
          <strong>{session.ticket_number}</strong>
          <p>Номер получен от сервера и сохранён для текущей проверки.</p>
        </div>
      ) : null}

      <dl className="draft-context">
        <div><dt>Машина</dt><dd>{draft.vehicle.label}</dd></div>
        <div><dt>Двигатель</dt><dd>{draft.vehicle.engine_model}</dd></div>
        <div><dt>Проверка</dt><dd><code>{draft.session_id}</code></dd></div>
        <div><dt>Отклонение</dt><dd>{draft.anomaly_type} · {draft.anomaly_title}</dd></div>
      </dl>

      <div className="draft-section">
        <h3>Заключение</h3>
        <p>{draft.conclusion}</p>
      </div>
      <div className="draft-section urgency-control">
        <h3>Приоритет</h3>
        <p>Предложение системы: {urgencyLabels[draft.proposed_urgency].toLowerCase()}.</p>
        <label htmlFor={`urgency-${draft.draft_id}`}>Итоговый приоритет по решению механика</label>
        <select
          id={`urgency-${draft.draft_id}`}
          value={draft.urgency}
          onChange={(event) => onUrgencyChange(event.target.value as Urgency)}
          disabled={busy || submitted}
        >
          {Object.entries(urgencyLabels).map(([value, label]) => (
            <option value={value} key={value}>{label}</option>
          ))}
        </select>
        <p className="urgency-action">{urgencyActions[draft.urgency]}</p>
        {draft.urgency_overridden ? <p role="status">Приоритет изменён механиком; требуется новое подтверждение.</p> : null}
      </div>
      <div className="draft-section">
        <h3>Основание предложения системы</h3>
        <p>{draft.urgency_reason}</p>
      </div>
      <div className="draft-columns">
        <div className="draft-section">
          <h3>Работы</h3>
          <ol>{draft.operations.map((operation) => <li key={operation}>{operation}</li>)}</ol>
        </div>
        <div className="draft-section">
          <h3>Запчасти</h3>
          {draft.spare_parts.length ? (
            <ul>{draft.spare_parts.map((part) => <li key={part}>{part}</li>)}</ul>
          ) : <p className="muted">Не требуются по проверенному проекту.</p>}
        </div>
      </div>

      <SourceList sources={draft.references} title="Доказательства именно этого проекта" />

      {!submitted ? (
        <div className="draft-actions">
          <p>Будет отправлен показанный проект с выбранным приоритетом. Перед отправкой вы ещё раз подтвердите машину, проверку и содержание.</p>
          <button className="button button-primary" type="button" onClick={onConfirm} disabled={busy}>
            Проверить и подтвердить
          </button>
        </div>
      ) : null}
    </section>
  );
}
