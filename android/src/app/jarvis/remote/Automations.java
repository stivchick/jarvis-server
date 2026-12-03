package app.jarvis.remote;

import android.app.AlertDialog;
import android.content.DialogInterface;
import android.content.SharedPreferences;
import android.net.Uri;
import android.os.Handler;
import android.text.InputType;
import android.view.View;
import android.widget.CheckBox;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;

import org.json.JSONArray;
import org.json.JSONObject;

import java.text.SimpleDateFormat;
import java.util.Date;
import java.util.LinkedHashMap;
import java.util.Locale;
import java.util.Map;
import java.util.UUID;

/**
 * Раздел «Задачи → Автоматизации и Уведомления» (/api/automations, /api/notifications, /api/proactive) — тот же API,
 * что у окна на ПК. Решает сервер: отсюда уходят только поля конфигурации и выбор действия. Создание и изменение —
 * в два шага: предпросмотр сервера (что, когда, расход, права) и «Включить». Изменение показывается только после
 * ответа сервера. Ход сложной задачи запуска — в её служебном чате (кнопки подтверждения там же, как в обычном чате).
 * Без связи список показывается из последнего известного состояния с пометкой «устарело».
 */
final class Automations {
    static final int LIST = 0;
    static final int INBOX = 1;
    private static final String[] DAY_KEYS = {"mon", "tue", "wed", "thu", "fri", "sat", "sun"};
    private static final String[] DAY_NAMES = {"пн", "вт", "ср", "чт", "пт", "сб", "вс"};

    interface Done {
        void done(int status, JSONObject body);
    }

    private final MainActivity owner;
    private final SharedPreferences prefs;
    private final Handler handler = new Handler();
    private LinearLayout list;
    private int section = LIST;
    private int request;
    private JSONObject draft = new JSONObject();
    private String draftId = "";

    Automations(MainActivity owner, SharedPreferences prefs) {
        this.owner = owner;
        this.prefs = prefs;
    }

    View view() {
        list = Ui.column(owner);
        return list;
    }

    void show(int which) {
        section = which;
        open();
    }

    void open() {
        if (prefs.getString("key", "").isEmpty()) {
            return;
        }
        if (section == LIST) {
            loadList();
        } else {
            loadInbox();
        }
    }

    /** Из общего опроса /api/state: новое на сервере — показать системным уведомлением (один раз). */
    void summary(final JSONObject proactive) {
        if (proactive == null) {
            return; // прежний сервер
        }
        if (proactive.optLong("latest") > prefs.getLong("notifSeen", -1)) {
            new Thread() {
                public void run() {
                    Inbox.fetch(owner.getApplicationContext(), prefs);
                }
            }.start();
        }
    }

    // ---------- сеть ----------

    private void call(final String method, final String path, final JSONObject body, final Done done) {
        final Api api = owner.api();
        new Thread() {
            public void run() {
                int status = 0;
                JSONObject data = new JSONObject();
                try {
                    Api.Reply reply = api.send(method, path, body == null ? null : body.toString());
                    status = reply.status;
                    data = reply.body.startsWith("{") ? new JSONObject(reply.body) : new JSONObject();
                } catch (Exception e) {
                    status = 0;
                }
                final int code = status;
                final JSONObject result = data;
                handler.post(new Runnable() {
                    public void run() {
                        if (!owner.isDestroyed()) {
                            done.done(code, result);
                        }
                    }
                });
            }
        }.start();
    }

    private static String failure(int status, JSONObject body) {
        if (status == 0) {
            return "Нет связи с компьютером.";
        }
        if (status == 404 && body.optString("detail").isEmpty() || status == 405) {
            return "Ассистент на компьютере старой версии: автоматизаций в нём нет. Обновите его.";
        }
        if (status == 401) {
            return "Неверный API Key. Проверьте настройки.";
        }
        return body.optString("detail", "Ошибка сервера " + status + ".");
    }

    private void toast(String text) {
        Toast.makeText(owner, text, Toast.LENGTH_LONG).show();
    }

    // ---------- список ----------

    private void loadList() {
        final int mine = ++request;
        call("GET", "/api/automations", null, new Done() {
            public void done(int status, JSONObject body) {
                if (mine != request || section != LIST) {
                    return;
                }
                if (status == 200) {
                    prefs.edit().putString("autoCache", body.toString()).apply();
                    drawList(body, "");
                    return;
                }
                JSONObject cached = null;
                try {
                    cached = new JSONObject(prefs.getString("autoCache", "{}"));
                } catch (Exception ignored) {
                    // повреждённый кэш не показываем
                }
                drawList(cached, failure(status, body));
            }
        });
    }

    private void drawList(JSONObject data, String problem) {
        list.removeAllViews();
        LinearLayout buttons = Ui.row(owner);
        buttons.addView(Ui.pill(owner, "Новая автоматизация", true, new View.OnClickListener() {
            public void onClick(View v) {
                draft = new JSONObject();
                draftId = UUID.randomUUID().toString();
                form(null);
            }
        }), new LinearLayout.LayoutParams(0, -2, 1));
        LinearLayout.LayoutParams gap = new LinearLayout.LayoutParams(0, -2, 1);
        gap.leftMargin = dp(8);
        buttons.addView(Ui.pill(owner, "Общие настройки", false, new View.OnClickListener() {
            public void onClick(View v) {
                settings();
            }
        }), gap);
        list.addView(buttons, Ui.spaced(owner, -1, 16));
        if (!problem.isEmpty()) {
            boolean stale = data != null && data.has("automations");
            note(problem + (stale ? " Показано последнее известное состояние — оно могло устареть." : ""), true);
            if (!stale) {
                list.addView(Ui.pill(owner, "Повторить", true, new View.OnClickListener() {
                    public void onClick(View v) {
                        loadList();
                    }
                }), Ui.spaced(owner, -2, 10));
                return;
            }
        }
        if (data == null) {
            return;
        }
        if (!data.optBoolean("enabled", true)) {
            note("Автоматические запуски выключены. Ручной запуск работает; включить — в общих настройках.", true);
        }
        JSONObject usage = data.optJSONObject("usage");
        if (usage != null) {
            note("Сегодня: Gemini " + usage.optInt("model") + " из " + usage.optInt("model_max") + ", задач "
                    + usage.optInt("tasks") + " из " + usage.optInt("tasks_max") + ", проверок сайтов "
                    + usage.optInt("web") + " из " + usage.optInt("web_max") + ".", false);
        }
        JSONArray items = data.optJSONArray("automations");
        if (items == null || items.length() == 0) {
            note("Автоматизаций нет. Скажите, например: «Каждый понедельник в 9 утра собирай новости по ИИ» или "
                    + "нажмите «Новая автоматизация».", false);
            return;
        }
        for (int i = 0; i < items.length(); i++) {
            list.addView(card(items.optJSONObject(i), problem.isEmpty()), Ui.spaced(owner, -1, Ui.GAP));
        }
    }

    private View card(final JSONObject a, final boolean live) {
        LinearLayout card = Ui.card(owner);
        LinearLayout head = Ui.row(owner);
        head.addView(Ui.heading(owner, a.optString("title"), 16, 600), new LinearLayout.LayoutParams(0, -2, 1));
        head.addView(Ui.text(owner, a.optString("status_title"), 13,
                a.optString("status").equals("attention") ? Palette.DANGER_TEXT : Palette.MUTED, true));
        card.addView(head);
        line(card, a.optString("kind_title") + " · " + a.optString("when"), true);
        if (!a.isNull("next_at") && a.optLong("next_at") > 0) {
            line(card, "Следующий запуск: " + date(a.optLong("next_at")), false);
        }
        JSONObject running = a.optJSONObject("running");
        if (running != null) {
            String status = running.optString("task_status_title");
            line(card, "Идёт запуск: " + (status.isEmpty() ? running.optString("status_title") : status), false);
        }
        JSONObject last = a.optJSONObject("last");
        if (last != null) {
            line(card, "Последний итог: " + first(last.optString("result")), true);
        }
        if (!a.optString("reason").isEmpty()) {
            line(card, a.optString("reason"), true);
        }
        if (live) {
            card.setOnClickListener(new View.OnClickListener() {
                public void onClick(View v) {
                    details(a);
                }
            });
            Ui.pressable(card, Ui.outlined(owner, Palette.GLASS, Palette.LINE, 1));
        }
        card.setContentDescription(a.optString("title") + ", " + a.optString("status_title"));
        return card;
    }

    private void details(final JSONObject a) {
        call("GET", "/api/automations/" + Uri.encode(a.optString("id")), null, new Done() {
            public void done(int status, JSONObject full) {
                if (status != 200) {
                    toast(failure(status, full));
                    return;
                }
                showDetails(full);
            }
        });
    }

    private void showDetails(final JSONObject a) {
        LinearLayout box = Ui.column(owner);
        int pad = dp(20);
        box.setPadding(pad, dp(8), pad, 0);
        pair(box, "Что", a.optString("what"));
        if (!a.optString("request").equals(a.optString("what"))) {
            pair(box, "Слова пользователя", a.optString("request"));
        }
        pair(box, "Когда", a.optString("when") + ("local".equals(a.optString("tz")) ? "" : " (" + a.optString("tz") + ")"));
        pair(box, "Статус", a.optString("status_title"));
        JSONObject consent = a.optJSONObject("consent");
        if (consent != null) {
            pair(box, "Согласие", ("button".equals(consent.optString("by")) ? "кнопкой в чате" : "в форме") + ", "
                    + date(consent.optLong("at")) + ", версия " + a.optInt("version"));
        }
        JSONObject monitor = a.optJSONObject("monitor");
        if (monitor != null && monitor.optInt("errors") > 0) {
            pair(box, "Источник", "недоступен " + monitor.optInt("errors") + " раз подряд: " + monitor.optString("error"));
        }
        box.addView(Ui.heading(owner, "История запусков", 15, 600), Ui.spaced(owner, -1, 14));
        JSONArray runs = a.optJSONArray("runs");
        String runningId = "";
        for (int i = 0; runs != null && i < runs.length(); i++) {
            JSONObject run = runs.optJSONObject(i);
            String text = date(run.optLong("created")) + " — " + run.optString("status_title");
            String more = run.optString("reason").isEmpty() ? first(run.optString("result")) : run.optString("reason");
            box.addView(Ui.text(owner, text + (more.isEmpty() ? "" : "\n" + more), 13, Palette.TEXT, false),
                    Ui.spaced(owner, -1, 6));
            if (runningId.isEmpty() && ("running".equals(run.optString("status"))
                    || "reserved".equals(run.optString("status")))) {
                runningId = run.optString("id");
            }
        }
        if (runs == null || runs.length() == 0) {
            box.addView(Ui.text(owner, "Запусков ещё не было.", 13, Palette.MUTED, false), Ui.spaced(owner, -1, 6));
        }
        ScrollView scroll = new ScrollView(owner);
        scroll.addView(box);
        final AlertDialog dialog = new AlertDialog.Builder(owner).setTitle(a.optString("title")).setView(scroll)
                .setNegativeButton("Закрыть", null).create();
        LinearLayout actions = Ui.column(owner);
        final String id = a.optString("id");
        boolean active = "active".equals(a.optString("status")) || "attention".equals(a.optString("status"));
        action(actions, dialog, active ? "Пауза" : "Включить", new Runnable() {
            public void run() {
                post(id, a.optString("status").equals("active") || a.optString("status").equals("attention")
                        ? "pause" : "resume");
            }
        });
        action(actions, dialog, "Запустить сейчас", new Runnable() {
            public void run() {
                post(id, "run");
            }
        });
        if (!a.optString("chat_id").isEmpty()) {
            final String chat = a.optString("chat_id");
            action(actions, dialog, "Открыть ход в чате", new Runnable() {
                public void run() {
                    owner.openChat(chat);
                }
            });
        }
        if (!runningId.isEmpty()) {
            final String run = runningId;
            action(actions, dialog, "Отменить идущий запуск", new Runnable() {
                public void run() {
                    confirm("Отменить запуск?", "Уже сделанное не откатывается, начатое действие закончится.",
                            "Отменить запуск", new Runnable() {
                                public void run() {
                                    call("POST", "/api/automation-runs/" + run + "/cancel", new JSONObject(), reload());
                                }
                            });
                }
            });
        }
        action(actions, dialog, "Изменить", new Runnable() {
            public void run() {
                draft = a.optJSONObject("form") == null ? new JSONObject() : a.optJSONObject("form");
                draftId = "";
                form(a);
            }
        });
        action(actions, dialog, "Удалить", new Runnable() {
            public void run() {
                confirm("Удалить «" + a.optString("title") + "»?", "История запусков и служебный чат удалятся; "
                        + "уведомления останутся.", "Удалить", new Runnable() {
                            public void run() {
                                call("DELETE", "/api/automations/" + id + "?version=" + a.optInt("version"), null,
                                        reload());
                            }
                        });
            }
        });
        box.addView(actions, Ui.spaced(owner, -1, 16));
        dialog.show();
    }

    private void action(LinearLayout into, final AlertDialog dialog, String label, final Runnable run) {
        TextView pill = Ui.pill(owner, label, false, new View.OnClickListener() {
            public void onClick(View v) {
                dialog.dismiss();
                run.run();
            }
        });
        if (label.equals("Удалить")) {
            pill.setTextColor(Palette.DANGER_TEXT);
        }
        into.addView(pill, Ui.spaced(owner, -1, 8));
    }

    private void post(String id, final String action) {
        JSONObject body = new JSONObject();
        try {
            body.put("request_id", UUID.randomUUID().toString());
        } catch (Exception ignored) {
            // без ключа повтора тоже можно
        }
        call("POST", "/api/automations/" + id + "/" + action, body, new Done() {
            public void done(int status, JSONObject data) {
                if (status != 200) {
                    toast(failure(status, data));
                } else if (action.equals("run")) {
                    JSONObject run = data.optJSONObject("run");
                    String reason = run == null ? "" : run.optString("reason");
                    toast(reason.isEmpty() ? "Запуск начат. Итог придёт уведомлением." : reason);
                }
                loadList();
            }
        });
    }

    private Done reload() {
        return new Done() {
            public void done(int status, JSONObject data) {
                if (status != 200) {
                    toast(failure(status, data));
                }
                loadList();
            }
        };
    }

    private void confirm(String title, String message, String yes, final Runnable run) {
        new AlertDialog.Builder(owner).setTitle(title).setMessage(message)
                .setPositiveButton(yes, new DialogInterface.OnClickListener() {
                    public void onClick(DialogInterface dialog, int which) {
                        run.run();
                    }
                }).setNegativeButton("Нет", null).show();
    }

    // ---------- форма: сначала предпросмотр, потом «Включить» ----------

    private final Map<String, View> fields = new LinkedHashMap<String, View>();
    private final Map<String, View> groups = new LinkedHashMap<String, View>();

    private void form(final JSONObject editing) {
        fields.clear();
        groups.clear();
        LinearLayout box = Ui.column(owner);
        box.setPadding(dp(20), dp(8), dp(20), 0);
        input(box, "title", "Название", "Например: Новости ИИ", InputType.TYPE_CLASS_TEXT);
        choice(box, "kind", "Что делать", new String[] {"task", "monitor", "digest"},
                new String[] {"Сложная задача (Gemini)", "Мониторинг без модели", "Сводка без модели"});
        LinearLayout task = group(box, "kind:task");
        input(task, "goal", "Цель", "Собери главные новости об ИИ за неделю", InputType.TYPE_CLASS_TEXT
                | InputType.TYPE_TEXT_FLAG_MULTI_LINE);
        LinearLayout monitor = group(box, "kind:monitor");
        choice(monitor, "source", "Источник", new String[] {"page", "search"},
                new String[] {"Страница", "Новые публикации по запросу"});
        input(group(monitor, "source:page"), "url", "Адрес страницы", "https://…", InputType.TYPE_TEXT_VARIATION_URI
                | InputType.TYPE_CLASS_TEXT);
        input(group(monitor, "source:search"), "query", "Запрос", "искусственный интеллект", InputType.TYPE_CLASS_TEXT);
        LinearLayout page = group(monitor, "source:page");
        choice(page, "mode", "Условие", new String[] {"change", "below", "above"},
                new String[] {"Любое заметное изменение", "Число стало ниже", "Число стало выше"});
        LinearLayout number = group(page, "number");
        input(number, "anchor", "Слова рядом с числом", "Цена", InputType.TYPE_CLASS_TEXT);
        input(number, "value", "Порог", "20000", InputType.TYPE_CLASS_NUMBER | InputType.TYPE_NUMBER_FLAG_DECIMAL);
        LinearLayout digest = group(box, "kind:digest");
        checks(digest, "parts", new String[] {"reminders", "pc", "weather"},
                new String[] {"напоминания", "состояние ПК", "погода"});
        input(digest, "city", "Город", "Москва", InputType.TYPE_CLASS_TEXT);
        choice(box, "type", "Когда", new String[] {"schedule", "once", "event"},
                new String[] {"По расписанию", "Один раз", "По событию"});
        LinearLayout schedule = group(box, "type:schedule");
        choice(schedule, "every", "Повтор", new String[] {"daily", "weekdays", "weekends", "days", "monthly", "interval"},
                new String[] {"Каждый день", "По будням", "По выходным", "По дням недели", "Раз в месяц",
                        "Через интервал"});
        input(group(schedule, "clock"), "at", "Время, ЧЧ:ММ", "09:00", InputType.TYPE_CLASS_DATETIME
                | InputType.TYPE_DATETIME_VARIATION_TIME);
        checks(group(schedule, "every:days"), "days", DAY_KEYS, DAY_NAMES);
        input(group(schedule, "every:monthly"), "day", "Число месяца", "1", InputType.TYPE_CLASS_NUMBER);
        input(group(schedule, "every:interval"), "hours", "Каждые, часов", "6", InputType.TYPE_CLASS_NUMBER
                | InputType.TYPE_NUMBER_FLAG_DECIMAL);
        input(group(box, "type:once"), "when", "Дата и время, ГГГГ-ММ-ДД ЧЧ:ММ", "2026-12-31 18:00",
                InputType.TYPE_CLASS_DATETIME);
        LinearLayout event = group(box, "type:event");
        choice(event, "event", "Событие", new String[] {"download", "reminder", "task"},
                new String[] {"Закончилась загрузка", "Наступило напоминание №", "Завершилась задача №"});
        input(event, "target", "Номер напоминания или задачи", "", InputType.TYPE_CLASS_TEXT);
        input(box, "until", "Действует до, ГГГГ-ММ-ДД (необязательно)", "", InputType.TYPE_CLASS_DATETIME);
        choice(box, "misfire", "Если ПК был выключен", new String[] {"grace", "latest", "skip"},
                new String[] {"Выполнить, если опоздание небольшое", "Выполнить последний пропущенный", "Пропустить"});
        CheckBox changes = new CheckBox(owner);
        changes.setText("Уведомлять только об изменениях");
        changes.setChecked(draft.optBoolean("only_changes"));
        fields.put("only_changes", changes);
        box.addView(changes, Ui.spaced(owner, -1, 8));
        final TextView problem = Ui.text(owner, "", 14, Palette.DANGER_TEXT, false);
        box.addView(problem, Ui.spaced(owner, -1, 8));
        refresh();
        ScrollView scroll = new ScrollView(owner);
        scroll.addView(box);
        final AlertDialog dialog = new AlertDialog.Builder(owner)
                .setTitle(editing == null ? "Новая автоматизация" : "Изменить «" + editing.optString("title") + "»")
                .setView(scroll).setPositiveButton("Проверить", null).setNegativeButton("Отмена", null).create();
        dialog.show();
        dialog.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener(new View.OnClickListener() {
            public void onClick(View v) {
                final JSONObject body = collect(editing, false);
                problem.setText("");
                call(editing == null ? "POST" : "PATCH", path(editing), body, new Done() {
                    public void done(int status, JSONObject data) {
                        if (status != 200 || data.optJSONObject("preview") == null) {
                            problem.setText(failure(status, data));
                            return;
                        }
                        preview(dialog, editing, data.optJSONObject("preview"));
                    }
                });
            }
        });
    }

    private static String path(JSONObject editing) {
        return editing == null ? "/api/automations" : "/api/automations/" + editing.optString("id");
    }

    private void preview(final AlertDialog form, final JSONObject editing, JSONObject preview) {
        LinearLayout box = Ui.column(owner);
        box.setPadding(dp(20), dp(8), dp(20), 0);
        JSONArray items = preview.optJSONArray("items");
        for (int i = 0; items != null && i < items.length(); i++) {
            pair(box, items.optJSONObject(i).optString("name"), items.optJSONObject(i).optString("value"));
        }
        ScrollView scroll = new ScrollView(owner);
        scroll.addView(box);
        new AlertDialog.Builder(owner).setTitle("Проверьте: «" + preview.optString("title") + "»").setView(scroll)
                .setPositiveButton(editing == null ? "Включить" : "Сохранить", new DialogInterface.OnClickListener() {
                    public void onClick(DialogInterface d, int which) {
                        call(editing == null ? "POST" : "PATCH", path(editing), collect(editing, true), new Done() {
                            public void done(int status, JSONObject data) {
                                if (status != 200) {
                                    toast(failure(status, data)); // форма остаётся открытой: можно исправить
                                    return;
                                }
                                form.dismiss();
                                toast(editing == null ? "Автоматизация включена." : "Изменения сохранены.");
                                loadList();
                            }
                        });
                    }
                }).setNegativeButton("Назад", null).show();
    }

    private LinearLayout group(LinearLayout into, String when) {
        LinearLayout box = Ui.column(owner);
        groups.put(when + "#" + groups.size(), box);
        into.addView(box);
        return box;
    }

    private void input(LinearLayout into, String name, String label, String hint, int type) {
        into.addView(Ui.text(owner, label, 13, Palette.MUTED, true), Ui.spaced(owner, -1, 10));
        EditText edit = new EditText(owner);
        Ui.field(edit);
        edit.setHint(hint);
        edit.setInputType(type);
        Object value = draft.opt(name);
        if (value != null && !JSONObject.NULL.equals(value)) {
            String text = String.valueOf(value);
            edit.setText(name.equals("when") ? text.replace('T', ' ') : text.endsWith(".0") ? text.substring(0,
                    text.length() - 2) : text);
        } else if (name.equals("at")) {
            edit.setText("09:00");
        }
        fields.put(name, edit);
        into.addView(edit, Ui.spaced(owner, -1, 4));
    }

    private void choice(LinearLayout into, final String name, String label, final String[] values,
                        final String[] titles) {
        into.addView(Ui.text(owner, label, 13, Palette.MUTED, true), Ui.spaced(owner, -1, 10));
        String current = draft.optString(name, values[0]);
        if (name.equals("type")) {
            current = draft.has("when") ? "once" : draft.has("event") ? "event" : "schedule";
        }
        int index = 0;
        for (int i = 0; i < values.length; i++) {
            index = values[i].equals(current) ? i : index;
        }
        final TextView pill = Ui.pill(owner, titles[index], false, null);
        pill.setTag(values[index]);
        pill.setOnClickListener(new View.OnClickListener() {
            public void onClick(View v) {
                new AlertDialog.Builder(owner).setItems(titles, new DialogInterface.OnClickListener() {
                    public void onClick(DialogInterface dialog, int which) {
                        pill.setText(titles[which]);
                        pill.setTag(values[which]);
                        refresh();
                    }
                }).show();
            }
        });
        fields.put(name, pill);
        into.addView(pill, Ui.spaced(owner, -1, 4));
    }

    private void checks(LinearLayout into, String name, String[] values, String[] titles) {
        LinearLayout row = Ui.row(owner);
        JSONArray chosen = draft.optJSONArray(name);
        for (int i = 0; i < values.length; i++) {
            CheckBox box = new CheckBox(owner);
            box.setText(titles[i]);
            box.setTag(values[i]);
            boolean on = name.equals("parts") && chosen == null && values[i].equals("reminders");
            for (int j = 0; chosen != null && j < chosen.length(); j++) {
                on |= values[i].equals(chosen.optString(j));
            }
            box.setChecked(on);
            fields.put(name + ":" + values[i], box);
            row.addView(box);
        }
        android.widget.HorizontalScrollView scroll = new android.widget.HorizontalScrollView(owner);
        scroll.addView(row);
        into.addView(scroll, Ui.spaced(owner, -1, 6));
    }

    private String value(String name) {
        View view = fields.get(name);
        if (view instanceof EditText) {
            return ((EditText) view).getText().toString().trim();
        }
        return view == null || view.getTag() == null ? "" : String.valueOf(view.getTag());
    }

    /** Видны только поля выбранного вида и запуска. */
    private void refresh() {
        for (Map.Entry<String, View> entry : groups.entrySet()) {
            String rule = entry.getKey().substring(0, entry.getKey().indexOf('#'));
            boolean on;
            if (rule.equals("number")) {
                on = !value("mode").equals("change");
            } else if (rule.equals("clock")) {
                on = !value("every").equals("interval");
            } else {
                String[] parts = rule.split(":");
                on = value(parts[0]).equals(parts[1]);
            }
            entry.getValue().setVisibility(on ? View.VISIBLE : View.GONE);
        }
    }

    private JSONObject collect(JSONObject editing, boolean confirm) {
        JSONObject body = new JSONObject();
        try {
            body.put("kind", value("kind")).put("title", value("title")).put("misfire", value("misfire"))
                    .put("only_changes", ((CheckBox) fields.get("only_changes")).isChecked());
            if (!value("until").isEmpty()) {
                body.put("until", value("until"));
            }
            if (value("kind").equals("task")) {
                body.put("goal", value("goal"));
            } else if (value("kind").equals("monitor")) {
                body.put("source", value("source"));
                if (value("source").equals("search")) {
                    body.put("query", value("query"));
                } else {
                    body.put("url", value("url")).put("mode", value("mode"));
                    if (!value("mode").equals("change")) {
                        body.put("anchor", value("anchor")).put("value", number(value("value")));
                    }
                }
            } else {
                body.put("parts", ticked("parts", new String[] {"reminders", "pc", "weather"})).put("city", value("city"));
            }
            if (value("type").equals("once")) {
                body.put("when", value("when").replace(' ', 'T'));
            } else if (value("type").equals("event")) {
                body.put("event", value("event")).put("target", value("target"));
            } else {
                body.put("every", value("every"));
                if (value("every").equals("interval")) {
                    body.put("hours", number(value("hours")));
                } else {
                    body.put("at", value("at"));
                }
                if (value("every").equals("days")) {
                    body.put("days", ticked("days", DAY_KEYS));
                }
                if (value("every").equals("monthly")) {
                    body.put("day", (int) number(value("day")));
                }
            }
            if (editing != null) {
                body.put("version", editing.optInt("version"));
            }
            body.put("confirm", confirm);
            if (confirm && !draftId.isEmpty()) {
                body.put("request_id", draftId); // повтор после сетевой ошибки не создаст вторую
            }
        } catch (Exception ignored) {
            // поля проверит сервер
        }
        return body;
    }

    private JSONArray ticked(String name, String[] values) {
        JSONArray found = new JSONArray();
        for (String value : values) {
            View box = fields.get(name + ":" + value);
            if (box instanceof CheckBox && ((CheckBox) box).isChecked()) {
                found.put(value);
            }
        }
        return found;
    }

    private static double number(String text) {
        try {
            return Double.parseDouble(text.replace(',', '.'));
        } catch (NumberFormatException e) {
            return 0;
        }
    }

    // ---------- общие настройки ----------

    private void settings() {
        call("GET", "/api/proactive", null, new Done() {
            public void done(int status, JSONObject data) {
                if (status != 200) {
                    toast(failure(status, data));
                    return;
                }
                showSettings(data);
            }
        });
    }

    private void showSettings(JSONObject data) {
        JSONObject s = data.optJSONObject("settings");
        if (s == null) {
            return;
        }
        LinearLayout box = Ui.column(owner);
        box.setPadding(dp(20), dp(8), dp(20), 0);
        final CheckBox enabled = check(box, "Автоматические запуски включены", s.optBoolean("enabled"));
        final CheckBox suggestions = check(box, "Предложения (по известным событиям, без Gemini)",
                s.optBoolean("suggestions"));
        box.addView(Ui.text(owner, "Тихие часы на ПК (ЧЧ:ММ): уведомления копятся, но без звука", 13, Palette.MUTED,
                true), Ui.spaced(owner, -1, 10));
        final EditText from = new EditText(owner);
        Ui.field(from);
        from.setHint("с, например 23:00");
        from.setText(s.optString("quiet_from"));
        box.addView(from, Ui.spaced(owner, -1, 4));
        final EditText to = new EditText(owner);
        Ui.field(to);
        to.setHint("до, например 08:00");
        to.setText(s.optString("quiet_to"));
        box.addView(to, Ui.spaced(owner, -1, 4));
        box.addView(Ui.text(owner, "На этом телефоне", 15, Palette.TEXT, true), Ui.spaced(owner, -1, 16));
        final CheckBox notify = check(box, "Показывать уведомления", Inbox.enabled(prefs));
        final CheckBox details = check(box, "Показывать подробности (на заблокированном экране — всё равно нейтрально)",
                Inbox.details(prefs));
        final CheckBox background = check(box, "Проверять в фоне (примерно раз в 15 минут, когда Android позволит)",
                Inbox.background(prefs));
        JSONObject usage = data.optJSONObject("usage");
        if (usage != null) {
            box.addView(Ui.text(owner, "Сегодня: Gemini " + usage.optInt("model") + " из " + usage.optInt("model_max")
                    + ", задач " + usage.optInt("tasks") + " из " + usage.optInt("tasks_max") + ", проверок сайтов "
                    + usage.optInt("web") + " из " + usage.optInt("web_max") + ".", 13, Palette.MUTED, false),
                    Ui.spaced(owner, -1, 12));
        }
        ScrollView scroll = new ScrollView(owner);
        scroll.addView(box);
        new AlertDialog.Builder(owner).setTitle("Автоматизации").setView(scroll)
                .setPositiveButton("Сохранить", new DialogInterface.OnClickListener() {
                    public void onClick(DialogInterface dialog, int which) {
                        prefs.edit().putBoolean("autoNotify", notify.isChecked())
                                .putBoolean("autoDetails", details.isChecked())
                                .putBoolean("autoBackground", background.isChecked()).apply();
                        Inbox.schedule(owner.getApplicationContext(), prefs);
                        JSONObject body = new JSONObject();
                        try {
                            body.put("enabled", enabled.isChecked()).put("suggestions", suggestions.isChecked())
                                    .put("quiet_from", from.getText().toString().trim())
                                    .put("quiet_to", to.getText().toString().trim());
                        } catch (Exception ignored) {
                            // проверит сервер
                        }
                        call("PATCH", "/api/proactive", body, reload());
                    }
                }).setNegativeButton("Отмена", null).show();
    }

    private CheckBox check(LinearLayout into, String label, boolean on) {
        CheckBox box = new CheckBox(owner);
        box.setText(label);
        box.setChecked(on);
        into.addView(box, Ui.spaced(owner, -1, 6));
        return box;
    }

    // ---------- уведомления ----------

    private void loadInbox() {
        final int mine = ++request;
        call("GET", "/api/notifications?limit=50", null, new Done() {
            public void done(int status, JSONObject data) {
                if (mine != request || section != INBOX) {
                    return;
                }
                drawInbox(status == 200 ? data : null, status == 200 ? "" : failure(status, data));
            }
        });
    }

    private void drawInbox(final JSONObject data, String problem) {
        list.removeAllViews();
        if (data == null) {
            note(problem, true);
            list.addView(Ui.pill(owner, "Повторить", true, new View.OnClickListener() {
                public void onClick(View v) {
                    loadInbox();
                }
            }), Ui.spaced(owner, -2, 10));
            return;
        }
        list.addView(Ui.pill(owner, "Прочитать все", false, new View.OnClickListener() {
            public void onClick(View v) {
                JSONObject body = new JSONObject();
                try {
                    body.put("upto", data.optLong("latest"));
                } catch (Exception ignored) {
                    // тогда прочитаются все
                }
                call("POST", "/api/notifications/read-all", body, inboxReload());
            }
        }), Ui.spaced(owner, -1, 16));
        JSONArray items = data.optJSONArray("items");
        if (items == null || items.length() == 0) {
            note("Уведомлений нет.", false);
            return;
        }
        for (int i = 0; i < items.length(); i++) {
            list.addView(notice(items.optJSONObject(i)), Ui.spaced(owner, -1, Ui.GAP));
        }
    }

    private View notice(final JSONObject n) {
        LinearLayout card = Ui.card(owner);
        boolean unread = !n.optBoolean("read");
        LinearLayout head = Ui.row(owner);
        head.addView(Ui.heading(owner, (unread ? "● " : "") + n.optString("title"), 15, unread ? 700 : 500),
                new LinearLayout.LayoutParams(0, -2, 1));
        head.addView(Ui.text(owner, date((long) n.optDouble("at")), 13, Palette.MUTED, false));
        card.addView(head);
        line(card, n.optString("category_title"), true);
        if (!n.optString("text").isEmpty()) {
            card.addView(Ui.text(owner, n.optString("text"), 14, Palette.TEXT, false), Ui.spaced(owner, -1, 6));
        }
        // Кнопка старого подтверждения уже не действует (срок вышел, задача ушла дальше): не выглядит доступной.
        boolean stale = n.optBoolean("stale");
        if (stale) {
            card.addView(Ui.text(owner, "Это подтверждение уже не действует. Откройте ход задачи: новая кнопка "
                    + "появится после новой проверки.", 13, Palette.WARNING, false), Ui.spaced(owner, -1, 6));
            card.setAlpha(0.8f);
        }
        LinearLayout row = Ui.row(owner);
        final String id = String.valueOf(n.optLong("id"));
        if (!n.optString("chat_id").isEmpty()) {
            boolean answer = n.optString("category").equals("confirm") && !stale || n.optString("category").equals("input");
            button(row, answer ? "Ответить" : "Открыть ход", new Runnable() {
                public void run() {
                    call("POST", "/api/notifications/" + id + "/read", new JSONObject(), ignore());
                    owner.openChat(n.optString("chat_id"));
                }
            });
        }
        if (n.optString("action").startsWith("pause:")) {
            button(row, "Приостановить", new Runnable() {
                public void run() {
                    call("POST", "/api/notifications/" + id + "/accept", new JSONObject(), inboxReload());
                }
            });
        }
        if (!n.optString("action").isEmpty()) {
            button(row, "Не сейчас", new Runnable() {
                public void run() {
                    call("POST", "/api/notifications/" + id + "/dismiss", new JSONObject(), inboxReload());
                }
            });
        } else if (unread) {
            button(row, "Прочитано", new Runnable() {
                public void run() {
                    call("POST", "/api/notifications/" + id + "/read", new JSONObject(), inboxReload());
                }
            });
        }
        if (row.getChildCount() > 0) {
            android.widget.HorizontalScrollView scroll = new android.widget.HorizontalScrollView(owner);
            scroll.addView(row);
            card.addView(scroll, Ui.spaced(owner, -1, 10));
        }
        return card;
    }

    private void button(LinearLayout row, String label, final Runnable run) {
        if (row.getChildCount() > 0) {
            row.addView(new View(owner), new LinearLayout.LayoutParams(dp(8), 1));
        }
        row.addView(Ui.pill(owner, label, false, new View.OnClickListener() {
            public void onClick(View v) {
                run.run();
            }
        }));
    }

    private Done inboxReload() {
        return new Done() {
            public void done(int status, JSONObject data) {
                if (status != 200) {
                    toast(failure(status, data));
                }
                loadInbox();
            }
        };
    }

    private Done ignore() {
        return new Done() {
            public void done(int status, JSONObject data) {
            }
        };
    }

    // ---------- мелочи ----------

    private void note(String text, boolean boxed) {
        TextView view = Ui.text(owner, text, 14, boxed ? Palette.TEXT : Palette.MUTED, false);
        if (boxed) {
            view.setPadding(dp(12), dp(10), dp(12), dp(10));
            view.setBackground(Ui.rounded(owner, Palette.CONFIRM_BUBBLE, Ui.RADIUS));
        }
        list.addView(view, Ui.spaced(owner, -1, 12));
    }

    private void line(LinearLayout card, String text, boolean muted) {
        card.addView(Ui.text(owner, text, 13, muted ? Palette.MUTED : Palette.TEXT, false), Ui.spaced(owner, -1, 4));
    }

    private void pair(LinearLayout box, String name, String value) {
        if (value == null || value.isEmpty()) {
            return;
        }
        box.addView(Ui.text(owner, name, 13, Palette.MUTED, true), Ui.spaced(owner, -1, 8));
        box.addView(Ui.text(owner, value, 15, Palette.TEXT, false), Ui.spaced(owner, -1, 2));
    }

    private static String first(String text) {
        int end = text.indexOf('\n');
        return end < 0 ? text : text.substring(0, end);
    }

    private static String date(long seconds) {
        return seconds <= 0 ? "—" : new SimpleDateFormat("d MMM, HH:mm", new Locale("ru")).format(new Date(seconds * 1000));
    }

    private int dp(int value) {
        return Ui.dp(owner, value);
    }
}
