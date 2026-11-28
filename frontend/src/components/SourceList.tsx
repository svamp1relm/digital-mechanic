import type { SourceRef } from '../api/types';

interface SourceListProps {
  sources: SourceRef[];
  title: string;
  emptyText?: string;
}

export function SourceList({ sources, title, emptyText }: SourceListProps) {
  return (
    <section className="sources" aria-label={title}>
      <h4>{title}</h4>
      {sources.length === 0 ? (
        emptyText ? <p className="muted">{emptyText}</p> : null
      ) : (
        <ol className="source-list">
          {sources.map((source, index) => (
            <li key={`${source.document}-${source.page}-${source.chunk_id ?? 'source'}-${source.quote ?? ''}-${index}`}>
              <details>
                <summary>
                  <span className="source-index">{String(index + 1).padStart(2, '0')}</span>
                  <span>
                    <strong>{source.document}</strong>
                    <span className="source-page">Страница {source.page} PDF</span>
                  </span>
                </summary>
                {source.quote ? (
                  <blockquote>«{source.quote}»</blockquote>
                ) : (
                  <p className="muted source-no-quote">Точная цитата для этой ссылки не передана.</p>
                )}
              </details>
            </li>
          ))}
        </ol>
      )}
    </section>
  );
}
