import type { SessionState } from '../api/types';

export type Intent = 'diagnose' | 'answer_question' | 'prepare_ticket' | 'submit_ticket';
export type Tool = 'diagnose' | 'answer_question' | 'prepare_ticket' | 'submit_ticket';

export interface IntentEvidence {
  checkSelected: boolean;
  diagnosticAvailable: boolean;
  draftCreationAllowed: boolean;
  draftAvailable: boolean;
  draftMatchesRevision: boolean;
  explicitConfirmation: boolean;
}

export interface IntentInput {
  intent: Intent;
  state: SessionState | 'UNAVAILABLE';
  evidence: IntentEvidence;
}

interface IntentRule {
  intent: Intent;
  tool: Tool;
  allows: (input: IntentInput) => boolean;
  denial: string;
}

const rules: IntentRule[] = [
  {
    intent: 'diagnose',
    tool: 'diagnose',
    allows: ({ evidence }) => evidence.checkSelected,
    denial: 'Сначала выберите акустическую проверку.',
  },
  {
    intent: 'answer_question',
    tool: 'answer_question',
    allows: ({ state, evidence }) => state !== 'NO_CHECK' && evidence.diagnosticAvailable,
    denial: 'Сначала получите результат выбранной проверки.',
  },
  {
    intent: 'prepare_ticket',
    tool: 'prepare_ticket',
    allows: ({ state, evidence }) =>
      state === 'EVIDENCE_READY' && evidence.diagnosticAvailable && evidence.draftCreationAllowed,
    denial: 'Проект доступен только после подтверждения применимой инструкции.',
  },
  {
    intent: 'submit_ticket',
    tool: 'submit_ticket',
    allows: ({ state, evidence }) =>
      state === 'DRAFT_READY' &&
      evidence.draftAvailable &&
      evidence.draftMatchesRevision &&
      evidence.explicitConfirmation,
    denial: 'Подтвердите актуальный проект с совпадающей revision.',
  },
];

export type IntentResolution =
  | { allowed: true; tool: Tool }
  | { allowed: false; tool: null; reason: string };

export function resolveIntent(input: IntentInput): IntentResolution {
  const rule = rules.find((candidate) => candidate.intent === input.intent);
  if (!rule || !rule.allows(input)) {
    return {
      allowed: false,
      tool: null,
      reason: rule?.denial ?? 'Это действие сейчас недоступно.',
    };
  }
  return { allowed: true, tool: rule.tool };
}
