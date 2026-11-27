import type { SessionSnapshot } from '../api/types';

export interface ChatSuggestion {
  label: string;
  question: string;
}

const suggestions: Record<string, { label: string; question: (engine: string) => string }> = {
  F01: {
    label: 'Как проверить зазоры клапанов?',
    question: (engine) => `Как проверить и отрегулировать тепловые зазоры клапанного механизма по руководству ${engine}?`,
  },
  F02: {
    label: 'Как измерить давление масла?',
    question: (engine) => `Как проверить давление масла контрольным манометром и какая норма давления для ${engine}?`,
  },
  F03: {
    label: 'Почему двигатель перегревается и появляется жидкость в масле?',
    question: (engine) => `Как проверить систему охлаждения и возможное попадание охлаждающей жидкости в масло для ${engine}?`,
  },
  F04: {
    label: 'Как проверить ремённый привод?',
    question: (engine) => `Как проверить натяжение и состояние ремённого привода агрегатов по руководству ${engine}?`,
  },
  F05: {
    label: 'Почему стучит и гудит генератор на холостом ходу?',
    question: (engine) => `Почему стучит и гудит генератор на холостом ходу? Как проверить подшипник и привод генератора по руководству ${engine}?`,
  },
  F06: {
    label: 'Почему шумит сцепление?',
    question: (engine) => `Как проверить сцепление и его привод при шуме по руководству ${engine}?`,
  },
  F07: {
    label: 'Почему шум исчезает при выжатом сцеплении?',
    question: (engine) => `Почему шум за картером маховика слышен на нейтральной передаче и исчезает при выжатом сцеплении? Как проверить коробку передач и привод сцепления по руководству ${engine}?`,
  },
  F08: {
    label: 'Как проверить топливную аппаратуру?',
    question: (engine) => `Как проверить дизельную топливоподачу, форсунки и момент впрыска по руководству ${engine}?`,
  },
  F09: {
    label: 'Как проверить турбокомпрессор?',
    question: (engine) => `Как проверить турбокомпрессор и систему наддува по руководству ${engine}?`,
  },
  F10: {
    label: 'Что проверить в компрессоре и насосе ГУР?',
    question: (engine) => `Как проверить компрессор пневмотормозов и насос ГУР по руководству ${engine}?`,
  },
  F11: {
    label: 'Как проверить систему EGR?',
    question: (engine) => `Как проверить систему рециркуляции отработавших газов по руководству ${engine}?`,
  },
  F12: {
    label: 'Что проверить в системе зажигания?',
    question: (engine) => `Как проверить свечи и элементы зажигания по руководству ${engine}?`,
  },
  F13: {
    label: 'Как проверить подачу бензина?',
    question: (engine) => `Как проверить подачу бензина и давление топлива по руководству ${engine}?`,
  },
  F14: {
    label: 'Почему стучит цепь ГРМ или гидронатяжитель?',
    question: (engine) => `Как проверить цепь ГРМ и гидронатяжитель по руководству ${engine}?`,
  },
};

export function buildChatSuggestion(session: SessionSnapshot | null): ChatSuggestion | null {
  const diagnostic = session?.diagnostic;
  const code = diagnostic?.anomaly_type;
  if (!diagnostic || !code) return null;
  const suggestion = suggestions[code];
  const title = diagnostic.anomaly_title ?? 'выявленного отклонения';
  return {
    label: suggestion?.label ?? `Что проверить в узле «${title}»?`,
    question: suggestion?.question(session.vehicle.engine_model)
      ?? `Как проверить узел «${title}» по руководству ${session.vehicle.engine_model}?`,
  };
}
