export type SessionState =
  | 'NO_CHECK'
  | 'RETRY_REQUIRED'
  | 'NORMAL'
  | 'ANOMALY_UNCONFIRMED'
  | 'EVIDENCE_MISSING'
  | 'EVIDENCE_READY'
  | 'DRAFT_READY'
  | 'SUBMITTED';

export type Urgency = 'low' | 'medium' | 'high';

export interface CheckRef {
  session_id: string;
  checked_at: string;
}

export interface Vehicle {
  vehicle_id: string;
  label: string;
  model: string | null;
  engine_model: string;
  fuel?: 'дизель' | 'бензин' | null;
  checks: CheckRef[];
}

export interface SourceRef {
  document: string;
  page: number;
  quote: string | null;
  chunk_id?: string;
}

export interface DiagnosticView {
  status: string;
  anomaly_type: string | null;
  anomaly_title: string | null;
  anomaly_score: number | null;
  confidence: number | null;
  signal_quality: string | null;
  description: string | null;
  model_version: string | null;
}

export interface TicketDraftView {
  draft_id: string;
  revision: number;
  conversation_id: string;
  vehicle: Vehicle;
  session_id: string;
  anomaly_type: string;
  anomaly_title: string;
  conclusion: string;
  proposed_urgency: Urgency;
  urgency: Urgency;
  urgency_overridden: boolean;
  urgency_reason: string;
  operations: string[];
  spare_parts: string[];
  references: SourceRef[];
}

export interface SessionSnapshot {
  conversation_id: string;
  vehicle: Vehicle;
  session_id: string | null;
  state: SessionState;
  revision: number;
  diagnostic: DiagnosticView | null;
  explanation: string | null;
  sources: SourceRef[];
  decision_reasons: string[];
  warnings: string[];
  can_create_draft: boolean;
  active_draft: TicketDraftView | null;
  submit_outcome_unknown: boolean;
  ticket_number: string | null;
  inspection_result: 'matches' | 'mismatch' | null;
}

export interface MessageResponse {
  message_id: string;
  answer: string;
  sources: SourceRef[];
  session: SessionSnapshot;
}

export interface DraftResponse {
  draft: TicketDraftView;
  session: SessionSnapshot;
}

export interface SubmitResponse {
  ticket_number: string;
  submitted_at: string;
  session: SessionSnapshot;
}

export interface ChatMessage {
  id: string;
  role: 'mechanic' | 'assistant';
  text: string;
  sources: SourceRef[];
}

export type MockFault =
  | 'none'
  | 'diagnostic-error'
  | 'chat-error'
  | 'stale-chat'
  | 'stale-draft'
  | 'stale-submit'
  | 'submit-accepted-network'
  | 'submit-unknown-network'
  | 'submit-toir-timeout'
  | 'submit-toir-bad-response'
  | 'submit-backend-bad-response'
  | 'session-lost';

export interface ApiCall {
  method: string;
  path: string;
  body?: unknown;
}

export interface ConversationApi {
  listVehicles(): Promise<Vehicle[]>;
  createConversation(vehicleId: string): Promise<SessionSnapshot>;
  getConversation(conversationId: string): Promise<SessionSnapshot>;
  runDiagnostic(
    conversationId: string,
    sessionId: string,
    expectedRevision: number,
  ): Promise<SessionSnapshot>;
  sendMessage(
    conversationId: string,
    text: string,
    expectedRevision: number,
  ): Promise<MessageResponse>;
  createDraft(conversationId: string, expectedRevision: number): Promise<DraftResponse>;
  recordInspectionResult(
    conversationId: string,
    result: 'matches' | 'mismatch',
    expectedRevision: number,
  ): Promise<SessionSnapshot>;
  updateUrgency(
    conversationId: string,
    draftId: string,
    urgency: Urgency,
    expectedRevision: number,
  ): Promise<DraftResponse>;
  submitDraft(
    conversationId: string,
    draftId: string,
    revision: number,
    confirmed: boolean,
  ): Promise<SubmitResponse>;
}
