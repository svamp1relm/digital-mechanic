import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import type { SessionSnapshot } from '../api/types';
import { InspectionPanel } from './InspectionPanel';

const baseSession: SessionSnapshot = {
  conversation_id: 'conversation-inspection',
  vehicle: {
    vehicle_id: 'M333YK47',
    label: 'Тестовая машина',
    model: 'Тест',
    engine_model: 'ЯМЗ-236М2',
    fuel: 'дизель',
    checks: [],
  },
  session_id: 'S-0005',
  state: 'EVIDENCE_READY',
  revision: 1,
  diagnostic: {
    status: 'anomaly',
    anomaly_type: 'F08',
    anomaly_title: 'Дизельная топливоподача',
    anomaly_score: 0.76,
    confidence: 0.73,
    signal_quality: 'good',
    description: 'Стук и дымный выхлоп',
    model_version: 'mock-v1',
  },
  explanation: null,
  sources: [],
  decision_reasons: [],
  warnings: [],
  can_create_draft: true,
  active_draft: null,
  submit_outcome_unknown: false,
  ticket_number: null,
  inspection_result: null,
};

describe('Осмотр установочных меток', () => {
  it('сохраняет оба исхода без ввода угла и без submit', async () => {
    const onResult = vi.fn();
    const user = userEvent.setup();
    const { rerender } = render(
      <InspectionPanel session={baseSession} busy={false} onResult={onResult} />,
    );
    expect(screen.queryByRole('textbox')).not.toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Метки не совпадают' }));
    expect(onResult).toHaveBeenCalledWith('mismatch');
    rerender(
      <InspectionPanel
        session={{ ...baseSession, inspection_result: 'mismatch' }}
        busy={false}
        onResult={onResult}
      />,
    );
    expect(screen.getByText('Осмотр подтвердил нарушение установки угла.')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Метки совпали' }));
    expect(onResult).toHaveBeenCalledWith('matches');
    rerender(
      <InspectionPanel
        session={{ ...baseSession, inspection_result: 'matches' }}
        busy={false}
        onResult={onResult}
      />,
    );
    expect(screen.getByText('Гипотеза раннего впрыска не подтверждена.')).toBeInTheDocument();
    expect(screen.getByRole('status').textContent).toBe(
      'Гипотеза раннего впрыска не подтверждена.Проверка меток завершена. Двигатель не объявляется исправным: продолжите диагностику F08 по другим причинам.',
    );
    expect(screen.queryByRole('button', { name: /отправ/i })).not.toBeInTheDocument();
  });

  it.each(['EVIDENCE_READY', 'EVIDENCE_MISSING'] as const)(
    'разрешает оба результата в состоянии %s',
    async (state) => {
      const onResult = vi.fn();
      const user = userEvent.setup();
      render(
        <InspectionPanel
          session={{ ...baseSession, state }}
          busy={false}
          onResult={onResult}
        />,
      );

      const matches = screen.getByRole('button', { name: 'Метки совпали' });
      const mismatch = screen.getByRole('button', { name: 'Метки не совпадают' });
      expect(matches).toBeEnabled();
      expect(mismatch).toBeEnabled();
      await user.click(matches);
      await user.click(mismatch);
      expect(onResult).toHaveBeenNthCalledWith(1, 'matches');
      expect(onResult).toHaveBeenNthCalledWith(2, 'mismatch');
    },
  );

  it.each(['NO_CHECK', 'RETRY_REQUIRED', 'NORMAL', 'ANOMALY_UNCONFIRMED'] as const)(
    'блокирует сохранение без вызова API в состоянии %s',
    async (state) => {
      const onResult = vi.fn();
      const user = userEvent.setup();
      render(
        <InspectionPanel
          session={{ ...baseSession, state }}
          busy={false}
          onResult={onResult}
        />,
      );

      const matches = screen.getByRole('button', { name: 'Метки совпали' });
      const mismatch = screen.getByRole('button', { name: 'Метки не совпадают' });
      expect(matches).toBeDisabled();
      expect(mismatch).toBeDisabled();
      expect(screen.getByText(/Сейчас сохранить осмотр нельзя/)).toBeInTheDocument();
      await user.click(matches);
      await user.click(mismatch);
      expect(onResult).not.toHaveBeenCalled();
    },
  );

  it('сохраняет блокировки при busy, active draft и submitted ticket', async () => {
    const onResult = vi.fn();
    const user = userEvent.setup();
    const draft: NonNullable<SessionSnapshot['active_draft']> = {
      draft_id: 'draft-inspection',
      revision: 2,
      conversation_id: baseSession.conversation_id,
      vehicle: baseSession.vehicle,
      session_id: baseSession.session_id!,
      anomaly_type: 'F08',
      anomaly_title: 'Дизельная топливоподача',
      conclusion: 'Требуется проверка по руководству.',
      proposed_urgency: 'medium',
      urgency: 'medium',
      urgency_overridden: false,
      urgency_reason: 'Проверка в ближайшее ТО.',
      operations: ['Проверить установочные метки.'],
      spare_parts: [],
      references: [],
    };
    const cases = [
      { session: baseSession, busy: true },
      {
        session: { ...baseSession, state: 'DRAFT_READY' as const, active_draft: draft },
        busy: false,
      },
      {
        session: {
          ...baseSession,
          state: 'SUBMITTED' as const,
          active_draft: draft,
          ticket_number: 'TKT-0001',
          inspection_result: 'mismatch' as const,
        },
        busy: false,
      },
    ];
    const { rerender } = render(
      <InspectionPanel session={baseSession} busy={false} onResult={onResult} />,
    );

    for (const current of cases) {
      rerender(
        <InspectionPanel
          session={current.session}
          busy={current.busy}
          onResult={onResult}
        />,
      );
      const matches = screen.getByRole('button', { name: 'Метки совпали' });
      const mismatch = screen.getByRole('button', { name: 'Метки не совпадают' });
      expect(matches).toBeDisabled();
      expect(mismatch).toBeDisabled();
      await user.click(matches);
      await user.click(mismatch);
    }
    expect(onResult).not.toHaveBeenCalled();
    expect(screen.getByText('Осмотр подтвердил нарушение установки угла.')).toBeInTheDocument();
  });

  it('не показывает панель для другого двигателя или не-F08', () => {
    const onResult = vi.fn();
    const { rerender } = render(
      <InspectionPanel session={baseSession} busy={false} onResult={onResult} />,
    );
    expect(screen.getByRole('heading', { name: 'Проверка установочных меток' })).toBeInTheDocument();

    rerender(
      <InspectionPanel
        session={{
          ...baseSession,
          vehicle: { ...baseSession.vehicle, engine_model: 'ЯМЗ-536' },
        }}
        busy={false}
        onResult={onResult}
      />,
    );
    expect(screen.queryByRole('heading', { name: 'Проверка установочных меток' })).not.toBeInTheDocument();

    rerender(
      <InspectionPanel
        session={{
          ...baseSession,
          diagnostic: { ...baseSession.diagnostic!, anomaly_type: 'F06' },
        }}
        busy={false}
        onResult={onResult}
      />,
    );
    expect(screen.queryByRole('heading', { name: 'Проверка установочных меток' })).not.toBeInTheDocument();
  });
});
