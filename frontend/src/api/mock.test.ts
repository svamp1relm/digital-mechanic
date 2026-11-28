import { describe, expect, it } from 'vitest';
import { ApiError } from './errors';
import { MockApi } from './mock';

async function readySession(api: MockApi) {
  const created = await api.createConversation('uaz-452-01');
  return api.runDiagnostic(created.conversation_id, 'uaz452-ready', created.revision);
}

describe('MockApi', () => {
  it('сохраняет revision через диагностику, draft, чат и submit', async () => {
    const api = new MockApi({ delay: 0 });
    const ready = await readySession(api);
    expect(ready).toMatchObject({ state: 'EVIDENCE_READY', revision: 1, session_id: 'uaz452-ready' });
    expect(ready.diagnostic).toMatchObject({ anomaly_type: 'F06', signal_quality: 'good' });

    const drafted = await api.createDraft(ready.conversation_id, ready.revision);
    expect(drafted.draft.revision).toBe(drafted.session.revision);
    expect(drafted.session.revision).toBe(2);

    const message = await api.sendMessage(ready.conversation_id, 'Что проверить?', 2);
    expect(message.session.revision).toBe(2);
    expect(message.sources).not.toEqual(message.session.sources);
    expect(message.sources).not.toEqual(drafted.draft.references);

    const submitted = await api.submitDraft(
      ready.conversation_id,
      drafted.draft.draft_id,
      message.session.revision,
      true,
    );
    expect(submitted.ticket_number).toBe('TOIR-2026-0042');
    expect(submitted.session).toMatchObject({ state: 'SUBMITTED', ticket_number: submitted.ticket_number });

    const submit = api.calls.find((call) => call.path.endsWith('/submit'));
    expect(submit?.body).toEqual({ revision: 2, confirmed: true });
    expect(api.calls.every((call) => call.path.startsWith('/'))).toBe(true);
  });

  it.each([
    ['uaz452-normal', 'NORMAL'],
    ['uaz452-retry', 'RETRY_REQUIRED'],
    ['uaz452-unconfirmed', 'ANOMALY_UNCONFIRMED'],
    ['uaz452-missing', 'EVIDENCE_MISSING'],
  ] as const)('запрещает draft для %s', async (checkId, state) => {
    const api = new MockApi({ delay: 0 });
    const created = await api.createConversation('uaz-452-01');
    const result = await api.runDiagnostic(created.conversation_id, checkId, 0);
    expect(result.state).toBe(state);
    expect(result.can_create_draft).toBe(false);
    await expect(api.createDraft(created.conversation_id, result.revision)).rejects.toMatchObject({
      code: 'INVALID_STATE',
    });
  });

  it('сохраняет прежний snapshot при технической ошибке диагностики', async () => {
    const api = new MockApi({ delay: 0, fault: 'diagnostic-error' });
    const created = await api.createConversation('uaz-452-01');
    await expect(api.runDiagnostic(created.conversation_id, 'uaz452-ready', 0)).rejects.toMatchObject({
      code: 'ML_UNAVAILABLE',
    });
    const current = await api.getConversation(created.conversation_id);
    expect(current).toMatchObject({ state: 'NO_CHECK', revision: 0, diagnostic: null });
    await expect(api.runDiagnostic(created.conversation_id, 'uaz452-ready', 0)).resolves.toMatchObject({
      state: 'EVIDENCE_READY',
    });
  });

  it('не превращает STALE_SESSION в новый submit', async () => {
    const api = new MockApi({ delay: 0 });
    const ready = await readySession(api);
    const drafted = await api.createDraft(ready.conversation_id, ready.revision);
    api.setFault('stale-submit');
    await expect(api.submitDraft(ready.conversation_id, drafted.draft.draft_id, 2, true)).rejects.toEqual(
      expect.objectContaining<Partial<ApiError>>({ code: 'STALE_SESSION' }),
    );
    const fresh = await api.getConversation(ready.conversation_id);
    expect(fresh.revision).toBe(3);
    expect(fresh.ticket_number).toBeNull();
    expect(api.calls.filter((call) => call.path.endsWith('/submit'))).toHaveLength(1);
  });

  it('изменяет только приоритет с новой revision и новым подтверждением', async () => {
    const api = new MockApi({ delay: 0 });
    const ready = await readySession(api);
    const drafted = await api.createDraft(ready.conversation_id, ready.revision);
    const updated = await api.updateUrgency(
      ready.conversation_id,
      drafted.draft.draft_id,
      'low',
      drafted.session.revision,
    );

    expect(updated.session.revision).toBe(3);
    expect(updated.draft).toMatchObject({
      proposed_urgency: 'high',
      urgency: 'low',
      urgency_overridden: true,
      operations: drafted.draft.operations,
      references: drafted.draft.references,
      conclusion: drafted.draft.conclusion,
    });
    await expect(
      api.submitDraft(ready.conversation_id, drafted.draft.draft_id, 2, true),
    ).rejects.toMatchObject({ code: 'STALE_SESSION' });
    const submitted = await api.submitDraft(
      ready.conversation_id,
      drafted.draft.draft_id,
      updated.session.revision,
      true,
    );
    expect(submitted.session.active_draft?.urgency).toBe('low');
    expect(api.calls.find((call) => call.path.endsWith('/urgency'))?.body).toEqual({
      urgency: 'low',
      expected_revision: 2,
    });
  });

  it('блокирует только angle-draft при совпадении и восстанавливает доступ без смены revision', async () => {
    const api = new MockApi({ delay: 0 });
    const created = await api.createConversation('M333YK47');
    await api.runDiagnostic(created.conversation_id, 'S-0005', 0);
    await expect(
      api.recordInspectionResult(created.conversation_id, 'matches', 0),
    ).rejects.toMatchObject({ code: 'STALE_SESSION' });

    const matches = await api.recordInspectionResult(created.conversation_id, 'matches', 1);
    expect(matches).toMatchObject({
      revision: 1,
      inspection_result: 'matches',
      can_create_draft: false,
      state: 'EVIDENCE_READY',
    });
    expect(matches.diagnostic).toMatchObject({ status: 'anomaly', anomaly_type: 'F08' });
    await expect(api.createDraft(created.conversation_id, 1)).rejects.toMatchObject({
      code: 'INVALID_STATE',
    });

    const mismatch = await api.recordInspectionResult(created.conversation_id, 'mismatch', 1);
    expect(mismatch).toMatchObject({ revision: 1, can_create_draft: true });
    const angleDraft = await api.createDraft(created.conversation_id, 1);
    expect(angleDraft.draft.references).toHaveLength(2);
    expect(angleDraft.draft.references.every(
      (reference) => reference.document === '236.01.01 РК' && reference.page === 255,
    )).toBe(true);

    const otherCreated = await api.createConversation('M333YK47');
    await api.runDiagnostic(otherCreated.conversation_id, 'S-0005-other', 0);
    const otherMatches = await api.recordInspectionResult(otherCreated.conversation_id, 'matches', 1);
    expect(otherMatches.can_create_draft).toBe(true);
    await expect(api.createDraft(otherCreated.conversation_id, 1)).resolves.toMatchObject({
      draft: { operations: ['Проверить форсунки и уплотнительные шайбы корпусов распылителей.'] },
    });
  });

  it('не позволяет осмотру обойти доказательства, подтверждение и блокировку после submit', async () => {
    const api = new MockApi({ delay: 0 });
    const missingCreated = await api.createConversation('M333YK47');
    const missing = await api.runDiagnostic(missingCreated.conversation_id, 'S-0005-missing', 0);
    const inspectedMissing = await api.recordInspectionResult(missingCreated.conversation_id, 'mismatch', 1);
    expect(inspectedMissing.can_create_draft).toBe(false);
    await expect(api.createDraft(missingCreated.conversation_id, 1)).rejects.toMatchObject({
      code: 'INVALID_STATE',
    });
    expect(missing.revision).toBe(1);

    const created = await api.createConversation('M333YK47');
    await api.runDiagnostic(created.conversation_id, 'S-0005', 0);
    await api.recordInspectionResult(created.conversation_id, 'mismatch', 1);
    const drafted = await api.createDraft(created.conversation_id, 1);
    await expect(
      api.submitDraft(created.conversation_id, drafted.draft.draft_id, 2, false),
    ).rejects.toMatchObject({ code: 'CONFIRMATION_REQUIRED' });
    await expect(
      api.recordInspectionResult(created.conversation_id, 'matches', 2),
    ).rejects.toMatchObject({ code: 'INVALID_STATE' });

    await api.submitDraft(created.conversation_id, drafted.draft.draft_id, 2, true);
    await expect(
      api.recordInspectionResult(created.conversation_id, 'matches', 2),
    ).rejects.toMatchObject({ code: 'INVALID_STATE' });
    const next = await api.runDiagnostic(created.conversation_id, 'S-0006', 2);
    expect(next).toMatchObject({
      state: 'NORMAL',
      revision: 3,
      inspection_result: null,
      active_draft: null,
      ticket_number: null,
    });
  });
});
