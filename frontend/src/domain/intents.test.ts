import { describe, expect, it } from 'vitest';
import { resolveIntent } from './intents';
import type { IntentEvidence } from './intents';

const evidence: IntentEvidence = {
  checkSelected: true,
  diagnosticAvailable: true,
  draftCreationAllowed: true,
  draftAvailable: true,
  draftMatchesRevision: true,
  explicitConfirmation: true,
};

describe('декларативный выбор UI-инструмента', () => {
  it('разрешает подготовку только по состоянию и серверному допуску', () => {
    expect(resolveIntent({ intent: 'prepare_ticket', state: 'EVIDENCE_READY', evidence })).toEqual({
      allowed: true,
      tool: 'prepare_ticket',
    });
    expect(resolveIntent({
      intent: 'prepare_ticket',
      state: 'EVIDENCE_READY',
      evidence: { ...evidence, draftCreationAllowed: false },
    }).allowed).toBe(false);
    expect(resolveIntent({ intent: 'prepare_ticket', state: 'ANOMALY_UNCONFIRMED', evidence }).allowed).toBe(false);
  });

  it('не разрешает submit без нового согласия и совпадающей revision', () => {
    expect(resolveIntent({ intent: 'submit_ticket', state: 'DRAFT_READY', evidence }).allowed).toBe(true);
    expect(resolveIntent({
      intent: 'submit_ticket',
      state: 'DRAFT_READY',
      evidence: { ...evidence, explicitConfirmation: false },
    }).allowed).toBe(false);
    expect(resolveIntent({
      intent: 'submit_ticket',
      state: 'DRAFT_READY',
      evidence: { ...evidence, draftMatchesRevision: false },
    }).allowed).toBe(false);
  });
});
