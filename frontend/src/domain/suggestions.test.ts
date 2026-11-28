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
    submit_outcome_unknown: false,
    ticket_number: null,
    inspection_result: null,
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

  it('сохраняет соответствие кода, узла и вопроса для F01–F14', () => {
    const cases = [
      ['F01', 'Клапанный механизм', 'клапан'],
      ['F02', 'Низкое давление масла', 'давление масла'],
      ['F03', 'Перегрев, охлаждающая жидкость в масле', 'систему охлаждения'],
      ['F04', 'Ремённый привод агрегатов', 'ремённого привода'],
      ['F05', 'Генератор', 'генератор'],
      ['F06', 'Сцепление', 'сцепление'],
      ['F07', 'Коробка передач', 'коробку передач'],
      ['F08', 'Дизельная топливоподача', 'дизельную топливоподачу'],
      ['F09', 'Турбокомпрессор, наддув', 'турбокомпрессор'],
      ['F10', 'Компрессор пневмотормозов, насос ГУР', 'компрессор'],
      ['F11', 'Рециркуляция отработавших газов', 'рециркуляции отработавших газов'],
      ['F12', 'Зажигание', 'зажигания'],
      ['F13', 'Подача бензина', 'подачу бензина'],
      ['F14', 'Цепь ГРМ, гидронатяжитель', 'цепь ГРМ'],
    ] as const;

    for (const [code, title, expected] of cases) {
      const suggestion = buildChatSuggestion(session(code, title));
      expect(suggestion?.question, code).toContain(expected);
    }
  });

  it('не предлагает вопрос без кода аномалии', () => {
    expect(buildChatSuggestion(session(null))).toBeNull();
    expect(buildChatSuggestion(null)).toBeNull();
  });
});
