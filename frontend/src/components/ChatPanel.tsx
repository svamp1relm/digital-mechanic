import type { FormEvent } from 'react';
import type { ChatMessage } from '../api/types';
import type { ChatSuggestion } from '../domain/suggestions';
import { SourceList } from './SourceList';

interface ChatPanelProps {
  messages: ChatMessage[];
  value: string;
  suggestion: ChatSuggestion | null;
  onChange: (value: string) => void;
  onSubmit: () => void;
  onSuggest: (question: string) => void;
  disabled: boolean;
  busy: boolean;
}

export function ChatPanel({ messages, value, suggestion, onChange, onSubmit, onSuggest, disabled, busy }: ChatPanelProps) {
  function submit(event: FormEvent) {
    event.preventDefault();
    onSubmit();
  }

  return (
    <section className="panel chat-panel" aria-labelledby="chat-title">
      <div className="section-heading">
        <div>
          <span className="eyebrow">Отдельный поиск по руководствам</span>
          <h2 id="chat-title">Вопрос по этой машине</h2>
        </div>
        <span className="revision">Не изменяет проект заявки</span>
      </div>

      <div className="messages" aria-live="polite" aria-relevant="additions">
        {messages.length === 0 ? (
          <div className="chat-empty">
            <strong>{suggestion ? 'Подсказка по текущей проверке' : 'Уточните процедуру или норматив'}</strong>
            {suggestion ? (
              <button
                className="chat-suggestion"
                type="button"
                onClick={() => onSuggest(suggestion.question)}
                disabled={disabled || busy}
                aria-label={`Спросить: ${suggestion.question}`}
              >
                <strong>{suggestion.label}</strong>
                <span>Спросить по этому случаю</span>
              </button>
            ) : (
              <p>Можно спросить процедуру, норматив или термин, например OCR. Ответы по руководству получат собственные ссылки.</p>
            )}
          </div>
        ) : messages.map((message) => (
          <article className={`message message-${message.role}`} key={message.id}>
            <span className="message-author">{message.role === 'mechanic' ? 'Вы' : 'Цифровой механик'}</span>
            <p>{message.text}</p>
            {message.role === 'assistant' ? (
              <SourceList
                sources={message.sources}
                title="Источники этого ответа"
                emptyText="Ответ не подкреплён найденным фрагментом руководства."
              />
            ) : null}
          </article>
        ))}
        {busy ? <div className="typing" role="status">Ищу ответ в руководстве для выбранного двигателя…</div> : null}
      </div>

      <form className="chat-form" onSubmit={submit}>
        <label htmlFor="chat-question">Ваш вопрос</label>
        <textarea
          id="chat-question"
          value={value}
          onChange={(event) => onChange(event.target.value)}
          placeholder={disabled ? 'Сначала получите результат проверки' : 'Опишите, что нужно уточнить'}
          rows={3}
          disabled={disabled}
          maxLength={2000}
        />
        <div className="chat-form-footer">
          <span>Команды в тексте не создают и не отправляют заявку.</span>
          <button className="button button-secondary" type="submit" disabled={disabled || busy || !value.trim()}>
            {busy ? 'Получаю ответ…' : 'Спросить'}
          </button>
        </div>
      </form>
    </section>
  );
}
