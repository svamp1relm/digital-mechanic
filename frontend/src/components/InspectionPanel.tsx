import type { SessionSnapshot } from '../api/types';

interface InspectionPanelProps {
  session: SessionSnapshot;
  busy: boolean;
  onResult: (result: 'matches' | 'mismatch') => void;
}

const INSPECTION_STATES: ReadonlySet<SessionSnapshot['state']> = new Set([
  'EVIDENCE_READY',
  'EVIDENCE_MISSING',
]);

export function canRecordInspection(session: SessionSnapshot, busy: boolean): boolean {
  return session.vehicle.engine_model === 'ЯМЗ-236М2'
    && session.diagnostic?.anomaly_type === 'F08'
    && INSPECTION_STATES.has(session.state)
    && !busy
    && !session.active_draft
    && !session.ticket_number;
}

export function InspectionPanel({ session, busy, onResult }: InspectionPanelProps) {
  if (session.vehicle.engine_model !== 'ЯМЗ-236М2' || session.diagnostic?.anomaly_type !== 'F08') {
    return null;
  }

  const stateAllowed = INSPECTION_STATES.has(session.state);
  const locked = !canRecordInspection(session, busy);

  return (
    <section className="panel inspection-panel" aria-labelledby="inspection-title">
      <span className="eyebrow">Результат отдельного осмотра</span>
      <h3 id="inspection-title">Проверка установочных меток</h3>
      <p>Укажите результат визуальной проверки. Измерять угол не требуется.</p>
      <div className="inspection-actions" role="group" aria-label="Результат проверки меток">
        <button className="button button-secondary" type="button" disabled={locked} onClick={() => onResult('matches')}>
          Метки совпали
        </button>
        <button className="button button-secondary" type="button" disabled={locked} onClick={() => onResult('mismatch')}>
          Метки не совпадают
        </button>
      </div>
      {!stateAllowed ? (
        <p className="button-hint">Сейчас сохранить осмотр нельзя: это доступно после подтверждения отклонения и завершения поиска инструкции, но до создания проекта.</p>
      ) : null}
      {session.inspection_result === 'matches' ? (
        <div className="notice notice-info" role="status">
          <strong>Гипотеза раннего впрыска не подтверждена.</strong>
          <span>Проверка меток завершена. Двигатель не объявляется исправным: продолжите диагностику F08 по другим причинам.</span>
        </div>
      ) : null}
      {session.inspection_result === 'mismatch' ? (
        <div className="notice notice-warning" role="status">
          <strong>Осмотр подтвердил нарушение установки угла.</strong>
          <span>Проект на регулировку можно создать только после проверки применимой процедуры из руководства. Отправка требует отдельного подтверждения.</span>
        </div>
      ) : null}
    </section>
  );
}
