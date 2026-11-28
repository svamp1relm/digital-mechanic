import { useEffect, useRef, useState } from 'react';
import type { KeyboardEvent } from 'react';

type HelpTab = 'workflow' | 'terms';

const tabs: { id: HelpTab; label: string }[] = [
  { id: 'workflow', label: 'Как пользоваться' },
  { id: 'terms', label: 'Термины' },
];

const steps = [
  {
    title: 'Выберите машину и запись',
    text: 'В блоке «Новая диагностика» выберите машину, затем акустическую проверку — запись звука двигателя.',
  },
  {
    title: 'Получите диагностику',
    text: 'Нажмите «Получить диагностику». Посмотрите результат, рекомендации и источники.',
  },
  {
    title: 'Задайте вопрос, если нужно',
    text: 'Напишите вопрос внизу страницы. Система ответит по руководству выбранного двигателя.',
  },
  {
    title: 'Проверьте и отправьте заявку',
    text: 'Создайте проект, проверьте работы и запчасти, выберите приоритет. Заявка уйдёт только после вашего подтверждения.',
  },
];

const terms = [
  {
    term: 'Акустическая проверка',
    definition: 'Запись звука работающего двигателя. По ней система ищет необычные шумы.',
  },
  {
    term: 'Отклонение (аномалия)',
    definition: 'Шум, который отличается от нормы. Это повод проверить машину, а не окончательный диагноз.',
  },
  {
    term: 'Уверенность',
    definition: 'Насколько система уверена в найденном отклонении. Ниже 50% заявка не создаётся, нужна новая проверка.',
  },
  {
    term: 'Оценка отклонения',
    definition: 'Степень отличия записи от нормы. Этот показатель влияет на предложение приоритета, но сам по себе не разрешает заявку.',
  },
  {
    term: 'ГРМ',
    definition: 'Газораспределительный механизм — узел, который управляет открытием и закрытием клапанов двигателя.',
  },
  {
    term: 'Дефектовка',
    definition: 'Проверка состояния узлов и деталей для определения неисправности и необходимых работ.',
  },
  {
    term: 'Установочные метки',
    definition: 'Метки для проверки взаимного положения деталей газораспределительного механизма. Совпадение меток опровергает только гипотезу раннего впрыска, но не объявляет двигатель исправным. Угол измерять не требуется. Сохранить результат осмотра можно после подтверждения отклонения и завершения поиска инструкции, но до создания проекта.',
  },
  {
    term: 'Источники',
    definition: 'Выдержки из руководства, на которых основан ответ. Нажмите на источник, чтобы прочитать текст и увидеть страницу.',
  },
  {
    term: 'Проект заявки',
    definition: 'Черновик с заключением, работами и запчастями. Он ещё не отправлен и требует вашей проверки.',
  },
  {
    term: 'Приоритет',
    definition: 'Высокий — дефектовка рекомендуется до выпуска в рейс. Средний — дефектовка на ближайшем ТО, машина под наблюдением. Низкий — узел проверяется на следующей проверке. Итог выбирает механик.',
  },
  {
    term: 'ТОиР',
    definition: 'Служба технического обслуживания и ремонта. Она получает готовую заявку.',
  },
  {
    term: 'Версия проекта',
    definition: 'Служебный номер версии данных. Он помогает не отправить старый проект после изменений.',
  },
  {
    term: 'Загрузка сохранённого результата',
    definition: 'Кнопка «Загрузить результат и заявку» загружает текущие результат проверки и заявку с сервера. Новый анализ и отправка не запускаются. История чата при этом очищается.',
  },
];

export function Help() {
  const dialogRef = useRef<HTMLDialogElement>(null);
  const tabRefs = useRef<Record<HelpTab, HTMLButtonElement | null>>({ workflow: null, terms: null });
  const [open, setOpen] = useState(false);
  const [activeTab, setActiveTab] = useState<HelpTab>('workflow');

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;
    if (open && !dialog.open) dialog.showModal();
    if (!open && dialog.open) dialog.close();
  }, [open]);

  function selectTab(tab: HelpTab) {
    setActiveTab(tab);
    tabRefs.current[tab]?.focus();
  }

  function handleTabKeyDown(event: KeyboardEvent<HTMLButtonElement>, currentTab: HelpTab) {
    const currentIndex = tabs.findIndex((tab) => tab.id === currentTab);
    let nextIndex: number | null = null;
    if (event.key === 'ArrowRight') nextIndex = (currentIndex + 1) % tabs.length;
    if (event.key === 'ArrowLeft') nextIndex = (currentIndex - 1 + tabs.length) % tabs.length;
    if (event.key === 'Home') nextIndex = 0;
    if (event.key === 'End') nextIndex = tabs.length - 1;
    if (nextIndex === null) return;
    event.preventDefault();
    selectTab(tabs[nextIndex].id);
  }

  return (
    <>
      <button className="help-trigger" type="button" aria-label="Справка" title="Справка" onClick={() => setOpen(true)}>
        <span className="help-trigger-mark" aria-hidden="true">?</span>
        <span className="help-trigger-label">Справка</span>
      </button>
      <dialog
        ref={dialogRef}
        className="help-dialog"
        aria-labelledby="help-title"
        onCancel={(event) => {
          event.preventDefault();
          setOpen(false);
        }}
        onClose={() => setOpen(false)}
      >
        <div className="help-header">
          <h2 id="help-title">Справка</h2>
          <button className="help-close" type="button" aria-label="Закрыть справку" onClick={() => setOpen(false)}>×</button>
        </div>
        <div className="help-tabs" role="tablist" aria-label="Разделы справки">
          {tabs.map((tab) => (
            <button
              key={tab.id}
              ref={(element) => { tabRefs.current[tab.id] = element; }}
              id={`help-tab-${tab.id}`}
              className="help-tab"
              type="button"
              role="tab"
              aria-selected={activeTab === tab.id}
              aria-controls={`help-panel-${tab.id}`}
              tabIndex={activeTab === tab.id ? 0 : -1}
              onClick={() => setActiveTab(tab.id)}
              onKeyDown={(event) => handleTabKeyDown(event, tab.id)}
            >
              {tab.label}
            </button>
          ))}
        </div>
        {activeTab === 'workflow' ? (
          <div className="help-content" id="help-panel-workflow" role="tabpanel" aria-labelledby="help-tab-workflow">
            <p className="help-intro">От выбора машины до заявки — четыре шага.</p>
            <ol className="help-steps">
              {steps.map((step, index) => (
                <li key={step.title}>
                  <span className="help-step-number" aria-hidden="true">{index + 1}</span>
                  <div><h3>{step.title}</h3><p>{step.text}</p></div>
                </li>
              ))}
            </ol>
            <p className="help-note"><strong>Важно:</strong> система помогает механику, но не заменяет осмотр машины.</p>
          </div>
        ) : (
          <div className="help-content" id="help-panel-terms" role="tabpanel" aria-labelledby="help-tab-terms">
            <dl className="help-terms">
              {terms.map((item) => (
                <div key={item.term}><dt>{item.term}</dt><dd>{item.definition}</dd></div>
              ))}
            </dl>
          </div>
        )}
      </dialog>
    </>
  );
}
