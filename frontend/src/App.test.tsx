import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import App from './App';
import { ApiError } from './api/errors';
import { MockApi } from './api/mock';
import type { SessionSnapshot } from './api/types';
import { DiagnosticPanel } from './components/DiagnosticPanel';

async function selectCheck(api: MockApi, checkId = 'uaz452-ready') {
  const user = userEvent.setup();
  render(<App api={api} />);
  const vehicle = await screen.findByLabelText('Машина');
  await screen.findByRole('option', { name: 'УАЗ-452 · А123ВЕ 777' });
  await user.selectOptions(vehicle, 'uaz-452-01');
  const check = screen.getByLabelText('Акустическая проверка');
  await waitFor(() => expect(check).toBeEnabled());
  await user.selectOptions(check, checkId);
  await user.click(screen.getByRole('button', { name: 'Получить диагностику' }));
  return user;
}

async function selectYamzCheck(api: MockApi, checkId = 'S-0005') {
  const user = userEvent.setup();
  render(<App api={api} />);
  const vehicle = await screen.findByLabelText('Машина');
  await screen.findByRole('option', { name: 'МАЗ МАЗ-5337 · Г-102' });
  await user.selectOptions(vehicle, 'M333YK47');
  const check = screen.getByLabelText('Акустическая проверка');
  await waitFor(() => expect(check).toBeEnabled());
  await user.selectOptions(check, checkId);
  await user.click(screen.getByRole('button', { name: 'Получить диагностику' }));
  return user;
}

async function draftScreen(api: MockApi) {
  const user = await selectCheck(api);
  await screen.findByText('Можно подготовить проект заявки');
  await user.click(screen.getByRole('button', { name: 'Создать проект заявки' }));
  await screen.findByRole('heading', { name: 'Заявка на обслуживание' });
  return user;
}

async function confirmAndSubmit(user: ReturnType<typeof userEvent.setup>) {
  await user.click(screen.getByRole('button', { name: 'Проверить и подтвердить' }));
  const dialog = await screen.findByRole('dialog');
  await user.click(within(dialog).getByRole('checkbox'));
  await user.click(within(dialog).getByRole('button', { name: 'Подтвердить и отправить' }));
}

describe('G2: обязательный путь', () => {
  it('проходит диагностику → draft → чат → подтверждение → номер', async () => {
    const api = new MockApi({ delay: 0 });
    const user = await draftScreen(api);
    const searchDetails = screen.getByText('Сведения о поиске по руководствам').closest('details');
    expect(searchDetails).not.toBeNull();
    expect(within(searchDetails as HTMLElement).getByText(/Score — лексическое покрытие/)).toBeInTheDocument();

    const question = 'Как проверить выжимной подшипник и привод сцепления?';
    await user.type(screen.getByLabelText('Ваш вопрос'), question);
    await user.click(screen.getByRole('button', { name: 'Спросить' }));
    const answer = await screen.findByText(/Это отдельный поиск по вашему вопросу/);
    const answerCard = answer.closest('.message-assistant');
    expect(answerCard).not.toBeNull();
    expect(answer).toHaveTextContent('сцепления');
    expect(answer).not.toHaveTextContent('натяжителя и успокоителя');
    expect(within(answerCard as HTMLElement).getByText('Страница 119 PDF')).toBeInTheDocument();
    expect(within(answerCard as HTMLElement).queryByText('Страница 117 PDF')).not.toBeInTheDocument();

    await confirmAndSubmit(user);
    await screen.findByText('TOIR-2026-0042');
    expect(screen.getByText('Заявка TOIR-2026-0042 успешно принята.')).toBeInTheDocument();

    expect(api.calls.filter((call) => call.path.endsWith('/submit'))).toHaveLength(1);
    expect(api.calls.find((call) => call.path.endsWith('/messages'))?.body).toEqual({
      text: question,
      expected_revision: 2,
    });
    expect(api.calls.find((call) => call.path.endsWith('/submit'))?.body).toEqual({
      revision: 2,
      confirmed: true,
    });
  });

  it('позволяет изменить приоритет и требует подтверждение новой revision', async () => {
    const api = new MockApi({ delay: 0 });
    const user = await draftScreen(api);

    await user.selectOptions(screen.getByLabelText('Итоговый приоритет по решению механика'), 'low');
    await screen.findByText('Приоритет изменён механиком; требуется новое подтверждение.');
    expect(screen.getByText('Предложение системы: высокий.')).toBeInTheDocument();
    expect(screen.getByText('Машина работает; узел проверяется на следующей проверке.')).toBeInTheDocument();
    await confirmAndSubmit(user);
    await screen.findByText('TOIR-2026-0042');

    expect(api.calls.find((call) => call.path.endsWith('/urgency'))?.body).toEqual({
      urgency: 'low',
      expected_revision: 2,
    });
    expect(api.calls.find((call) => call.path.endsWith('/submit'))?.body).toEqual({
      revision: 3,
      confirmed: true,
    });
    expect(api.calls.filter((call) => call.path.endsWith('/submit'))).toHaveLength(1);
  });

  it('показывает собственные document/page/quote проекта и не отправляет его содержимое', async () => {
    const api = new MockApi({ delay: 0 });
    await draftScreen(api);
    const draft = screen.getByRole('heading', { name: 'Заявка на обслуживание' }).closest('.draft-card') as HTMLElement;
    expect(within(draft).getAllByText('Страница 117 PDF')).toHaveLength(1);
    expect(within(draft).getByText(/Посторонний шум сцепления/)).toBeInTheDocument();
  });

  it('отправляет контекстную подсказку одним нажатием', async () => {
    const api = new MockApi({ delay: 0 });
    const user = await selectCheck(api);
    const question = 'Как проверить сцепление и его привод при шуме по руководству ЗМЗ-409?';

    await user.click(screen.getByRole('button', { name: `Спросить: ${question}` }));
    await screen.findByText(/Это отдельный поиск по вашему вопросу/);

    const calls = api.calls.filter((call) => call.path.endsWith('/messages'));
    expect(calls).toHaveLength(1);
    expect(calls[0].body).toMatchObject({ text: question, expected_revision: 1 });
  });
});

describe('G2: безопасный submit', () => {
  it('блокирует повторный submit при двойном клике', async () => {
    const api = new MockApi({ delay: 20 });
    const user = await draftScreen(api);
    await user.click(screen.getByRole('button', { name: 'Проверить и подтвердить' }));
    const dialog = await screen.findByRole('dialog');
    await user.click(within(dialog).getByRole('checkbox'));
    const submit = within(dialog).getByRole('button', { name: 'Подтвердить и отправить' });
    await user.dblClick(submit);

    await screen.findByText('TOIR-2026-0042');
    expect(api.calls.filter((call) => call.path.endsWith('/submit'))).toHaveLength(1);
  });

  it('закрывает stale submit, получает snapshot и не повторяет запрос', async () => {
    const api = new MockApi({ delay: 0 });
    const user = await draftScreen(api);
    api.setFault('stale-submit');
    await confirmAndSubmit(user);

    await screen.findByText(/Версия проекта изменилась\. Старое подтверждение снято/);
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(screen.queryByText('TOIR-2026-0042')).not.toBeInTheDocument();
    expect(api.calls.filter((call) => call.path.endsWith('/submit'))).toHaveLength(1);
    expect(api.calls.at(-1)?.method).toBe('GET');

    await user.click(screen.getByRole('button', { name: 'Проверить и подтвердить' }));
    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByRole('checkbox')).not.toBeChecked();
    expect(within(dialog).getByRole('button', { name: 'Подтвердить и отправить' })).toBeDisabled();
  });

  it('после обрыва с принятой заявкой показывает номер из snapshot без retry', async () => {
    const api = new MockApi({ delay: 0 });
    const user = await draftScreen(api);
    api.setFault('submit-accepted-network');
    await confirmAndSubmit(user);

    await screen.findByText('TOIR-2026-0042');
    expect(screen.getByText(/Отправка подтверждена: заявка/)).toBeInTheDocument();
    expect(api.calls.filter((call) => call.path.endsWith('/submit'))).toHaveLength(1);
    expect(api.calls.at(-1)?.path).toMatch(/^\/conversations\/conversation-1$/);
  });

  it.each([
    'submit-unknown-network',
    'submit-toir-timeout',
    'submit-toir-bad-response',
    'submit-backend-bad-response',
  ] as const)('при %s требует нового подтверждения и предупреждает о дубле', async (fault) => {
    const api = new MockApi({ delay: 0 });
    const user = await draftScreen(api);
    api.setFault(fault);
    await confirmAndSubmit(user);

    await screen.findByText(/Исход внешней отправки неизвестен/);
    expect(screen.queryByText('TOIR-2026-0042')).not.toBeInTheDocument();
    expect(api.calls.filter((call) => call.path.endsWith('/submit'))).toHaveLength(1);

    await user.click(screen.getByRole('button', { name: 'Проверить и подтвердить' }));
    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByText(/Ручной повтор может создать дубликат/)).toBeInTheDocument();
    expect(within(dialog).getByRole('checkbox')).not.toBeChecked();
    expect(within(dialog).getByRole('button', { name: 'Подтвердить и отправить' })).toBeDisabled();
  });
});

describe('G2: ошибки и негативные состояния', () => {
  it.each([
    ['uaz452-normal', 'Акустическая картина в норме'],
    ['uaz452-retry', 'Запись непригодна для проверки'],
    ['uaz452-unconfirmed', 'Отклонение не подтверждено'],
    ['uaz452-missing', 'Применимая инструкция не найдена'],
  ])('показывает %s без доступного draft', async (checkId, title) => {
    const api = new MockApi({ delay: 0 });
    await selectCheck(api, checkId);
    await screen.findByText(title);
    expect(screen.queryByRole('button', { name: 'Создать проект заявки' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Проверить и подтвердить' })).not.toBeInTheDocument();
    expect(screen.queryByText('TOIR-2026-0042')).not.toBeInTheDocument();
    if (checkId === 'uaz452-retry') {
      expect(screen.getByText('Ошибка записи')).toBeInTheDocument();
      expect(screen.getAllByText('Нет данных').length).toBeGreaterThanOrEqual(3);
      expect(screen.getByText(/Звук неразборчив.*Выберите другую запись/)).toBeInTheDocument();
    }
    if (checkId === 'uaz452-unconfirmed') {
      expect(screen.getByText('С помехами')).toBeInTheDocument();
      expect(screen.getByText(/Получено: 42%; минимум для создания заявки — 50%/)).toBeInTheDocument();
      expect(screen.getByText(/42% ниже порога кандидата 50%/)).toBeInTheDocument();
    }
  });

  it('показывает отсутствие ответа без чужих источников и не меняет draft', async () => {
    const api = new MockApi({ delay: 0 });
    const user = await draftScreen(api);
    await user.type(screen.getByLabelText('Ваш вопрос'), 'Какая стоимость ремонта?');
    await user.click(screen.getByRole('button', { name: 'Спросить' }));
    const answer = await screen.findByText(/Ответ не найден в доступном индексе/);
    const answerCard = answer.closest('.message-assistant') as HTMLElement;
    expect(within(answerCard).getByText('Ответ не подкреплён найденным фрагментом руководства.')).toBeInTheDocument();
    expect(within(answerCard).queryByText(/Страница \d+ PDF/)).not.toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Заявка на обслуживание' })).toBeInTheDocument();
    expect(api.calls.find((call) => call.path.endsWith('/messages'))?.body).toMatchObject({ expected_revision: 2 });
  });

  it('после stale chat восстанавливает snapshot без переноса старых сообщений и автоповтора', async () => {
    const api = new MockApi({ delay: 0 });
    const user = await selectCheck(api);
    await screen.findByText('Можно подготовить проект заявки');
    await user.type(screen.getByLabelText('Ваш вопрос'), 'Первый вопрос');
    await user.click(screen.getByRole('button', { name: 'Спросить' }));
    await screen.findByText(/Это отдельный поиск по вашему вопросу/);

    api.setFault('stale-chat');
    await user.type(screen.getByLabelText('Ваш вопрос'), 'Второй вопрос');
    await user.click(screen.getByRole('button', { name: 'Спросить' }));
    await screen.findByText(/Контекст обновлён/);

    expect(screen.getByLabelText('Ваш вопрос')).toHaveValue('Второй вопрос');
    expect(screen.queryByText(/Это отдельный поиск по вашему вопросу/)).not.toBeInTheDocument();
    expect(api.calls.filter((call) => call.path.endsWith('/messages'))).toHaveLength(2);
    expect(api.calls.at(-1)).toMatchObject({ method: 'GET', path: '/conversations/conversation-1' });
  });

  it('отличает технический retry диагностики от новой записи', async () => {
    const api = new MockApi({ delay: 0, fault: 'diagnostic-error' });
    const user = await selectCheck(api);
    const error = await screen.findByRole('alert');
    expect(within(error).getByText('ML_UNAVAILABLE')).toBeInTheDocument();
    await user.click(within(error).getByRole('button', { name: 'Повторить получение результата' }));
    await screen.findByText('Можно подготовить проект заявки');
    expect(api.calls.filter((call) => call.path.endsWith('/diagnostics'))).toHaveLength(2);
  });

  it('после stale draft только обновляет snapshot и ждёт новой команды', async () => {
    const api = new MockApi({ delay: 0 });
    await selectCheck(api);
    await screen.findByText('Можно подготовить проект заявки');
    api.setFault('stale-draft');
    await userEvent.click(screen.getByRole('button', { name: 'Создать проект заявки' }));
    await screen.findByText(/Проект изменился до создания/);
    expect(api.calls.filter((call) => call.path.endsWith('/ticket-drafts'))).toHaveLength(1);
    expect(screen.queryByRole('heading', { name: 'Заявка на обслуживание' })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Создать проект заявки' })).toBeEnabled();
  });

  it('при потере сессии очищает старый контекст и не выдумывает номер', async () => {
    const api = new MockApi({ delay: 0 });
    const user = await draftScreen(api);
    api.setFault('session-lost');
    await user.click(screen.getByRole('button', { name: 'Загрузить результат и заявку' }));
    await screen.findByText(/Сессия недоступна после перезапуска сервера/);
    expect(screen.getByRole('heading', { name: 'Выберите машину, чтобы начать' })).toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: 'Заявка на обслуживание' })).not.toBeInTheDocument();
    expect(screen.queryByText('TOIR-2026-0042')).not.toBeInTheDocument();
    expect(localStorage.getItem('digital-mechanic.conversation-id')).toBeNull();
  });
});

describe('G2: восстановление', () => {
  it('восстанавливает сохранённый conversation_id через GET snapshot', async () => {
    const api = new MockApi({ delay: 0 });
    let restored: SessionSnapshot | null = null;
    const created = await api.createConversation('uaz-452-01');
    restored = await api.runDiagnostic(created.conversation_id, 'uaz452-normal', 0);
    localStorage.setItem('digital-mechanic.conversation-id', restored.conversation_id);
    api.calls.length = 0;

    render(<App api={api} />);
    await screen.findByText('Акустическая картина в норме');
    expect(api.calls.map((call) => call.path)).toEqual(['/vehicles', '/conversations/conversation-1']);
    expect(screen.getByLabelText('Машина')).toHaveValue('uaz-452-01');
    expect(screen.getByLabelText('Акустическая проверка')).toHaveValue('uaz452-normal');
  });

  it('восстанавливает snapshot, даже если список машин временно недоступен', async () => {
    const api = new MockApi({ delay: 0 });
    const created = await api.createConversation('uaz-452-01');
    const restored = await api.runDiagnostic(created.conversation_id, 'uaz452-normal', 0);
    localStorage.setItem('digital-mechanic.conversation-id', restored.conversation_id);
    vi.spyOn(api, 'listVehicles').mockRejectedValue(new ApiError(
      'DATA_UNAVAILABLE',
      'Список машин временно недоступен.',
      503,
      true,
    ));

    render(<App api={api} />);
    await screen.findByText('Акустическая картина в норме');

    expect(screen.getByRole('alert')).toHaveTextContent('Список машин временно недоступен.');
    expect(screen.getByLabelText('Акустическая проверка')).toHaveValue('uaz452-normal');
  });

  it('восстанавливает номер только из сохранённого SUBMITTED snapshot без повторного submit', async () => {
    const api = new MockApi({ delay: 0 });
    const created = await api.createConversation('uaz-452-01');
    const ready = await api.runDiagnostic(created.conversation_id, 'uaz452-ready', 0);
    const drafted = await api.createDraft(created.conversation_id, ready.revision);
    const submitted = await api.submitDraft(
      created.conversation_id,
      drafted.draft.draft_id,
      drafted.session.revision,
      true,
    );
    localStorage.setItem('digital-mechanic.conversation-id', created.conversation_id);
    api.calls.length = 0;

    render(<App api={api} />);
    await screen.findByText(submitted.ticket_number);

    expect(screen.getByText(/Данные диалога восстановлены с сервера/)).toBeInTheDocument();
    expect(api.calls.map((call) => call.path)).toEqual(['/vehicles', '/conversations/conversation-1']);
    expect(api.calls.some((call) => call.path.endsWith('/submit'))).toBe(false);
  });
});

describe('Справка', () => {
  it('открывается из шапки, объясняет порядок работы и термины без раздела API', async () => {
    const user = userEvent.setup();
    render(<App api={new MockApi({ delay: 0 })} />);

    await user.click(screen.getByRole('button', { name: 'Справка' }));
    const dialog = screen.getByRole('dialog', { name: 'Справка' });
    expect(within(dialog).getByRole('tab', { name: 'Как пользоваться' })).toHaveAttribute('aria-selected', 'true');
    expect(within(dialog).getByText('Выберите машину и запись')).toBeInTheDocument();
    expect(within(dialog).getByText('Проверьте и отправьте заявку')).toBeInTheDocument();
    expect(within(dialog).queryByRole('tab', { name: 'API' })).not.toBeInTheDocument();

    await user.click(within(dialog).getByRole('tab', { name: 'Термины' }));
    expect(within(dialog).getByText('Акустическая проверка')).toBeInTheDocument();
    expect(within(dialog).getByText('ТОиР')).toBeInTheDocument();
    expect(within(dialog).getByText('ГРМ')).toBeInTheDocument();
    expect(within(dialog).getByText('Дефектовка')).toBeInTheDocument();
    expect(within(dialog).getByText('Оценка отклонения')).toBeInTheDocument();
    expect(within(dialog).getByText('Загрузка сохранённого результата')).toBeInTheDocument();
    expect(within(dialog).getByText(/Кнопка «Загрузить результат и заявку»/)).toBeInTheDocument();
    expect(within(dialog).queryByText('Snapshot')).not.toBeInTheDocument();

    await user.click(within(dialog).getByRole('button', { name: 'Закрыть справку' }));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });
});

describe('UX механика', () => {
  it('сортирует машины по алфавиту независимо от порядка API', async () => {
    render(<App api={new MockApi({ delay: 0 })} />);
    const vehicle = await screen.findByLabelText('Машина');
    await screen.findByRole('option', { name: 'МАЗ МАЗ-5337 · Г-102' });

    expect(within(vehicle).getAllByRole('option').map((option) => option.textContent)).toEqual([
      'Выберите машину',
      'ГАЗель Next · В456ОР 750',
      'МАЗ МАЗ-5337 · Г-102',
      'УАЗ Patriot · Е012КХ 799',
      'УАЗ-452 · А123ВЕ 777',
    ]);
  });

  it('размещает следующее действие до технических подробностей', async () => {
    const api = new MockApi({ delay: 0 });
    await selectCheck(api);

    const explanation = screen.getByRole('heading', { name: 'Что проверить на машине' }).closest('.explanation-panel') as HTMLElement;
    const action = screen.getByRole('button', { name: 'Создать проект заявки' }).closest('.create-draft-cta') as HTMLElement;
    const sources = screen.getByText('Источники рекомендации').closest('.sources') as HTMLElement;
    const details = screen.getByText('Технические подробности проверки').closest('details') as HTMLElement;

    expect(explanation.compareDocumentPosition(action) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(action.compareDocumentPosition(sources) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(action.compareDocumentPosition(details) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it('различает сохранённый результат и загрузку состояния с предупреждением о чате', async () => {
    const api = new MockApi({ delay: 0 });
    await selectCheck(api);

    expect(screen.getByRole('button', { name: 'Показать сохранённый результат' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Загрузить результат и заявку' })).toBeInTheDocument();
    expect(screen.getByText(/История чата будет очищена\. Новый анализ/)).toBeInTheDocument();
  });

  it('показывает несовместимость F08 без ложного предупреждения о низкой уверенности', async () => {
    const api = new MockApi({ delay: 0 });
    const created = await api.createConversation('uaz-452-01');
    const ready = await api.runDiagnostic(created.conversation_id, 'uaz452-ready', 0);
    const session: SessionSnapshot = {
      ...ready,
      state: 'ANOMALY_UNCONFIRMED',
      can_create_draft: false,
      decision_reasons: ['ml_engine_incompatible', 'ticket_forbidden'],
      diagnostic: {
        ...ready.diagnostic!,
        anomaly_type: 'F08',
        anomaly_title: 'Дизельная топливоподача',
        confidence: 0.97,
        signal_quality: 'good',
      },
    };
    render(<DiagnosticPanel session={session} />);

    expect(screen.getByText('Результат анализа несовместим с карточкой машины.')).toBeInTheDocument();
    expect(screen.queryByText('Низкая уверенность в отклонении.')).not.toBeInTheDocument();
    expect(screen.queryByText(/менее шумных условиях/)).not.toBeInTheDocument();
  });
});

describe('F08: результат осмотра установочных меток', () => {
  it('при несовпадении открывает проект по п. 5.12.1 без автоматического submit и ввода угла', async () => {
    const api = new MockApi({ delay: 0 });
    const user = await selectYamzCheck(api);
    const panel = (await screen.findByRole('heading', { name: 'Проверка установочных меток' })).closest('.inspection-panel') as HTMLElement;

    await user.click(within(panel).getByRole('button', { name: 'Метки не совпадают' }));
    await within(panel).findByText('Осмотр подтвердил нарушение установки угла.');
    expect(screen.queryByRole('spinbutton')).not.toBeInTheDocument();
    expect(screen.queryByLabelText(/измеренн.*угол|угол.*градус/i)).not.toBeInTheDocument();
    expect(api.calls.filter((call) => call.path.endsWith('/submit'))).toHaveLength(0);

    await user.click(screen.getByRole('button', { name: 'Создать проект заявки' }));
    const draft = (await screen.findByRole('heading', { name: 'Заявка на обслуживание' })).closest('.draft-card') as HTMLElement;
    expect(within(draft).getByText(/Проверить угол опережения впрыска.*п\. 5\.12\.1 РК/)).toBeInTheDocument();
    expect(within(draft).getAllByText('Страница 255 PDF')).toHaveLength(2);
    expect(within(draft).getByText(/5\.12\.1 Установка топливного насоса/)).toBeInTheDocument();
    expect(api.calls.filter((call) => call.path.endsWith('/submit'))).toHaveLength(0);
  });

  it('при совпадении не создаёт angle-draft и не переносит осмотр на новую проверку', async () => {
    const api = new MockApi({ delay: 0 });
    const user = await selectYamzCheck(api);
    const panel = (await screen.findByRole('heading', { name: 'Проверка установочных меток' })).closest('.inspection-panel') as HTMLElement;

    await user.click(within(panel).getByRole('button', { name: 'Метки совпали' }));
    await within(panel).findByText('Гипотеза раннего впрыска не подтверждена.');
    expect(within(panel).getByText(/Двигатель не объявляется исправным/)).toBeInTheDocument();
    expect(screen.queryByText('Акустическая картина в норме')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Создать проект заявки' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Проверить и подтвердить' })).not.toBeInTheDocument();
    expect(screen.queryByRole('spinbutton')).not.toBeInTheDocument();
    await expect(api.createDraft('conversation-1', 1)).rejects.toMatchObject({ code: 'INVALID_STATE' });
    expect(api.calls.filter((call) => call.path.endsWith('/submit'))).toHaveLength(0);

    await user.selectOptions(screen.getByLabelText('Акустическая проверка'), 'S-0006');
    expect(screen.queryByRole('heading', { name: 'Проверка установочных меток' })).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Получить диагностику' }));
    await screen.findByText('Акустическая картина в норме');
    expect(screen.queryByRole('heading', { name: 'Проверка установочных меток' })).not.toBeInTheDocument();
    expect(screen.queryByText('Гипотеза раннего впрыска не подтверждена.')).not.toBeInTheDocument();
    expect(api.calls.filter((call) => call.path.endsWith('/submit'))).toHaveLength(0);
  });
});
