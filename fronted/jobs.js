// Карточка сложной задачи в чате. Всё берётся из /api/state (поле tasks, тот же опрос раз в 4 секунды): статус, шаги,
// причина остановки, вопрос, доступные действия. Решает сервер: клиент шлёт только «пауза», «продолжить», «отменить»
// и ответ на вопрос. Кнопки подтверждения действий — в самом чате, как и для обычных просьб.
// app: api, button, explain, err, sync, research (ход исследования — studio.js)
const TaskCard = (app) => {
  const MARKS = { done: '✓', failed: '✗', skipped: '–', pending: '·' };
  const LABELS = { pause: 'Пауза', resume: 'Продолжить', cancel: 'Отменить' };
  const el = (tag, className, text) => Object.assign(document.createElement(tag), { className, textContent: text ?? '' });
  const why = (e) => (e.status === 409 && e.detail ? String(e.detail) : app.explain(e.status ? e : { network: true }));

  async function act(task, action, box) {
    box.querySelectorAll('button,input').forEach((b) => { b.disabled = true; });
    if (action === 'cancel' && !window.confirm(`Отменить задачу «${task.title}»?\nУже сделанное не откатывается.`)) {
      box.querySelectorAll('button,input').forEach((b) => { b.disabled = false; });
      return;
    }
    try { await app.api(`/api/tasks/${task.id}/${action}`, { method: 'POST' }); } catch (e) { app.err(why(e)); }
    await app.sync(true);
  }

  async function answer(task, input, box) {
    const text = input.value.trim();
    if (!text) return;
    box.querySelectorAll('button,input').forEach((b) => { b.disabled = true; });
    try {
      await app.api(`/api/tasks/${task.id}/input`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        // номер вопроса: ответ на прежний вопрос сервер к новому не применит
        body: JSON.stringify(task.question_id ? { text, question: task.question_id } : { text }),
      });
    } catch (e) { app.err(why(e)); }
    await app.sync(true);
  }

  function card(task, older) {
    const box = el('div', 'card taskcard');
    box.dataset.status = task.status;
    const head = el('div', 'taskcard-head');
    head.append(el('b', '', task.title), el('span', 'taskcard-status', task.stopping ? 'останавливается…' : task.status_title));
    box.append(head);
    if (task.steps.length) {
      const list = el('ol', 'taskcard-steps');
      task.steps.forEach((step, i) => {
        const item = el('li', step.status + (i === task.current ? ' current' : ''));
        item.append(el('span', 'taskcard-mark', i === task.current ? '▸' : MARKS[step.status] || '·'), el('span', '', step.title));
        if (step.status === 'done' && step.basis === 'model') item.append(el('span', 'muted', ' (оценка модели)'));
        if (step.result && step.status !== 'pending') item.title = step.result;
        list.append(item);
      });
      box.append(list);
      // Только то, что известно точно: сколько шагов отмечено, без выдуманных процентов.
      box.append(el('p', 'muted taskcard-note', `Шагов выполнено: ${task.done} из ${task.steps.length}` +
        (task.plan_version > 1 ? ` · план менялся (версия ${task.plan_version})` : '')));
    } else if (!['completed', 'partial', 'failed', 'cancelled'].includes(task.status)) {
      box.append(el('p', 'muted taskcard-note', 'План ещё составляется.'));
    }
    if (task.research && app.research) box.append(app.research(task.research)); // JARVIS Research
    if (task.stopping) box.append(el('p', 'muted taskcard-note', 'Начатое действие закончится, новых не будет.'));
    if (task.reason) box.append(el('p', 'taskcard-reason', task.reason));
    if (task.status === 'waiting_confirmation' && task.confirm.length) {
      box.append(el('p', 'taskcard-note', 'Нужно подтверждение — кнопки в сообщении выше.'));
    }
    if (task.question) {
      box.append(el('p', 'taskcard-question', task.question));
      const row = el('div', 'row');
      const input = Object.assign(el('input', 'taskcard-input'), { placeholder: 'Ваш ответ', maxLength: 1000 });
      input.onkeydown = (e) => { if (e.key === 'Enter') answer(task, input, box); };
      row.append(input, app.button('Ответить', () => answer(task, input, box)));
      box.append(row);
    }
    const actions = task.actions.filter((a) => LABELS[a]);
    if (actions.length) {
      const row = el('div', 'row');
      actions.forEach((a) => {
        const b = app.button(LABELS[a], () => act(task, a, box));
        if (a === 'cancel') b.classList.add('danger');
        if (a === 'resume') b.classList.add('primary');
        row.append(b);
      });
      box.append(row);
    }
    const b = task.budget;
    box.append(el('p', 'muted taskcard-note', `Обращений к модели ${b.model} из ${b.model_max} · действий ${b.tools} из ` +
      `${b.tools_max} · ${b.seconds} из ${b.seconds_max} с`));
    if (older.length) {
      const more = el('details', 'taskcard-older');
      more.append(el('summary', '', `Прежние задачи этого чата: ${older.length}`));
      older.forEach((t) => more.append(el('p', 'muted', `${t.title} — ${t.status_title}`)));
      box.append(more);
    }
    return box;
  }

  // Показывается последняя задача чата, пока она не завершена, и завершённая — пока её итог последний в чате.
  function render(tasks, messages) {
    const [task, ...older] = tasks || []; // у прежнего сервера поля нет
    if (!task) return null;
    const finished = ['completed', 'partial', 'failed', 'cancelled'].includes(task.status);
    if (finished && messages.at(-1)?.task !== task.id) return null;
    return card(task, older);
  }

  return { render };
};
