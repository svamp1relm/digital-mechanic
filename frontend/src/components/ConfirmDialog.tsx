import { useEffect, useRef } from 'react';
import type { SessionSnapshot } from '../api/types';

interface ConfirmDialogProps {
  open: boolean;
  session: SessionSnapshot | null;
  confirmed: boolean;
  busy: boolean;
  duplicateWarning: boolean;
  onConfirmedChange: (confirmed: boolean) => void;
  onCancel: () => void;
  onSubmit: () => void;
}

export function ConfirmDialog({
  open,
  session,
  confirmed,
  busy,
  duplicateWarning,
  onConfirmedChange,
  onCancel,
  onSubmit,
}: ConfirmDialogProps) {
  const ref = useRef<HTMLDialogElement>(null);
  const draft = session?.active_draft;

  useEffect(() => {
    const dialog = ref.current;
    if (!dialog) return;
    if (open && !dialog.open) dialog.showModal();
    if (!open && dialog.open) dialog.close();
  }, [open]);

  return (
    <dialog
      ref={ref}
      className="confirm-dialog"
      aria-labelledby="confirm-title"
      onCancel={(event) => {
        event.preventDefault();
        if (!busy) onCancel();
      }}
      onClose={() => {
        if (open && !busy) onCancel();
      }}
    >
      {draft && session ? (
        <div className="dialog-content">
          <span className="eyebrow">Последний шаг · revision {session.revision}</span>
          <h2 id="confirm-title">Подтвердить отправку в ТОиР?</h2>
          <p>После принятия заявки повторная отправка этого проекта будет запрещена.</p>
          <dl className="confirm-summary">
            <div><dt>Машина</dt><dd>{draft.vehicle.label}</dd></div>
            <div><dt>Проверка</dt><dd><code>{draft.session_id}</code></dd></div>
            <div><dt>Отклонение</dt><dd>{draft.anomaly_type} · {draft.anomaly_title}</dd></div>
          </dl>
          {duplicateWarning ? (
            <div className="inline-warning" role="alert">
              Предыдущий внешний исход неизвестен. Ручной повтор может создать дубликат, если ТОиР всё же приняла заявку.
            </div>
          ) : null}
          <label className="confirmation-check">
            <input
              type="checkbox"
              checked={confirmed}
              onChange={(event) => onConfirmedChange(event.target.checked)}
              disabled={busy}
              autoFocus
            />
            <span>Я проверил именно этот проект, машину, проверку и revision {draft.revision}.</span>
          </label>
          <div className="dialog-actions">
            <button className="button button-ghost" type="button" onClick={onCancel} disabled={busy}>Вернуться к проекту</button>
            <button className="button button-primary" type="button" onClick={onSubmit} disabled={!confirmed || busy}>
              {busy ? 'Отправляю один раз…' : 'Подтвердить и отправить'}
            </button>
          </div>
          {busy ? <p className="muted" role="status">Не закрывайте окно и не отправляйте повторно. После спорного результата сначала восстановим состояние.</p> : null}
        </div>
      ) : null}
    </dialog>
  );
}
