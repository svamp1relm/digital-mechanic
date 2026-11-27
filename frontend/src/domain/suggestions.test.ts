import { describe, expect, it } from 'vitest';
import { buildChatSuggestion } from './suggestions';
import type { SessionSnapshot } from '../api/types';

function session(code: string | null, title = 'Коробка передач'): SessionSnapshot {
  return {
    conversation_id: 'conversation-1',
    vehicle: {
      vehicle_id: 'vehicle-1',
      label: 'Тестовая машина',
      model: 'Модель',
      engine_model: 'ЯМЗ-236М2',
      checks: [],
    },
    session_id: 'S-0001',
    state: 'EVIDENCE_MISSING',
    revision: 1,
    diagnostic: {
      status: 'anomaly',
      anomaly_type: code,
      anomaly_title: code ? title : null,
      anomaly_score: 0.73,
      confidence: 0.58,
      signal_quality: 'warning',
      description: 'Шум',
      model_version: 'mock-v1',
    },
    explanation: null,
    sources: [],
    decision_reasons: [],
    warnings: [],
    can_create_draft: false,
    active_draft: null,
    ticket_number: null,
  };
}

describe('контекстная подсказка для чата', () => {
  it('связывает F07 с шумом на нейтрали и выжатым сцеплением', () => {
    expect(buildChatSuggestion(session('F07'))).toEqual({
      label: 'Почему шум исчезает при выжатом сцеплении?',
      question: 'Почему шум за картером маховика слышен на нейтральной передаче и исчезает при выжатом сцеплении? Как проверить коробку передач и привод сцепления по руководству ЯМЗ-236М2?',
    });
  });

  it('формулирует F05 как вопрос о стуке генератора и проверке подшипника', () => {
    const suggestion = buildChatSuggestion(session('F05'));
    expect(suggestion?.label).toBe('Почему стучит и гудит генератор на холостом ходу?');
    expect(suggestion?.question).toContain('подшипник и привод генератора');
  });

  it('использует двигатель машины в вопросе', () => {
    expect(buildChatSuggestion(session('F01'))?.question).toContain('по руководству ЯМЗ-236М2');
  });

  it('не предлагает вопрос без кода аномалии', () => {
    expect(buildChatSuggestion(session(null))).toBeNull();
    expect(buildChatSuggestion(null)).toBeNull();
  });
});
