import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import App from './App';
import { ApiError } from './api/errors';
import { MockApi } from './api/mock';
import type { SessionSnapshot } from './api/types';
import { SourceList } from './components/SourceList';

async function openReadySession(api: MockApi) {
  const user = userEvent.setup();
  render(<App api={api} />);
  const vehicle = await screen.findByLabelText('Машина');
  await user.selectOptions(vehicle, 'uaz-452-01');
  const check = screen.getByLabelText('Акустическая проверка');
  await waitFor(() => expect(check).toBeEnabled());
  await user.selectOptions(check, 'uaz452-ready');
  await user.click(screen.getByRole('button', { name: 'Получить диагностику' }));
  await screen.findByText('Можно подготовить проект заявки');
  return user;
}

async function confirmCurrentDraft(user: ReturnType<typeof userEvent.setup>) {
  await user.click(screen.getByRole('button', { name: 'Проверить и подтвердить' }));
  const dialog = await screen.findByRole('dialog');
  await user.click(within(dialog).getByRole('checkbox'));
  await user.click(within(dialog).getByRole('button', { name: 'Подтвердить и отправить' }));
}

describe('Регрессии повторного аудита', () => {
  it('восстанавливает предупреждение о дубле из серверного snapshot после перезагрузки', async () => {
    const api = new MockApi({ delay: 0 });
    const created = await api.createConversation('uaz-452-01');
    const ready = await api.runDiagnostic(created.conversation_id, 'uaz452-ready', 0);
    const drafted = await api.createDraft(created.conversation_id, ready.revision);
    api.setFault('submit-toir-timeout');
    await expect(api.submitDraft(
      created.conversation_id,
      drafted.draft.draft_id,
      drafted.session.revision,
      true,
    )).rejects.toMatchObject({ code: 'TOIR_TIMEOUT' });
    const stored = await api.getConversation(created.conversation_id);
    expect(stored.submit_outcome_unknown).toBe(true);
    localStorage.setItem('digital-mechanic.conversation-id', created.conversation_id);

    const user = userEvent.setup();
    render(<App api={api} />);
    await screen.findByText(/Предыдущий исход неизвестен/);
    await user.click(screen.getByRole('button', { name: 'Проверить и подтвердить' }));
    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByText(/Ручной повтор может создать дубликат/)).toBeInTheDocument();
    expect(api.calls.filter((call) => call.path.endsWith('/submit'))).toHaveLength(1);
  });

  it('сохраняет предупреждение, даже если восстановление после спорной отправки не удалось', async () => {
    const api = new MockApi({ delay: 0 });
    const user = await openReadySession(api);
    await user.click(screen.getByRole('button', { name: 'Создать проект заявки' }));
    await screen.findByRole('heading', { name: 'Заявка на обслуживание' });
    api.setFault('submit-unknown-network');
    vi.spyOn(api, 'getConversation').mockRejectedValueOnce(
      new ApiError('NETWORK_ERROR', 'Нет связи при восстановлении.', 0, true),
    );

    await confirmCurrentDraft(user);

    await screen.findByText(/Предыдущий исход неизвестен/);
    expect(screen.getByText('Нет связи при восстановлении.')).toBeInTheDocument();
    expect(api.calls.filter((call) => call.path.endsWith('/submit'))).toHaveLength(1);
  });

  it('очищает чат сразу при выборе другой записи', async () => {
    const api = new MockApi({ delay: 0 });
    const user = await openReadySession(api);
    await user.type(screen.getByLabelText('Ваш вопрос'), 'Проверка контекста');
    await user.click(screen.getByRole('button', { name: 'Спросить' }));
    const answer = await screen.findByText(/Это отдельный поиск по вашему вопросу/);

    await user.selectOptions(screen.getByLabelText('Акустическая проверка'), 'uaz452-normal');

    expect(answer).not.toBeInTheDocument();
    expect(screen.queryByText('Проверка контекста')).not.toBeInTheDocument();
  });

  it('различает источники одного chunk с разными цитатами без duplicate keys', () => {
    const consoleError = vi.spyOn(console, 'error').mockImplementation(() => {});
    const sources: SessionSnapshot['sources'] = [
      { document: 'Руководство', page: 10, chunk_id: 'same-chunk', quote: 'Первая цитата.' },
      { document: 'Руководство', page: 10, chunk_id: 'same-chunk', quote: 'Вторая цитата.' },
    ];

    render(<SourceList sources={sources} title="Источники" />);

    expect(screen.getByText(/Первая цитата/)).toBeInTheDocument();
    expect(screen.getByText(/Вторая цитата/)).toBeInTheDocument();
    expect(consoleError.mock.calls.flat().join(' ')).not.toMatch(/same key|duplicate key/i);
    consoleError.mockRestore();
  });
});
