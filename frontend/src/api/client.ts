import { ApiError, asApiError } from './errors';
import type {
  ConversationApi,
  DraftResponse,
  MessageResponse,
  SessionSnapshot,
  SubmitResponse,
  Urgency,
  Vehicle,
} from './types';

const API_ROOT = '/api';

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`${API_ROOT}${path}`, {
      ...init,
      headers: {
        Accept: 'application/json',
        ...(init?.body ? { 'Content-Type': 'application/json' } : {}),
        ...init?.headers,
      },
    });
  } catch (error) {
    throw asApiError(error);
  }

  let payload: unknown = null;
  try {
    payload = await response.json();
  } catch {
    throw new ApiError(
      'BACKEND_BAD_RESPONSE',
      'Сервер вернул нечитаемый ответ. Повторите получение данных или обратитесь к администратору.',
      response.status,
      response.status >= 500,
    );
  }

  if (!response.ok) {
    const error = (payload as { error?: Partial<ApiError> })?.error;
    throw new ApiError(
      typeof error?.code === 'string' ? error.code : 'HTTP_ERROR',
      typeof error?.message === 'string'
        ? error.message
        : 'Операция не выполнена. Попробуйте ещё раз или выберите проверку заново.',
      response.status,
      typeof error?.retryable === 'boolean' ? error.retryable : false,
      error?.details && typeof error.details === 'object'
        ? (error.details as Record<string, unknown>)
        : null,
    );
  }

  return payload as T;
}

function post<T>(path: string, body: unknown): Promise<T> {
  return request<T>(path, { method: 'POST', body: JSON.stringify(body) });
}

export class BackendApi implements ConversationApi {
  listVehicles(): Promise<Vehicle[]> {
    return request<Vehicle[]>('/vehicles');
  }

  createConversation(vehicleId: string): Promise<SessionSnapshot> {
    return post('/conversations', { vehicle_id: vehicleId });
  }

  getConversation(conversationId: string): Promise<SessionSnapshot> {
    return request(`/conversations/${encodeURIComponent(conversationId)}`);
  }

  runDiagnostic(
    conversationId: string,
    sessionId: string,
    expectedRevision: number,
  ): Promise<SessionSnapshot> {
    return post(`/conversations/${encodeURIComponent(conversationId)}/diagnostics`, {
      session_id: sessionId,
      expected_revision: expectedRevision,
    });
  }

  sendMessage(
    conversationId: string,
    text: string,
    expectedRevision: number,
  ): Promise<MessageResponse> {
    return post(`/conversations/${encodeURIComponent(conversationId)}/messages`, {
      text,
      expected_revision: expectedRevision,
    });
  }

  createDraft(conversationId: string, expectedRevision: number): Promise<DraftResponse> {
    return post(`/conversations/${encodeURIComponent(conversationId)}/ticket-drafts`, {
      expected_revision: expectedRevision,
    });
  }

  recordInspectionResult(
    conversationId: string,
    result: 'matches' | 'mismatch',
    expectedRevision: number,
  ): Promise<SessionSnapshot> {
    return post(`/conversations/${encodeURIComponent(conversationId)}/inspection-result`, {
      result,
      expected_revision: expectedRevision,
    });
  }

  updateUrgency(
    conversationId: string,
    draftId: string,
    urgency: Urgency,
    expectedRevision: number,
  ): Promise<DraftResponse> {
    return post(
      `/conversations/${encodeURIComponent(conversationId)}/ticket-drafts/${encodeURIComponent(draftId)}/urgency`,
      { urgency, expected_revision: expectedRevision },
    );
  }

  submitDraft(
    conversationId: string,
    draftId: string,
    revision: number,
    confirmed: boolean,
  ): Promise<SubmitResponse> {
    return post(
      `/conversations/${encodeURIComponent(conversationId)}/ticket-drafts/${encodeURIComponent(draftId)}/submit`,
      { revision, confirmed },
    );
  }
}
