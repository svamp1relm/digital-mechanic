import { afterEach, describe, expect, it, vi } from 'vitest';
import { BackendApi } from './api/client';
import { MockApi } from './api/mock';
import { createApi } from './config';

afterEach(() => vi.unstubAllEnvs());

describe('выбор API', () => {
  it('по умолчанию подключает реальный backend', () => {
    vi.stubEnv('VITE_API_MODE', '');
    expect(createApi()).toBeInstanceOf(BackendApi);
  });

  it('включает in-memory мок только явно', () => {
    vi.stubEnv('VITE_API_MODE', 'mock');
    expect(createApi()).toBeInstanceOf(MockApi);
  });
});
