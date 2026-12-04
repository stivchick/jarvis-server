// JARVIS Control (server/COMPUTER.md): карточка «Управление ПК» на главной — что Джарвис делает в окнах, ход задачи,
// пауза, продолжение, остановка и возврат управления после перехвата. Видна, только пока есть что показать.
// Кадров экрана здесь нет (окно и так на этом ПК); смотреть экран и управлять вручную — с телефона.
// app: api, explain, button, toast, sync
const ControlCenter = (app) => {
  const $ = (id) => document.getElementById(id);
  const el = (tag, className, text) => Object.assign(document.createElement(tag), { className, textContent: text ?? '' });
  let shown = '';

  async function act(action, b) {
    if (b) b.disabled = true;
    try {
      await app.api('/api/control/' + action, { method: 'POST' });
      await app.sync(true);
    } catch (e) { app.toast(e?.detail ? String(e.detail) : app.explain(e?.status ? e : { network: true })); }
    if (b) b.disabled = false;
  }

  function render(state) {
    const box = $('control');
    if (!box) return;
    const c = state?.computer;
    const visible = !!c && (c.active || c.halted || c.manual || c.recording || (c.task && !['completed', 'partial', 'failed', 'cancelled'].includes(c.task.status)));
    const signature = JSON.stringify(visible ? c : null);
    if (signature === shown) return;
    shown = signature;
    box.hidden = !visible;
    box.replaceChildren();
    if (!visible) return;
    const head = el('div', 'metrics-head');
    const status = c.manual ? 'вы управляете' : c.halted ? 'остановлено' : c.task ? c.task.status_title : 'действует';
    head.append(el('h2', '', 'Управление ПК'), el('span', 'control-state' + (c.halted || c.manual ? ' stopped' : ''), status));
    box.append(head);
    const rows = [
      ['Задача', c.task?.title || c.goal],
      ['Программа', c.app],
      ['Последнее', c.last],
      ['Видно', c.observed],
    ];
    if (c.task?.steps?.length) rows.splice(1, 0, ['Ход', `шаг ${Math.min((c.task.done || 0) + 1, c.task.steps.length)} из ${c.task.steps.length}`]);
    for (const [name, value] of rows) {
      if (!value) continue;
      const row = el('div', 'control-row');
      row.append(el('span', 'muted', name), el('b', '', value));
      box.append(row);
    }
    if (c.recording) box.append(el('p', 'control-rec', `● Запись сценария «${c.recording.name}»: шагов ${c.recording.steps}`));
    const buttons = el('div', 'control-actions');
    const add = (label, action, kind) => {
      const b = app.button(label, () => act(action, b));
      if (kind) b.classList.add(kind);
      buttons.append(b);
    };
    if (c.manual) add('Вернуть управление Джарвису', 'release', 'primary');
    else if (c.halted || c.task?.status === 'paused') add('Продолжить', 'resume', 'primary');
    else add('Пауза', 'pause');
    if (!c.halted || c.task) add('Остановить', 'stop', 'danger');
    box.append(buttons);
  }

  return { render };
};
