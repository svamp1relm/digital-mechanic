import { ApiError } from './errors';
import type {
  ApiCall,
  CheckRef,
  ConversationApi,
  DiagnosticView,
  DraftResponse,
  MessageResponse,
  MockFault,
  SessionSnapshot,
  SourceRef,
  SubmitResponse,
  TicketDraftView,
  Urgency,
  Vehicle,
} from './types';

const manual = 'Руководство по ремонту ЗМЗ-409';
const diagnosticSources: SourceRef[] = [
  {
    document: manual,
    page: 117,
    quote: 'Посторонний шум сцепления требует проверки выжимного подшипника и привода выключения.',
    chunk_id: 'zmz409-p117-c2',
  },
  {
    document: manual,
    page: 118,
    quote: 'Проверьте свободный ход педали и состояние нажимного диска перед разборкой узла.',
    chunk_id: 'zmz409-p118-c1',
  },
];

const timingMarkSources: SourceRef[] = [
  {
    document: '236.01.01 РК',
    page: 255,
    quote: '5.12.1 Установка топливного насоса на двигатель и регулировка угла опережения впрыскивания топлива.',
    chunk_id: 'yamz236-repair-p255-c0',
  },
  {
    document: '236.01.01 РК',
    page: 255,
    quote: 'Метка Е на муфте должна находиться в зоне указателя начала подачи топлива.',
    chunk_id: 'yamz236-repair-p255-c0',
  },
];

const injectorSources: SourceRef[] = [
  {
    document: '236.01.01 РК',
    page: 255,
    quote: 'Перед установкой форсунок проверьте уплотнительные шайбы корпусов распылителей.',
    chunk_id: 'yamz236-repair-p255-c0',
  },
];

const dates = [
  '2026-11-26T08:40:00+03:00',
  '2026-11-25T15:20:00+03:00',
  '2026-11-24T11:05:00+03:00',
  '2026-11-21T09:30:00+03:00',
  '2026-11-18T16:45:00+03:00',
];

function checks(prefix: string): CheckRef[] {
  return ['ready', 'normal', 'retry', 'unconfirmed', 'missing'].map((kind, index) => ({
    session_id: `${prefix}-${kind}`,
    checked_at: dates[index],
  }));
}

export const mockVehicles: Vehicle[] = [
  {
    vehicle_id: 'uaz-452-01',
    label: 'УАЗ-452 · А123ВЕ 777',
    model: 'УАЗ-452',
    engine_model: 'ЗМЗ-409',
    checks: checks('uaz452'),
  },
  {
    vehicle_id: 'gazelle-next-04',
    label: 'ГАЗель Next · В456ОР 750',
    model: 'ГАЗель Next',
    engine_model: 'ЗМЗ-405',
    checks: checks('gazelle'),
  },
  {
    vehicle_id: 'uaz-patriot-12',
    label: 'УАЗ Patriot · Е012КХ 799',
    model: 'УАЗ Patriot',
    engine_model: 'ЗМЗ-409',
    checks: checks('patriot'),
  },
  {
    vehicle_id: 'M333YK47',
    label: 'МАЗ МАЗ-5337 · Г-102',
    model: 'МАЗ-5337',
    engine_model: 'ЯМЗ-236М2',
    fuel: 'дизель',
    checks: [
      { session_id: 'S-0004', checked_at: '2026-10-08T07:20:00+03:00' },
      { session_id: 'S-0005', checked_at: '2026-10-29T15:20:00+03:00' },
      { session_id: 'S-0005-other', checked_at: '2026-10-29T15:25:00+03:00' },
      { session_id: 'S-0005-missing', checked_at: '2026-10-29T15:30:00+03:00' },
      { session_id: 'S-0006', checked_at: '2026-11-19T14:50:00+03:00' },
    ],
  },
];

function clone<T>(value: T): T {
  return JSON.parse(JSON.stringify(value)) as T;
}

function baseDiagnostic(): DiagnosticView {
  return {
    status: 'anomaly',
    anomaly_type: 'F06',
    anomaly_title: 'Шум сцепления',
    anomaly_score: 0.91,
    confidence: 0.94,
    signal_quality: 'good',
    description: 'Спектр содержит устойчивую составляющую, характерную для механического шума сцепления.',
    model_version: 'acoustic-mock-1.0',
  };
}

function isAngleAdjustment(session: SessionSnapshot): boolean {
  const normalized = [
    session.explanation ?? '',
    ...session.sources.map((source) => source.quote ?? ''),
    ...(session.active_draft?.operations ?? []),
  ].join(' ').toLocaleLowerCase('ru-RU').replaceAll('ё', 'е');
  const injectionTiming = normalized.includes('впрыск')
    && ['опереж', 'ранн', 'поздн'].some((marker) => normalized.includes(marker));
  const valveTiming = ['грм', 'газораспредел'].some((marker) => normalized.includes(marker))
    && ['фаз', 'метк'].some((marker) => normalized.includes(marker));
  const injectionMarks = normalized.includes('метк')
    && ['впрыск', 'тнвд', 'топливн'].some((marker) => normalized.includes(marker));
  const adjustmentAction = [
    'провер', 'регул', 'настро', 'установ', 'совмест', 'выстав',
    'коррект', 'восстанов', 'свер', 'контрол',
  ].some((marker) => normalized.includes(marker));
  return (injectionTiming || valveTiming || injectionMarks) && adjustmentAction;
}

function canCreateDraft(session: SessionSnapshot): boolean {
  return session.state === 'EVIDENCE_READY'
    && session.sources.length > 0
    && !(session.inspection_result === 'matches' && isAngleAdjustment(session));
}

function resultForCheck(sessionId: string, vehicle: Vehicle): Pick<
  SessionSnapshot,
  'state' | 'diagnostic' | 'explanation' | 'sources' | 'decision_reasons' | 'can_create_draft'
> {
  if (sessionId.endsWith('-normal') || (vehicle.vehicle_id === 'M333YK47' && ['S-0004', 'S-0006'].includes(sessionId))) {
    return {
      state: 'NORMAL',
      diagnostic: {
        ...baseDiagnostic(),
        status: 'normal',
        anomaly_type: null,
        anomaly_title: null,
        anomaly_score: 0.08,
        confidence: 0.96,
        description: 'Характерных признаков отклонения в записи не обнаружено.',
      },
      explanation: 'Отклонений от нормальной акустической картины не выявлено. Заявка не требуется.',
      sources: [],
      decision_reasons: ['Политика нормы: признаки неисправности не подтверждены.'],
      can_create_draft: false,
    };
  }

  if (vehicle.engine_model === 'ЯМЗ-236М2' && ['S-0005', 'S-0005-other', 'S-0005-missing'].includes(sessionId)) {
    const diagnostic: DiagnosticView = {
      ...baseDiagnostic(),
      anomaly_type: 'F08',
      anomaly_title: 'Дизельная топливоподача',
      anomaly_score: 0.76,
      confidence: 0.73,
      description: 'Жёсткая работа с резким стуком в цилиндрах, дымный выхлоп',
    };
    if (sessionId === 'S-0005-missing') {
      return {
        state: 'EVIDENCE_MISSING',
        diagnostic,
        explanation: 'Применимая процедура для двигателя ЯМЗ-236М2 не найдена. Осмотр не заменяет доказательства из руководства.',
        sources: [],
        decision_reasons: ['Нет подтверждённой применимой процедуры для этого двигателя.'],
        can_create_draft: false,
      };
    }
    const angle = sessionId === 'S-0005';
    return {
      state: 'EVIDENCE_READY',
      diagnostic,
      explanation: angle
        ? 'Проверьте и отрегулируйте угол опережения впрыска по установочным меткам после отдельного осмотра.'
        : 'Проверьте форсунки и уплотнительные шайбы по руководству.',
      sources: clone(angle ? timingMarkSources : injectorSources),
      decision_reasons: [
        'Отклонение F08 подтверждено с достаточной уверенностью.',
        'Найдена применимая процедура для двигателя ЯМЗ-236М2.',
      ],
      can_create_draft: true,
    };
  }

  if (sessionId.endsWith('-retry')) {
    return {
      state: 'RETRY_REQUIRED',
      diagnostic: {
        status: 'check_failed',
        anomaly_type: null,
        anomaly_title: null,
        anomaly_score: null,
        confidence: null,
        signal_quality: 'bad',
        description: 'Запись непригодна для анализа: обрыв сигнала и посторонние звуки.',
        model_version: 'acoustic-mock-1.0',
      },
      explanation: null,
      sources: [],
      decision_reasons: ['Качество записи bad: диагностический вывод и создание заявки запрещены.'],
      can_create_draft: false,
    };
  }

  if (sessionId.endsWith('-unconfirmed')) {
    return {
      state: 'ANOMALY_UNCONFIRMED',
      diagnostic: {
        ...baseDiagnostic(),
        anomaly_score: 0.68,
        confidence: 0.42,
        signal_quality: 'warning',
        description: 'Есть признаки шума сцепления, но уровень помех не позволяет надёжно подтвердить отклонение.',
      },
      explanation: 'Отклонение не подтверждено с достаточной уверенностью. Проведите повторную акустическую проверку в менее шумных условиях.',
      sources: [],
      decision_reasons: ['Уверенность 42% ниже порога кандидата 50%; заявка не допускается.'],
      can_create_draft: false,
    };
  }

  if (sessionId.endsWith('-missing')) {
    return {
      state: 'EVIDENCE_MISSING',
      diagnostic: baseDiagnostic(),
      explanation: `В доступном индексе не найдена применимая инструкция для двигателя ${vehicle.engine_model}. Рекомендована дефектовка; чужие нормативы не используются.`,
      sources: [],
      decision_reasons: ['Нет подтверждённой применимой процедуры для этого двигателя.'],
      can_create_draft: false,
    };
  }

  return {
    state: 'EVIDENCE_READY',
    diagnostic: baseDiagnostic(),
    explanation: 'Обнаружен вероятный шум сцепления. До разборки проверьте выжимной подшипник, свободный ход педали и нажимной диск. Без осмотра нельзя утверждать, что деталь уже повреждена.',
    sources: clone(diagnosticSources),
    decision_reasons: [
      'Отклонение подтверждено с достаточной уверенностью.',
      `Найдена применимая процедура для двигателя ${vehicle.engine_model}.`,
      'Доказательства позволяют подготовить проект заявки.',
    ],
    can_create_draft: true,
  };
}

function makeDraft(session: SessionSnapshot): TicketDraftView {
  const diagnostic = session.diagnostic ?? baseDiagnostic();
  const fuelProcedure = diagnostic.anomaly_type === 'F08';
  const angleProcedure = fuelProcedure && isAngleAdjustment(session);
  const conclusion = angleProcedure
    ? 'Возможно нарушение установки угла опережения впрыска; требуется регулировка по установочным меткам.'
    : fuelProcedure
      ? 'Возможно нарушение работы форсунок; требуется проверка по руководству.'
      : 'По результатам акустической проверки выявлен шум сцепления. Требуется проверка выжимного подшипника, привода выключения и нажимного диска по руководству.';
  const operations = angleProcedure
    ? ['Проверить угол опережения впрыска по положению метки Е на муфте и отрегулировать его по п. 5.12.1 РК.']
    : fuelProcedure
      ? ['Проверить форсунки и уплотнительные шайбы корпусов распылителей.']
      : [
        'Проверить выжимной подшипник и привод выключения сцепления.',
        'Измерить свободный ход педали и осмотреть нажимной диск.',
      ];
  return {
    draft_id: `draft-${session.conversation_id}-${session.revision + 1}`,
    revision: session.revision + 1,
    conversation_id: session.conversation_id,
    vehicle: clone(session.vehicle),
    session_id: session.session_id ?? '',
    anomaly_type: diagnostic.anomaly_type ?? 'F06',
    anomaly_title: diagnostic.anomaly_title ?? 'Шум сцепления',
    conclusion,
    proposed_urgency: 'high',
    urgency: 'high',
    urgency_overridden: false,
    urgency_reason: fuelProcedure
      ? 'Высокий приоритет: отклонение дизельной топливоподачи требует проверки.'
      : 'Высокий приоритет: выраженное отклонение и риск дальнейшего повреждения сцепления.',
    operations,
    spare_parts: [],
    references: clone(session.sources),
  };
}

export class MockApi implements ConversationApi {
  readonly isMock = true;
  readonly calls: ApiCall[] = [];
  private readonly sessions = new Map<string, SessionSnapshot>();
  private sequence = 0;
  private messageSequence = 0;
  private fault: MockFault = 'none';
  private readonly delay: number;
  private faultListener: ((fault: MockFault) => void) | null = null;

  constructor(options: { delay?: number; fault?: MockFault } = {}) {
    this.delay = options.delay ?? 180;
    this.fault = options.fault ?? 'none';
  }

  setFault(fault: MockFault): void {
    this.fault = fault;
    this.faultListener?.(fault);
  }

  onFaultChange(listener: (fault: MockFault) => void): void {
    this.faultListener = listener;
  }

  private takeFault(...expected: MockFault[]): MockFault | null {
    if (!expected.includes(this.fault)) return null;
    const fault = this.fault;
    this.setFault('none');
    return fault;
  }

  private async wait(): Promise<void> {
    if (this.delay > 0) await new Promise((resolve) => setTimeout(resolve, this.delay));
  }

  private record(method: string, path: string, body?: unknown): void {
    this.calls.push({ method, path, ...(body === undefined ? {} : { body }) });
  }

  private session(conversationId: string): SessionSnapshot {
    const session = this.sessions.get(conversationId);
    if (!session) {
      throw new ApiError(
        'SESSION_NOT_FOUND',
        'Сессия недоступна после перезапуска сервера; выберите машину и проверку заново.',
        404,
      );
    }
    return session;
  }

  private assertRevision(session: SessionSnapshot, expectedRevision: number): void {
    if (session.revision !== expectedRevision) {
      throw new ApiError(
        'STALE_SESSION',
        'Данные изменились в другой операции. Экран будет обновлён.',
        409,
        true,
      );
    }
  }

  async listVehicles(): Promise<Vehicle[]> {
    this.record('GET', '/vehicles');
    await this.wait();
    if (this.takeFault('session-lost')) {
      this.sessions.clear();
    }
    return clone(mockVehicles);
  }

  async createConversation(vehicleId: string): Promise<SessionSnapshot> {
    this.record('POST', '/conversations', { vehicle_id: vehicleId });
    await this.wait();
    const vehicle = mockVehicles.find((candidate) => candidate.vehicle_id === vehicleId);
    if (!vehicle) throw new ApiError('VEHICLE_NOT_FOUND', 'Машина не найдена.', 404);
    const conversationId = `conversation-${++this.sequence}`;
    const session: SessionSnapshot = {
      conversation_id: conversationId,
      vehicle: clone(vehicle),
      session_id: null,
      state: 'NO_CHECK',
      revision: 0,
      diagnostic: null,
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
    this.sessions.set(conversationId, session);
    return clone(session);
  }

  async getConversation(conversationId: string): Promise<SessionSnapshot> {
    this.record('GET', `/conversations/${conversationId}`);
    await this.wait();
    if (this.takeFault('session-lost')) this.sessions.clear();
    return clone(this.session(conversationId));
  }

  async runDiagnostic(
    conversationId: string,
    sessionId: string,
    expectedRevision: number,
  ): Promise<SessionSnapshot> {
    this.record('POST', `/conversations/${conversationId}/diagnostics`, {
      session_id: sessionId,
      expected_revision: expectedRevision,
    });
    await this.wait();
    const current = this.session(conversationId);
    this.assertRevision(current, expectedRevision);
    if (!current.vehicle.checks.some((check) => check.session_id === sessionId)) {
      throw new ApiError('CHECK_NOT_FOUND', 'Эта проверка не принадлежит выбранной машине.', 404);
    }
    if (this.takeFault('diagnostic-error')) {
      throw new ApiError(
        'ML_UNAVAILABLE',
        'Сервис акустического анализа временно недоступен. Прежний результат сохранён; можно повторить получение результата.',
        503,
        true,
      );
    }
    if (current.session_id === sessionId && current.diagnostic) return clone(current);
    const next = resultForCheck(sessionId, current.vehicle);
    const updated: SessionSnapshot = {
      ...current,
      session_id: sessionId,
      ...next,
      revision: current.revision + 1,
      warnings: next.state === 'EVIDENCE_READY'
        ? ['Score — лексическое покрытие [0, 1], а не confidence; порог 0.50 только отбирает кандидатов.']
        : [],
      active_draft: null,
      submit_outcome_unknown: false,
      ticket_number: null,
      inspection_result: null,
    };
    this.sessions.set(conversationId, updated);
    return clone(updated);
  }

  async sendMessage(
    conversationId: string,
    text: string,
    expectedRevision: number,
  ): Promise<MessageResponse> {
    this.record('POST', `/conversations/${conversationId}/messages`, { text, expected_revision: expectedRevision });
    await this.wait();
    const current = this.session(conversationId);
    if (this.takeFault('stale-chat')) current.revision += 1;
    this.assertRevision(current, expectedRevision);
    if (this.takeFault('chat-error')) {
      throw new ApiError('LLM_UNAVAILABLE', 'Сервис ответов временно недоступен. Вопрос не потерян — отправьте его ещё раз.', 503, true);
    }
    const noAnswer = /не найд|нет ответа|стоимость|цена/i.test(text);
    const glossary = /\bocr\b/i.test(text);
    const anomalyCode = current.diagnostic?.anomaly_type;
    const answer = noAnswer
      ? 'Ответ не найден в доступном индексе для выбранного двигателя. Для уточнения рекомендована дефектовка; чужие руководства не используются.'
      : glossary
        ? 'OCR (Optical Character Recognition) — распознавание текста со сканов и изображений. Это общее пояснение, а не цитата из руководства.'
        : anomalyCode === 'F06'
          ? `Для двигателя ${current.vehicle.engine_model} проверьте выжимной подшипник, свободный ход педали и привод выключения сцепления. Это отдельный поиск по вашему вопросу и текущей аномалии.`
          : anomalyCode === 'F14'
            ? `Для двигателя ${current.vehicle.engine_model} проверьте цепь ГРМ, натяжитель и успокоитель. Это отдельный поиск по вашему вопросу и текущей аномалии.`
            : `Для двигателя ${current.vehicle.engine_model} проверьте узел «${current.diagnostic?.anomaly_title ?? 'выявленного отклонения'}» по найденному фрагменту руководства. Это отдельный поиск по вашему вопросу и текущей аномалии.`;
    return {
      message_id: `message-${++this.messageSequence}`,
      answer,
      sources: noAnswer || glossary
        ? []
        : anomalyCode === 'F08'
          ? clone(current.sources)
          : [{ document: manual, page: 119, quote: null, chunk_id: 'zmz409-p119-c3' }],
      session: clone(current),
    };
  }

  async createDraft(conversationId: string, expectedRevision: number): Promise<DraftResponse> {
    this.record('POST', `/conversations/${conversationId}/ticket-drafts`, {
      expected_revision: expectedRevision,
    });
    await this.wait();
    const current = this.session(conversationId);
    if (this.takeFault('stale-draft')) current.revision += 1;
    this.assertRevision(current, expectedRevision);
    if (!canCreateDraft(current)) {
      const message = current.inspection_result === 'matches' && isAngleAdjustment(current)
        ? 'Метки совпали. Заявка на регулировку угла не создаётся; продолжите диагностику по другим причинам.'
        : 'Сейчас создание проекта недоступно.';
      throw new ApiError('INVALID_STATE', message, 409);
    }
    const draft = makeDraft(current);
    const updated: SessionSnapshot = {
      ...current,
      state: 'DRAFT_READY',
      revision: draft.revision,
      can_create_draft: false,
      active_draft: draft,
      submit_outcome_unknown: false,
    };
    this.sessions.set(conversationId, updated);
    return { draft: clone(draft), session: clone(updated) };
  }

  async recordInspectionResult(
    conversationId: string,
    result: 'matches' | 'mismatch',
    expectedRevision: number,
  ): Promise<SessionSnapshot> {
    this.record('POST', `/conversations/${conversationId}/inspection-result`, {
      result,
      expected_revision: expectedRevision,
    });
    await this.wait();
    const current = this.session(conversationId);
    this.assertRevision(current, expectedRevision);
    if (
      current.vehicle.engine_model !== 'ЯМЗ-236М2'
      || current.diagnostic?.anomaly_type !== 'F08'
      || !['EVIDENCE_READY', 'EVIDENCE_MISSING'].includes(current.state)
    ) {
      throw new ApiError('INVALID_STATE', 'Осмотр установочных меток доступен только для F08 на ЯМЗ-236М2.', 409);
    }
    if (current.active_draft || current.ticket_number) {
      throw new ApiError('INVALID_STATE', 'Результат осмотра нельзя изменить после создания проекта.', 409);
    }
    if (current.inspection_result === result) return clone(current);
    const updated: SessionSnapshot = { ...current, inspection_result: result };
    updated.can_create_draft = canCreateDraft(updated);
    this.sessions.set(conversationId, updated);
    return clone(updated);
  }

  async updateUrgency(
    conversationId: string,
    draftId: string,
    urgency: Urgency,
    expectedRevision: number,
  ): Promise<DraftResponse> {
    this.record('POST', `/conversations/${conversationId}/ticket-drafts/${draftId}/urgency`, {
      urgency,
      expected_revision: expectedRevision,
    });
    await this.wait();
    const current = this.session(conversationId);
    this.assertRevision(current, expectedRevision);
    if (current.state !== 'DRAFT_READY' || current.active_draft?.draft_id !== draftId) {
      throw new ApiError('INVALID_STATE', 'Приоритет можно изменить только у актуального проекта.', 409);
    }
    const draft: TicketDraftView = {
      ...current.active_draft,
      urgency,
      urgency_overridden: urgency !== current.active_draft.proposed_urgency,
      revision: current.revision + 1,
    };
    const updated: SessionSnapshot = {
      ...current,
      revision: draft.revision,
      active_draft: draft,
    };
    this.sessions.set(conversationId, updated);
    return { draft: clone(draft), session: clone(updated) };
  }

  async submitDraft(
    conversationId: string,
    draftId: string,
    revision: number,
    confirmed: boolean,
  ): Promise<SubmitResponse> {
    this.record('POST', `/conversations/${conversationId}/ticket-drafts/${draftId}/submit`, {
      revision,
      confirmed,
    });
    await this.wait();
    const current = this.session(conversationId);
    if (current.ticket_number) {
      throw new ApiError('TICKET_ALREADY_SUBMITTED', 'Заявка уже отправлена. Актуальный номер будет восстановлен.', 409);
    }
    if (!confirmed) {
      throw new ApiError('CONFIRMATION_REQUIRED', 'Подтвердите актуальный проект перед отправкой.', 400);
    }
    const fault = this.takeFault(
      'stale-submit',
      'submit-accepted-network',
      'submit-unknown-network',
      'submit-toir-timeout',
      'submit-toir-bad-response',
      'submit-backend-bad-response',
    );
    if (fault === 'stale-submit') {
      current.revision += 1;
      if (current.active_draft) current.active_draft.revision = current.revision;
    }
    this.assertRevision(current, revision);
    if (current.state !== 'DRAFT_READY' || current.active_draft?.draft_id !== draftId) {
      throw new ApiError('INVALID_STATE', 'Проект больше не доступен для отправки.', 409);
    }
    if (fault && ['submit-unknown-network', 'submit-toir-timeout', 'submit-toir-bad-response', 'submit-backend-bad-response'].includes(fault)) {
      current.submit_outcome_unknown = true;
      this.sessions.set(conversationId, current);
    }
    if (fault === 'submit-accepted-network') {
      current.state = 'SUBMITTED';
      current.ticket_number = 'TOIR-2026-0042';
      current.submit_outcome_unknown = false;
      this.sessions.set(conversationId, current);
      throw new ApiError('NETWORK_ERROR', 'Связь оборвалась после отправки. Проверяем сохранённый результат.', 0, true);
    }
    if (fault === 'submit-unknown-network') {
      throw new ApiError('NETWORK_ERROR', 'Связь оборвалась. Исход отправки неизвестен; автоматически заявка не повторяется.', 0, true);
    }
    if (fault === 'submit-toir-timeout') {
      throw new ApiError('TOIR_TIMEOUT', 'ТОиР не ответила вовремя. Проверяем актуальное состояние без повторной отправки.', 504, true);
    }
    if (fault === 'submit-toir-bad-response') {
      throw new ApiError('TOIR_BAD_RESPONSE', 'ТОиР вернула нечитаемый ответ. Исход отправки неизвестен.', 502, true);
    }
    if (fault === 'submit-backend-bad-response') {
      throw new ApiError('BACKEND_BAD_RESPONSE', 'Сервер вернул нечитаемый ответ. Исход отправки неизвестен.', 502, true);
    }
    current.state = 'SUBMITTED';
    current.ticket_number = 'TOIR-2026-0042';
    current.submit_outcome_unknown = false;
    this.sessions.set(conversationId, current);
    return {
      ticket_number: current.ticket_number,
      submitted_at: new Date('2026-11-26T12:00:00+03:00').toISOString(),
      session: clone(current),
    };
  }
}
