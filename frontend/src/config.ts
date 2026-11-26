import { BackendApi } from './api/client';
import { MockApi } from './api/mock';
import type { ConversationApi } from './api/types';

export function createApi(): ConversationApi {
  return import.meta.env.VITE_API_MODE === 'backend' ? new BackendApi() : new MockApi();
}
