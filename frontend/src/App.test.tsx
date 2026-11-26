import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';
import App from './App';
import { MockApi } from './api/mock';
import type { SessionSnapshot } from './api/types';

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

describe('G1: обязательный путь', () => {
  it('проходит диагностику → draft → чат → подтверждение → номер', async () => {
    const api = new MockApi({ delay: 0 });
    const user = await draftScreen(api);

    await user.type(screen.getByLabelText('Ваш вопрос'), 'Что проверить перед снятием натяжителя?');
    await user.click(screen.getByRole('button', { name: 'Спросить' }));
    const answer = await screen.findByText(/Это отдельный поиск по вашему вопросу/);
    const answerCard = answer.closest('.message-assistant');
    expect(answerCard).not.toBeNull();
    expect(within(answerCard as HTMLElement).getByText('Страница 119 PDF')).toBeInTheDocument();
    expect(within(answerCard as HTMLElement).queryByText('Страница 117 PDF')).not.toBeInTheDocument();

    await confirmAndSubmit(user);
    await screen.findByText('TOIR-2026-0042');
    expect(screen.getByText('Заявка TOIR-2026-0042 успешно принята.')).toBeInTheDocument();

    expect(api.calls.filter((call) => call.path.endsWith('/submit'))).toHaveLength(1);
    expect(api.calls.find((call) => call.path.endsWith('/messages'))?.body).toEqual({
      text: 'Что проверить перед снятием натяжителя?',
      expected_revision: 2,
    });
    expect(api.calls.find((call) => call.path.endsWith('/submit'))?.body).toEqual({
      revision: 2,
      confirmed: true,
    });
  });

  it('показывает собственные document/page/quote проекта и не отправляет его содержимое', async () => {
    const api = new MockApi({ delay: 0 });
    await draftScreen(api);
    const draft = screen.getByRole('heading', { name: 'Заявка на обслуживание' }).closest('.draft-card') as HTMLElement;
    expect(within(draft).getAllByText('Страница 117 PDF')).toHaveLength(1);
    expect(within(draft).getByText(/Посторонний шум в области привода ГРМ/)).toBeInTheDocument();
  });
});

describe('G1: безопасный submit', () => {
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

    await screen.findByText(/Revision изменилась\. Старое подтверждение снято/);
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
    expect(screen.getByText(/Отправка подтверждена snapshot/)).toBeInTheDocument();
    expect(api.calls.filter((call) => call.path.endsWith('/submit'))).toHaveLength(1);
    expect(api.calls.at(-1)?.path).toMatch(/^\/conversations\/conversation-1$/);
  });

  it.each(['submit-unknown-network', 'submit-toir-timeout'] as const)('при %s требует нового подтверждения и предупреждает о дубле', async (fault) => {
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

describe('G1: ошибки и негативные состояния', () => {
  it.each([
    ['uaz452-normal', 'Акустическая картина в норме'],
    ['uaz452-retry', 'Результат нельзя использовать'],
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
      expect(screen.getAllByText('Нет данных').length).toBeGreaterThanOrEqual(3);
      expect(screen.getByText(/Повторное получение этого результата не создаёт новую запись/)).toBeInTheDocument();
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
    await user.click(screen.getByRole('button', { name: 'Получить snapshot' }));
    await screen.findByText(/Сессия недоступна после перезапуска сервера/);
    expect(screen.getByRole('heading', { name: 'Выберите машину, чтобы начать' })).toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: 'Заявка на обслуживание' })).not.toBeInTheDocument();
    expect(screen.queryByText('TOIR-2026-0042')).not.toBeInTheDocument();
    expect(localStorage.getItem('digital-mechanic.conversation-id')).toBeNull();
  });
});

describe('G1: восстановление', () => {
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
});
