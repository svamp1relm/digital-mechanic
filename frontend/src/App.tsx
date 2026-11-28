import { useEffect, useMemo, useRef, useState } from 'react';
import { ApiError, asApiError } from './api/errors';
import { MockApi } from './api/mock';
import type {
  ChatMessage,
  ConversationApi,
  MockFault,
  SessionSnapshot,
  Urgency,
  Vehicle,
} from './api/types';
import { ChatPanel } from './components/ChatPanel';
import { ConfirmDialog } from './components/ConfirmDialog';
import { DiagnosticPanel } from './components/DiagnosticPanel';
import { DraftCard } from './components/DraftCard';
import { Help } from './components/Help';
import { InspectionPanel } from './components/InspectionPanel';
import { StateNotice } from './components/StateNotice';
import { createApi } from './config';
import { resolveIntent } from './domain/intents';
import type { Intent, IntentEvidence } from './domain/intents';
import { buildChatSuggestion } from './domain/suggestions';

const storageKey = 'digital-mechanic.conversation-id';

type Operation = 'restore' | 'conversation' | 'diagnostic' | 'chat' | 'draft' | 'inspection' | 'urgency' | 'submit' | null;
type Notice = { tone: 'info' | 'warning' | 'success'; text: string } | null;

const faultOptions: { value: MockFault; label: string }[] = [
  { value: 'none', label: 'Без искусственного сбоя' },
  { value: 'diagnostic-error', label: 'Получение диагностики: сервис недоступен' },
  { value: 'chat-error', label: 'Ответ на вопрос: сервис недоступен' },
  { value: 'stale-chat', label: 'Ответ на вопрос: данные изменились' },
  { value: 'stale-draft', label: 'Создание проекта: данные изменились' },
  { value: 'stale-submit', label: 'Отправка заявки: данные изменились' },
  { value: 'submit-accepted-network', label: 'Отправка заявки: обрыв после приёма' },
  { value: 'submit-unknown-network', label: 'Отправка заявки: неизвестный исход' },
  { value: 'submit-toir-timeout', label: 'Отправка заявки: внешняя служба не ответила' },
  { value: 'submit-toir-bad-response', label: 'Отправка заявки: некорректный ответ внешней службы' },
  { value: 'submit-backend-bad-response', label: 'Отправка заявки: некорректный ответ сервера' },
  { value: 'session-lost', label: 'Сохранённая сессия не найдена' },
];

interface AppProps {
  api?: ConversationApi;
}

function formatCheckDate(value: string): string {
  return new Intl.DateTimeFormat('ru-RU', {
    day: '2-digit',
    month: 'short',
    hour: '2-digit',
    minute: '2-digit',
  }).format(new Date(value));
}

export default function App({ api: providedApi }: AppProps) {
  const apiRef = useRef<ConversationApi>(providedApi ?? createApi());
  const api = apiRef.current;
  const operationRef = useRef<Operation>(null);
  const [vehicles, setVehicles] = useState<Vehicle[]>([]);
  const [session, setSession] = useState<SessionSnapshot | null>(null);
  const [selectedVehicleId, setSelectedVehicleId] = useState('');
  const [selectedCheckId, setSelectedCheckId] = useState('');
  const [operation, setOperation] = useState<Operation>(null);
  const [loadingVehicles, setLoadingVehicles] = useState(true);
  const [error, setError] = useState<ApiError | null>(null);
  const [failedIntent, setFailedIntent] = useState<Intent | null>(null);
  const [notice, setNotice] = useState<Notice>(null);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [question, setQuestion] = useState('');
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [confirmed, setConfirmed] = useState(false);
  const [submitUncertain, setSubmitUncertain] = useState(false);
  const [fault, setFault] = useState<MockFault>('none');

  const busy = operation !== null;
  const sortedVehicles = useMemo(
    () => [...vehicles].sort((left, right) => left.label.localeCompare(right.label, 'ru', {
      sensitivity: 'base',
      numeric: true,
    })),
    [vehicles],
  );
  const selectedVehicle = vehicles.find((vehicle) => vehicle.vehicle_id === selectedVehicleId) ?? session?.vehicle ?? null;
  const selectedCheck = selectedVehicle?.checks.find((check) => check.session_id === selectedCheckId) ?? null;
  const hasLoadedSelectedCheck = Boolean(
    session && selectedCheckId && session.session_id === selectedCheckId && session.diagnostic,
  );
  const visibleSession = hasLoadedSelectedCheck ? session : null;
  const chatSuggestion = buildChatSuggestion(visibleSession);
  const evidence: IntentEvidence = {
    checkSelected: Boolean(selectedCheck && session),
    diagnosticAvailable: Boolean(visibleSession?.diagnostic),
    draftCreationAllowed: Boolean(visibleSession?.can_create_draft),
    draftAvailable: Boolean(visibleSession?.active_draft),
    draftMatchesRevision: Boolean(
      visibleSession?.active_draft && visibleSession.active_draft.revision === visibleSession.revision,
    ),
    explicitConfirmation: confirmed,
  };
  const currentState = visibleSession?.state ?? session?.state ?? 'UNAVAILABLE';
  const canDiagnose = resolveIntent({ intent: 'diagnose', state: currentState, evidence }).allowed;
  const canChat = resolveIntent({ intent: 'answer_question', state: currentState, evidence }).allowed;
  const canPrepare = resolveIntent({ intent: 'prepare_ticket', state: currentState, evidence }).allowed;

  useEffect(() => {
    if (api instanceof MockApi) api.onFaultChange(setFault);
  }, [api]);

  useEffect(() => {
    let active = true;
    async function initialize() {
      setLoadingVehicles(true);
      const savedId = localStorage.getItem(storageKey);
      if (savedId) {
        operationRef.current = 'restore';
        setOperation('restore');
      }
      const [vehiclesResult, snapshotResult] = await Promise.allSettled([
        api.listVehicles(),
        savedId ? api.getConversation(savedId) : Promise.resolve(null),
      ]);
      if (!active) return;

      if (vehiclesResult.status === 'fulfilled') {
        setVehicles(vehiclesResult.value);
      } else {
        setError(asApiError(vehiclesResult.reason));
      }

      if (snapshotResult.status === 'fulfilled' && snapshotResult.value) {
        const restored = snapshotResult.value;
        setSession(restored);
        setSelectedVehicleId(restored.vehicle.vehicle_id);
        setSelectedCheckId(restored.session_id ?? '');
        setSubmitUncertain(restored.submit_outcome_unknown);
        setNotice({ tone: 'info', text: 'Данные диалога восстановлены с сервера. История чата не восстанавливается.' });
      } else if (snapshotResult.status === 'rejected') {
        const normalized = asApiError(snapshotResult.reason);
        if (normalized.code === 'SESSION_NOT_FOUND') {
          localStorage.removeItem(storageKey);
          setNotice({ tone: 'warning', text: normalized.message });
        } else {
          setError(normalized);
        }
      }

      operationRef.current = null;
      setOperation(null);
      setLoadingVehicles(false);
    }
    void initialize();
    return () => { active = false; };
  }, [api]);

  function beginOperation(next: Exclude<Operation, null>): boolean {
    if (operationRef.current !== null) return false;
    operationRef.current = next;
    setOperation(next);
    setError(null);
    setFailedIntent(null);
    return true;
  }

  function endOperation() {
    operationRef.current = null;
    setOperation(null);
  }

  function applySession(next: SessionSnapshot) {
    setSession(next);
    setSelectedVehicleId(next.vehicle.vehicle_id);
    if (next.session_id) setSelectedCheckId(next.session_id);
    setSubmitUncertain(next.submit_outcome_unknown);
    localStorage.setItem(storageKey, next.conversation_id);
  }

  function resetLostSession(message: string) {
    localStorage.removeItem(storageKey);
    setSession(null);
    setSelectedVehicleId('');
    setSelectedCheckId('');
    setMessages([]);
    setQuestion('');
    setConfirmOpen(false);
    setConfirmed(false);
    setSubmitUncertain(false);
    setNotice({ tone: 'warning', text: message });
  }

  async function recoverSnapshot(message: string): Promise<SessionSnapshot | null> {
    if (!session) return null;
    setConfirmOpen(false);
    setConfirmed(false);
    try {
      const fresh = await api.getConversation(session.conversation_id);
      applySession(fresh);
      setMessages([]);
      setNotice({ tone: 'warning', text: message });
      return fresh;
    } catch (recoveryError) {
      const normalized = asApiError(recoveryError);
      if (normalized.code === 'SESSION_NOT_FOUND') resetLostSession(normalized.message);
      else setError(normalized);
      return null;
    }
  }

  async function selectVehicle(vehicleId: string) {
    setSelectedVehicleId(vehicleId);
    setSelectedCheckId('');
    setSession(null);
    setMessages([]);
    setQuestion('');
    setNotice(null);
    setError(null);
    setSubmitUncertain(false);
    setConfirmOpen(false);
    setConfirmed(false);
    localStorage.removeItem(storageKey);
    if (!vehicleId || !beginOperation('conversation')) return;
    try {
      const created = await api.createConversation(vehicleId);
      applySession(created);
    } catch (requestError) {
      setError(asApiError(requestError));
    } finally {
      endOperation();
    }
  }

  async function runDiagnostic() {
    if (!session || !selectedCheckId || !beginOperation('diagnostic')) return;
    const resolution = resolveIntent({ intent: 'diagnose', state: session.state, evidence });
    if (!resolution.allowed) {
      setError(new ApiError('VALIDATION_ERROR', resolution.reason, 400));
      endOperation();
      return;
    }
    const previousCheck = session.session_id;
    try {
      const result = await api.runDiagnostic(session.conversation_id, selectedCheckId, session.revision);
      applySession(result);
      if (previousCheck !== result.session_id) {
        setMessages([]);
        setSubmitUncertain(false);
      }
      setNotice(null);
    } catch (requestError) {
      const normalized = asApiError(requestError);
      if (normalized.code === 'STALE_SESSION') {
        await recoverSnapshot('Проверка изменилась. Актуальное состояние загружено; запрос не повторялся автоматически.');
      } else if (normalized.code === 'SESSION_NOT_FOUND') {
        resetLostSession(normalized.message);
      } else {
        setError(normalized);
        setFailedIntent('diagnose');
      }
    } finally {
      endOperation();
    }
  }

  async function sendMessage(questionOverride?: string) {
    const text = (questionOverride ?? question).trim();
    if (questionOverride) setQuestion(text);
    if (!session || !visibleSession || !text || !beginOperation('chat')) return;
    const resolution = resolveIntent({ intent: 'answer_question', state: visibleSession.state, evidence });
    if (!resolution.allowed) {
      setNotice({ tone: 'warning', text: resolution.reason });
      endOperation();
      return;
    }
    try {
      const response = await api.sendMessage(session.conversation_id, text, session.revision);
      applySession(response.session);
      setMessages((current) => [
        ...current,
        { id: `local-${response.message_id}`, role: 'mechanic', text, sources: [] },
        { id: response.message_id, role: 'assistant', text: response.answer, sources: response.sources },
      ]);
      setQuestion('');
      setNotice(null);
    } catch (requestError) {
      const normalized = asApiError(requestError);
      if (normalized.code === 'STALE_SESSION') {
        await recoverSnapshot('Контекст обновлён. Проверьте данные и отправьте сохранённый вопрос ещё раз.');
      } else if (normalized.code === 'SESSION_NOT_FOUND') {
        resetLostSession(normalized.message);
      } else {
        setError(normalized);
        setFailedIntent('answer_question');
      }
    } finally {
      endOperation();
    }
  }

  async function createDraft() {
    if (!visibleSession || !beginOperation('draft')) return;
    const resolution = resolveIntent({ intent: 'prepare_ticket', state: visibleSession.state, evidence });
    if (!resolution.allowed) {
      setNotice({ tone: 'warning', text: resolution.reason });
      endOperation();
      return;
    }
    try {
      const response = await api.createDraft(visibleSession.conversation_id, visibleSession.revision);
      applySession(response.session);
      setConfirmed(false);
      setSubmitUncertain(false);
      setNotice({ tone: 'info', text: 'Проект создан. Проверьте его содержание и источники перед подтверждением.' });
    } catch (requestError) {
      const normalized = asApiError(requestError);
      if (normalized.code === 'STALE_SESSION') {
        await recoverSnapshot('Проект изменился до создания. Старый экран закрыт; создание не повторялось автоматически.');
      } else if (normalized.code === 'SESSION_NOT_FOUND') {
        resetLostSession(normalized.message);
      } else {
        setError(normalized);
        setFailedIntent('prepare_ticket');
      }
    } finally {
      endOperation();
    }
  }

  async function changeUrgency(urgency: Urgency) {
    const draft = visibleSession?.active_draft;
    if (!visibleSession || !draft || draft.urgency === urgency || !beginOperation('urgency')) return;
    try {
      const response = await api.updateUrgency(
        visibleSession.conversation_id,
        draft.draft_id,
        urgency,
        visibleSession.revision,
      );
      applySession(response.session);
      setConfirmed(false);
      setConfirmOpen(false);
      setNotice({ tone: 'warning', text: 'Приоритет изменён. Проверьте проект и подтвердите его заново.' });
    } catch (requestError) {
      const normalized = asApiError(requestError);
      if (normalized.code === 'STALE_SESSION') {
        await recoverSnapshot('Проект изменился. Актуальное состояние загружено; изменение приоритета не повторялось автоматически.');
      } else if (normalized.code === 'SESSION_NOT_FOUND') {
        resetLostSession(normalized.message);
      } else {
        setError(normalized);
      }
    } finally {
      endOperation();
    }
  }

  async function recordInspectionResult(result: 'matches' | 'mismatch') {
    if (!visibleSession || !beginOperation('inspection')) return;
    try {
      const response = await api.recordInspectionResult(
        visibleSession.conversation_id,
        result,
        visibleSession.revision,
      );
      applySession(response);
      setConfirmed(false);
      setNotice({
        tone: result === 'mismatch' ? 'warning' : 'info',
        text: result === 'mismatch'
          ? 'Осмотр подтвердил нарушение установки угла. Регулировка требует проверки руководства и отдельного подтверждения заявки.'
          : 'Гипотеза раннего впрыска не подтверждена. Проверка меток завершена; продолжите диагностику F08 по другим причинам.',
      });
    } catch (requestError) {
      const normalized = asApiError(requestError);
      if (normalized.code === 'STALE_SESSION') {
        await recoverSnapshot('Данные изменились. Осмотр не сохранён; проверьте актуальную проверку.');
      } else if (normalized.code === 'SESSION_NOT_FOUND') {
        resetLostSession(normalized.message);
      } else {
        setError(normalized);
      }
    } finally {
      endOperation();
    }
  }

  async function submitDraft() {
    const draft = visibleSession?.active_draft;
    if (!visibleSession || !draft || !beginOperation('submit')) return;
    const resolution = resolveIntent({ intent: 'submit_ticket', state: visibleSession.state, evidence });
    if (!resolution.allowed) {
      setConfirmed(false);
      setNotice({ tone: 'warning', text: resolution.reason });
      endOperation();
      return;
    }
    const shownRevision = visibleSession.revision;
    try {
      const response = await api.submitDraft(
        visibleSession.conversation_id,
        draft.draft_id,
        shownRevision,
        true,
      );
      applySession(response.session);
      setConfirmOpen(false);
      setConfirmed(false);
      setSubmitUncertain(false);
      setNotice({ tone: 'success', text: `Заявка ${response.ticket_number} успешно принята.` });
    } catch (requestError) {
      const normalized = asApiError(requestError);
      setConfirmOpen(false);
      setConfirmed(false);
      if (normalized.code === 'STALE_SESSION') {
        setSubmitUncertain(false);
        await recoverSnapshot('Версия проекта изменилась. Старое подтверждение снято, отправка не повторялась. Проверьте актуальный проект и подтвердите его заново.');
      } else if (normalized.code === 'SESSION_NOT_FOUND') {
        resetLostSession(normalized.message);
      } else if (['NETWORK_ERROR', 'TOIR_TIMEOUT', 'TOIR_UNAVAILABLE', 'TOIR_BAD_RESPONSE', 'BACKEND_BAD_RESPONSE', 'TICKET_ALREADY_SUBMITTED'].includes(normalized.code)) {
        setSubmitUncertain(true);
        const fresh = await recoverSnapshot('Состояние восстановлено после спорной отправки. Автоматического повтора не было.');
        if (fresh?.state === 'SUBMITTED' && fresh.ticket_number) {
          setSubmitUncertain(false);
          setNotice({ tone: 'success', text: `Отправка подтверждена: заявка ${fresh.ticket_number}. Повтор не выполнялся.` });
        } else if (fresh) {
          setSubmitUncertain(true);
          setNotice({ tone: 'warning', text: 'Исход внешней отправки неизвестен. Автоповтора не было. При ручном повторе после нового подтверждения возможен дубликат.' });
        }
      } else {
        setError(normalized);
        setFailedIntent('submit_ticket');
      }
    } finally {
      endOperation();
    }
  }

  async function refreshSnapshot() {
    if (!session || !beginOperation('restore')) return;
    try {
      const fresh = await api.getConversation(session.conversation_id);
      applySession(fresh);
      setMessages([]);
      setConfirmed(false);
      setConfirmOpen(false);
      setNotice({ tone: 'info', text: 'Данные обновлены. История чата очищена; подтверждение отправки, если оно было показано, снято.' });
    } catch (requestError) {
      const normalized = asApiError(requestError);
      if (normalized.code === 'SESSION_NOT_FOUND') resetLostSession(normalized.message);
      else setError(normalized);
    } finally {
      endOperation();
    }
  }

  async function retryVehicleList() {
    setLoadingVehicles(true);
    setError(null);
    try {
      setVehicles(await api.listVehicles());
    } catch (requestError) {
      setError(asApiError(requestError));
    } finally {
      setLoadingVehicles(false);
    }
  }

  const step = visibleSession?.state === 'SUBMITTED' || visibleSession?.active_draft
    ? 3
    : visibleSession?.diagnostic
      ? 2
      : 1;

  const operationLabel = useMemo(() => {
    const labels: Record<Exclude<Operation, null>, string> = {
      restore: 'Восстанавливаю актуальное состояние…',
      conversation: 'Создаю рабочий диалог…',
      diagnostic: 'Получаю диагностику и проверяю руководства…',
      chat: 'Ищу ответ по выбранному двигателю…',
      draft: 'Создаю проект из проверенных данных…',
      inspection: 'Сохраняю результат осмотра…',
      urgency: 'Сохраняю выбор приоритета…',
      submit: 'Отправляю заявку один раз…',
    };
    return operation ? labels[operation] : null;
  }, [operation]);

  return (
    <div className="app-shell">
      <a className="skip-link" href="#main-content">К основному содержимому</a>
      <header className="app-header">
        <div className="brand">
          <span className="brand-mark" aria-hidden="true">ДМ</span>
          <div><strong>Цифровой механик</strong><span>Диагностика с доказательствами</span></div>
        </div>
        <div className="header-meta">
          <Help />
          <span className="environment-badge">{api instanceof MockApi ? 'Демонстрационный режим' : 'Рабочий режим'}</span>
          {api instanceof MockApi ? (
            <details className="mock-lab">
              <summary>Демонстрационные сбои</summary>
              <div className="mock-menu">
                <label htmlFor="mock-fault">Одноразовый сбой следующей подходящей операции</label>
                <select id="mock-fault" value={fault} onChange={(event) => api.setFault(event.target.value as MockFault)}>
                  {faultOptions.map((option) => <option value={option.value} key={option.value}>{option.label}</option>)}
                </select>
                <p>Выбор результата: первая проверка — готова, затем норма, плохая запись, низкая уверенность и нет инструкции.</p>
              </div>
            </details>
          ) : null}
        </div>
      </header>

      <nav className="progress" aria-label="Этапы работы">
        {['Машина и проверка', 'Диагностика и вопросы', 'Проект и подтверждение'].map((label, index) => (
          <div className={`progress-step ${step >= index + 1 ? 'step-active' : ''}`} key={label} aria-current={step === index + 1 ? 'step' : undefined}>
            <span>{String(index + 1).padStart(2, '0')}</span><strong>{label}</strong>
          </div>
        ))}
      </nav>

      <div className="live-region" aria-live="polite" aria-atomic="true">{operationLabel}</div>

      <div className="workspace">
        <aside className="context-sidebar" aria-label="Контекст проверки">
          <section className="panel selection-panel">
            <span className="eyebrow">Рабочий контекст</span>
            <h2>Новая диагностика</h2>
            <div className="field-group">
              <label htmlFor="vehicle">Машина</label>
              <select
                id="vehicle"
                value={selectedVehicleId}
                onChange={(event) => void selectVehicle(event.target.value)}
                disabled={busy || loadingVehicles}
              >
                <option value="">Выберите машину</option>
                {sortedVehicles.map((vehicle) => <option value={vehicle.vehicle_id} key={vehicle.vehicle_id}>{vehicle.label}</option>)}
              </select>
            </div>

            {selectedVehicle ? (
              <dl className="vehicle-facts">
                <div><dt>Модель</dt><dd>{selectedVehicle.model ?? 'Нет данных'}</dd></div>
                <div><dt>Двигатель</dt><dd>{selectedVehicle.engine_model}</dd></div>
                {selectedVehicle.fuel ? <div><dt>Топливо</dt><dd>{selectedVehicle.fuel}</dd></div> : null}
              </dl>
            ) : null}

            <div className="field-group">
              <label htmlFor="check">Акустическая проверка</label>
              <select
                id="check"
                value={selectedCheckId}
                onChange={(event) => {
                  setSelectedCheckId(event.target.value);
                  setMessages([]);
                  setNotice(null);
                  setError(null);
                  setConfirmOpen(false);
                  setConfirmed(false);
                }}
                disabled={!session || busy}
              >
                <option value="">Выберите запись</option>
                {selectedVehicle?.checks.map((check) => (
                  <option value={check.session_id} key={check.session_id}>{formatCheckDate(check.checked_at)} · {check.session_id}</option>
                ))}
              </select>
            </div>

            <button className="button button-primary diagnostic-button" type="button" onClick={() => void runDiagnostic()} disabled={!canDiagnose || busy}>
              {operation === 'diagnostic' ? 'Получаю результат…' : session?.session_id === selectedCheckId && session.diagnostic ? 'Показать сохранённый результат' : 'Получить диагностику'}
            </button>
            <p className="button-hint">Двигатель определяется по карточке машины. Повторное открытие той же проверки не запускает новый анализ.</p>

            {session ? (
              <div className="session-meta">
                <span>Сохранённые результат проверки и заявка</span>
                <button
                  className="button button-ghost snapshot-button"
                  type="button"
                  title="Загрузить сохранённые результат проверки и заявку. История чата будет очищена."
                  onClick={() => void refreshSnapshot()}
                  disabled={busy}
                >
                  {operation === 'restore' ? 'Загружаю…' : 'Загрузить результат и заявку'}
                </button>
                <p className="button-hint">История чата будет очищена. Новый анализ и отправка заявки не запускаются.</p>
                <details className="technical-details">
                  <summary>Технические подробности</summary>
                  <span>Состояние: {session.state}</span>
                  <code>{session.conversation_id}</code>
                  <span>Версия проекта: {session.revision}</span>
                </details>
              </div>
            ) : null}
          </section>

          <section className="safety-note">
            <span className="eyebrow">Безопасная работа</span>
            <ul>
              <li>Система показывает основание решения.</li>
              <li>Заявка отправляется только после вашего подтверждения.</li>
              <li>После сбоя сначала загружается сохранённое состояние.</li>
            </ul>
          </section>
        </aside>

        <main id="main-content" className="main-content" tabIndex={-1}>
          {notice ? <div className={`notice notice-${notice.tone}`} role="status">{notice.text}</div> : null}
          {error ? (
            <div className="error-banner" role="alert" tabIndex={-1}>
              <div>
                <strong>Операция не выполнена</strong>
                <p>{error.message}</p>
                <details className="technical-details"><summary>Технические подробности</summary><code>{error.code}</code></details>
              </div>
              {failedIntent === 'diagnose' && error.retryable ? (
                <button className="button button-secondary" type="button" onClick={() => void runDiagnostic()} disabled={busy}>Повторить получение результата</button>
              ) : null}
              {loadingVehicles ? null : vehicles.length === 0 ? (
                <button className="button button-secondary" type="button" onClick={() => void retryVehicleList()}>Повторить загрузку</button>
              ) : null}
            </div>
          ) : null}

          {loadingVehicles ? (
            <section className="empty-state panel" role="status"><span className="eyebrow">Подключение к серверу</span><h1>Загружаю машины и проверки</h1><p>После загрузки можно будет выбрать машину и запись.</p></section>
          ) : !session ? (
            <section className="empty-state panel">
              <span className="empty-number">01</span>
              <span className="eyebrow">Начало работы</span>
              <h1>Выберите машину, чтобы начать</h1>
              <p>Двигатель и доступные проверки появятся автоматически. До реального успеха номер заявки не показывается.</p>
            </section>
          ) : (
            <>
              <section className="context-heading">
                <div><span className="eyebrow">{session.vehicle.model ?? 'Нет данных'} · {session.vehicle.engine_model}</span><h1>{session.vehicle.label}</h1></div>
                {selectedCheck ? <code>{selectedCheck.session_id}</code> : <span className="muted">Проверка не выбрана</span>}
              </section>

              {!visibleSession ? (
                <StateNotice state="NO_CHECK" />
              ) : (
                <DiagnosticPanel session={visibleSession}>
                  {canPrepare ? (
                    <section className="create-draft-cta panel">
                      <div><span className="eyebrow">Применимая инструкция подтверждена</span><h2>Следующий шаг — проект заявки</h2><p>Проверьте рекомендацию и создайте проект. Отправка произойдёт позже и только после вашего отдельного подтверждения.</p></div>
                      <button className="button button-primary" type="button" onClick={() => void createDraft()} disabled={busy}>{operation === 'draft' ? 'Создаю проект…' : 'Создать проект заявки'}</button>
                    </section>
                  ) : null}
                </DiagnosticPanel>
              )}

              {visibleSession ? (
                <InspectionPanel
                  session={visibleSession}
                  busy={busy}
                  onResult={(result) => void recordInspectionResult(result)}
                />
              ) : null}

              {visibleSession?.active_draft ? (
                <DraftCard
                  session={visibleSession}
                  busy={busy}
                  onUrgencyChange={(urgency) => void changeUrgency(urgency)}
                  onConfirm={() => {
                    setConfirmed(false);
                    setConfirmOpen(true);
                    setNotice(null);
                  }}
                />
              ) : null}

              {submitUncertain && visibleSession?.state === 'DRAFT_READY' ? (
                <div className="inline-warning" role="alert"><strong>Не повторяйте отправку без проверки.</strong> Предыдущий исход неизвестен; ручной повтор может создать дубликат. Потребуется новое подтверждение.</div>
              ) : null}

              <ChatPanel
                messages={messages}
                value={question}
                suggestion={chatSuggestion}
                onChange={setQuestion}
                onSubmit={() => void sendMessage()}
                onSuggest={(suggestedQuestion) => void sendMessage(suggestedQuestion)}
                disabled={!canChat || busy}
                busy={operation === 'chat'}
              />
            </>
          )}
        </main>
      </div>

      <footer className="app-footer"><span>Цифровой механик</span><span>Ответы и заявки опираются на руководства выбранного двигателя</span></footer>

      <ConfirmDialog
        open={confirmOpen}
        session={visibleSession}
        confirmed={confirmed}
        busy={operation === 'submit'}
        duplicateWarning={submitUncertain}
        onConfirmedChange={setConfirmed}
        onCancel={() => { setConfirmOpen(false); setConfirmed(false); }}
        onSubmit={() => void submitDraft()}
      />
    </div>
  );
}
