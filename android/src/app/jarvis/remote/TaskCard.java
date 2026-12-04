package app.jarvis.remote;

import android.content.Context;
import android.text.InputType;
import android.view.View;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.TextView;

import org.json.JSONArray;
import org.json.JSONObject;

/**
 * Карточка сложной задачи в чате: статус, шаги, причина, вопрос и действия. Всё — из поля tasks в /api/state (тот же
 * опрос, что и для чата; прежний сервер поля не присылает — карточки нет). Решает сервер: отсюда уходят только
 * «пауза», «продолжить», «отменить» и ответ на вопрос. Кнопки подтверждения — в самом чате, как для обычных просьб.
 */
final class TaskCard {
    interface Actions {
        void act(String id, String action);

        void answer(String id, int question, String text);
    }

    private TaskCard() {
    }

    static boolean finished(String status) {
        return status.equals("completed") || status.equals("partial") || status.equals("failed")
                || status.equals("cancelled");
    }

    /** Последняя задача чата — пока не завершена, а завершённая — пока её итог последний в чате. */
    static JSONObject shown(JSONArray tasks, JSONArray messages) {
        JSONObject task = tasks == null ? null : tasks.optJSONObject(0);
        if (task == null) {
            return null;
        }
        if (finished(task.optString("status"))) {
            JSONObject last = messages == null || messages.length() == 0 ? null
                    : messages.optJSONObject(messages.length() - 1);
            if (last == null || !task.optString("id").equals(last.optString("task"))) {
                return null;
            }
        }
        return task;
    }

    static String mark(String status, boolean current) {
        if (current) {
            return "▸";
        }
        switch (status) {
            case "done":
                return "✓";
            case "failed":
                return "✗";
            case "skipped":
                return "–";
            default:
                return "·";
        }
    }

    static View build(Context c, JSONArray tasks, JSONArray messages, final Actions actions) {
        final JSONObject task = shown(tasks, messages);
        if (task == null) {
            return null;
        }
        final String id = task.optString("id");
        LinearLayout card = Ui.card(c);
        LinearLayout head = Ui.row(c);
        TextView title = Ui.heading(c, task.optString("title"), 16, 600);
        head.addView(title, new LinearLayout.LayoutParams(0, -2, 1));
        String status = task.optString("stopping").isEmpty() ? task.optString("status_title") : "останавливается…";
        head.addView(Ui.text(c, status, 13, colorOf(task.optString("status")), true));
        card.addView(head);

        JSONArray steps = task.optJSONArray("steps");
        int current = task.isNull("current") ? -1 : task.optInt("current", -1);
        for (int i = 0; steps != null && i < steps.length(); i++) {
            JSONObject step = steps.optJSONObject(i);
            String state = step.optString("status");
            String basis = state.equals("done") && step.optString("basis").equals("model") ? " (оценка модели)" : "";
            TextView line = Ui.text(c, mark(state, i == current) + "  " + step.optString("title") + basis, 15,
                    state.equals("failed") ? Palette.DANGER_TEXT : state.equals("skipped") ? Palette.MUTED : Palette.TEXT,
                    i == current);
            card.addView(line, Ui.spaced(c, -1, 6));
        }
        if (steps != null && steps.length() > 0) {
            // Только то, что известно точно: без процентов.
            note(c, card, "Шагов выполнено: " + task.optInt("done") + " из " + steps.length()
                    + (task.optInt("plan_version") > 1 ? " · план менялся" : ""));
        } else if (!finished(task.optString("status"))) {
            note(c, card, "План ещё составляется.");
        }
        JSONObject research = task.optJSONObject("research");
        if (research != null) { // JARVIS Research: этап и настоящие счётчики источников, без процентов
            note(c, card, research.optString("depth_title") + " · " + research.optString("stage_title"));
            note(c, card, "Источников найдено " + research.optInt("found") + ", изучено " + research.optInt("read")
                    + ", с заметками " + research.optInt("noted") + " · поисков " + research.optInt("searches")
                    + " из " + research.optInt("searches_max"));
            JSONArray findings = research.optJSONArray("findings");
            for (int i = 0; findings != null && i < findings.length(); i++) {
                card.addView(Ui.text(c, "• " + findings.optString(i), 14, Palette.TEXT, false), Ui.spaced(c, -1, 4));
            }
        }
        if (!task.optString("stopping").isEmpty()) {
            note(c, card, "Начатое действие закончится, новых не будет.");
        }
        if (!task.optString("reason").isEmpty()) {
            boxed(c, card, task.optString("reason"));
        }
        JSONArray confirm = task.optJSONArray("confirm");
        if (confirm != null && confirm.length() > 0) {
            note(c, card, "Нужно подтверждение — кнопки в сообщении выше.");
        }
        JSONArray allowed = task.optJSONArray("actions");
        if (!task.optString("question").isEmpty()) {
            boxed(c, card, task.optString("question"));
            final EditText input = new EditText(c);
            Ui.field(input);
            input.setHint("Ваш ответ");
            input.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_CAP_SENTENCES);
            card.addView(input, Ui.spaced(c, -1, 8));
            card.addView(Ui.pill(c, "Ответить", true, new View.OnClickListener() {
                public void onClick(View v) {
                    String text = input.getText().toString().trim();
                    if (!text.isEmpty()) {
                        actions.answer(id, task.optInt("question_id"), text);
                    }
                }
            }), Ui.spaced(c, -2, 8));
        }
        LinearLayout row = Ui.row(c);
        for (int i = 0; allowed != null && i < allowed.length(); i++) {
            final String action = allowed.optString(i);
            String label = action.equals("pause") ? "Пауза" : action.equals("resume") ? "Продолжить"
                    : action.equals("cancel") ? "Отменить" : null;
            if (label == null) {
                continue;
            }
            TextView pill = Ui.pill(c, label, action.equals("resume"), new View.OnClickListener() {
                public void onClick(View v) {
                    actions.act(id, action);
                }
            });
            if (action.equals("cancel")) {
                pill.setTextColor(Palette.DANGER_TEXT);
            }
            if (row.getChildCount() > 0) {
                row.addView(new View(c), new LinearLayout.LayoutParams(Ui.dp(c, 8), 1));
            }
            row.addView(pill);
        }
        if (row.getChildCount() > 0) {
            card.addView(row, Ui.spaced(c, -2, 10));
        }
        JSONObject budget = task.optJSONObject("budget");
        if (budget != null) {
            note(c, card, "Обращений к модели " + budget.optInt("model") + " из " + budget.optInt("model_max")
                    + " · действий " + budget.optInt("tools") + " из " + budget.optInt("tools_max"));
        }
        return card;
    }

    private static int colorOf(String status) {
        if (status.equals("completed")) {
            return Palette.ONLINE_TEXT;
        }
        if (status.equals("failed") || status.equals("interrupted")) {
            return Palette.DANGER_TEXT;
        }
        return Palette.MUTED;
    }

    private static void note(Context c, LinearLayout card, String text) {
        card.addView(Ui.text(c, text, 13, Palette.MUTED, false), Ui.spaced(c, -1, 8));
    }

    private static void boxed(Context c, LinearLayout card, String text) {
        TextView view = Ui.text(c, text, 15, Palette.TEXT, false);
        view.setPadding(Ui.dp(c, 12), Ui.dp(c, 10), Ui.dp(c, 12), Ui.dp(c, 10));
        view.setBackground(Ui.rounded(c, Palette.CONFIRM_BUBBLE, Ui.RADIUS));
        card.addView(view, Ui.spaced(c, -1, 8));
    }
}
