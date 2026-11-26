import type { SessionState } from '../api/types';

const content: Record<SessionState, { eyebrow: string; title: string; text: string; tone: string }> = {
  NO_CHECK: {
    eyebrow: 'Проверка не загружена',
    title: 'Выберите запись для анализа',
    text: 'Машина и двигатель уже определены. Получите результат выбранной акустической проверки.',
    tone: 'neutral',
  },
  NORMAL: {
    eyebrow: 'Отклонений нет',
    title: 'Акустическая картина в норме',
    text: 'Заявка не создаётся. Продолжайте штатное обслуживание и наблюдение.',
    tone: 'success',
  },
  RETRY_REQUIRED: {
    eyebrow: 'Нужна новая запись',
    title: 'Результат нельзя использовать',
    text: 'Выберите другую акустическую проверку. Повторное получение этого результата не создаёт новую запись.',
    tone: 'danger',
  },
  ANOMALY_UNCONFIRMED: {
    eyebrow: 'Низкая уверенность',
    title: 'Отклонение не подтверждено',
    text: 'Проведите новую проверку в менее шумных условиях. Текущие данные не разрешают создать заявку.',
    tone: 'warning',
  },
  EVIDENCE_MISSING: {
    eyebrow: 'Недостаточно доказательств',
    title: 'Применимая инструкция не найдена',
    text: 'Рекомендована дефектовка. Проект и отправка заявки недоступны без процедуры для этого двигателя.',
    tone: 'warning',
  },
  EVIDENCE_READY: {
    eyebrow: 'Доказательства проверены',
    title: 'Можно подготовить проект заявки',
    text: 'Проверьте объяснение и источники. Проект будет создан из уже проверенных данных без нового диагноза.',
    tone: 'accent',
  },
  DRAFT_READY: {
    eyebrow: 'Требуется решение механика',
    title: 'Проект готов к проверке',
    text: 'Сверьте машину, проверку, работы и источники. Отправка возможна только после явного подтверждения.',
    tone: 'accent',
  },
  SUBMITTED: {
    eyebrow: 'Заявка принята',
    title: 'Результат сохранён',
    text: 'Номер относится только к текущей проверке. Повторная отправка этого проекта запрещена.',
    tone: 'success',
  },
};

export function StateNotice({ state }: { state: SessionState }) {
  const item = content[state];
  return (
    <section className={`state-notice state-${item.tone}`} aria-live="polite" data-state={state}>
      <span className="state-mark" aria-hidden="true" />
      <div>
        <span className="eyebrow">{item.eyebrow}</span>
        <h2>{item.title}</h2>
        <p>{item.text}</p>
      </div>
      <code className="state-code">{state}</code>
    </section>
  );
}
