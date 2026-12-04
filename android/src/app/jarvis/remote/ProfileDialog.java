package app.jarvis.remote;

import android.app.AlertDialog;
import android.net.Uri;
import android.os.Handler;
import android.text.InputType;
import android.view.View;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

import org.json.JSONArray;
import org.json.JSONObject;

import java.util.ArrayList;
import java.util.Iterator;
import java.util.List;

/**
 * Персональный профиль (server/INTELLIGENCE.md): значения по умолчанию, свои слова (алиасы), проекты, быстрые
 * кнопки и предложения по привычкам. Всё хранит сервер (/api/profile), окно на ПК показывает то же самое.
 * Предложение ничего не добавляет само: только по нажатию «Добавить».
 */
final class ProfileDialog {
    private final MainActivity owner;
    private final Handler handler = new Handler();
    private LinearLayout list;
    private JSONObject data;

    ProfileDialog(MainActivity owner) {
        this.owner = owner;
    }

    void show() {
        list = Ui.column(owner);
        list.setPadding(dp(20), dp(8), dp(20), dp(16));
        list.addView(Ui.text(owner, "Загружаю…", 14, Palette.MUTED, false));
        ScrollView scroll = new ScrollView(owner);
        scroll.addView(list);
        new AlertDialog.Builder(owner).setTitle("Профиль").setView(scroll).setPositiveButton("Закрыть", null).show();
        load();
    }

    private void load() {
        call("GET", "/api/profile", null, null);
    }

    /** Запрос в фоне; после изменения профиль перечитывается. */
    private void call(final String method, final String path, final String body, final String done) {
        final Api api = owner.api();
        new Thread() {
            public void run() {
                JSONObject result = null;
                String failure = "";
                try {
                    Api.Reply reply = api.send(method, path, body);
                    JSONObject json = reply.body.startsWith("{") ? new JSONObject(reply.body) : new JSONObject();
                    if (reply.status == 404) {
                        failure = "Ассистент на компьютере старой версии: перезапустите его.";
                    } else if (reply.status >= 400) {
                        Object detail = json.opt("detail");
                        failure = detail instanceof String ? (String) detail : "Ошибка сервера " + reply.status + ".";
                    } else {
                        result = json;
                    }
                } catch (Exception e) {
                    failure = "Нет связи с компьютером.";
                }
                final JSONObject got = result;
                final String problem = failure;
                handler.post(new Runnable() {
                    public void run() {
                        if (owner.isDestroyed()) {
                            return;
                        }
                        if (got == null) {
                            owner.notice(problem);
                            if (data == null) {
                                list.removeAllViews();
                                list.addView(Ui.text(owner, problem, 14, Palette.TEXT, false));
                            }
                        } else if (done == null) {
                            data = got;
                            draw();
                        } else {
                            owner.notice(done);
                            load();
                        }
                    }
                });
            }
        }.start();
    }

    private void draw() {
        list.removeAllViews();
        heading("Что Jarvis учитывает по умолчанию",
                "Слова в самой команде всегда важнее. Права и разрешённые программы это не меняет.");
        JSONArray prefs = data.optJSONArray("prefs");
        for (int i = 0; prefs != null && i < prefs.length(); i++) {
            final JSONObject pref = prefs.optJSONObject(i);
            String value = pref.optString("value");
            String shown = value.isEmpty() ? "не задано" : pref.optJSONObject("titles") != null
                    ? pref.optJSONObject("titles").optString(value, value) : value;
            item(pref.optString("title"), shown, button("Изменить", new View.OnClickListener() {
                public void onClick(View v) {
                    choosePref(pref);
                }
            }));
        }

        heading("Мои слова", "«телега» — Telegram, «конспекты» — папка.");
        JSONArray aliases = data.optJSONArray("aliases");
        final JSONObject kinds = data.optJSONObject("alias_kinds");
        for (int i = 0; aliases != null && i < aliases.length(); i++) {
            final JSONObject a = aliases.optJSONObject(i);
            item("«" + a.optString("alias") + "»", (kinds == null ? a.optString("kind")
                    : kinds.optString(a.optString("kind"), a.optString("kind"))) + ": " + a.optString("target"),
                    button("Удалить", new View.OnClickListener() {
                        public void onClick(View v) {
                            call("POST", "/api/profile/aliases/delete", json("alias", a.optString("alias")), "Удалено");
                        }
                    }));
        }
        list.addView(button("Добавить слово", new View.OnClickListener() {
            public void onClick(View v) {
                addAlias(kinds);
            }
        }), Ui.spaced(owner, -2, 8));

        heading("Проекты", "Скажите «продолжим работу над …» — Jarvis возьмёт описание, этап и что дальше.");
        JSONArray projects = data.optJSONArray("projects");
        for (int i = 0; projects != null && i < projects.length(); i++) {
            final JSONObject p = projects.optJSONObject(i);
            StringBuilder about = new StringBuilder();
            for (String key : new String[] {"description", "stage", "next", "repo"}) {
                if (!p.optString(key).isEmpty()) {
                    about.append(about.length() > 0 ? " · " : "").append(p.optString(key));
                }
            }
            item(p.optString("name"), about.length() == 0 ? "без описания" : about.toString(),
                    button("Удалить", new View.OnClickListener() {
                        public void onClick(View v) {
                            call("POST", "/api/profile/projects/delete", json("name", p.optString("name")), "Удалено");
                        }
                    }));
        }
        list.addView(button("Новый проект", new View.OnClickListener() {
            public void onClick(View v) {
                addProject();
            }
        }), Ui.spaced(owner, -2, 8));

        heading("Быстрые кнопки", "Показываются первыми над полем ввода чата, здесь и на ПК.");
        final JSONArray quick = data.optJSONArray("quick");
        final JSONObject actions = data.optJSONObject("quick_actions");
        for (int i = 0; quick != null && i < quick.length(); i++) {
            final JSONObject q = quick.optJSONObject(i);
            final int index = i;
            String what = actions == null ? q.optString("action") : actions.optString(q.optString("action"));
            item(q.optString("label"), what + (q.optString("target").isEmpty() ? "" : ": " + q.optString("target")),
                    button("↑", new View.OnClickListener() {
                        public void onClick(View v) {
                            order(quick, index, -1);
                        }
                    }),
                    button("↓", new View.OnClickListener() {
                        public void onClick(View v) {
                            order(quick, index, 1);
                        }
                    }),
                    button("Имя", new View.OnClickListener() {
                        public void onClick(View v) {
                            rename(q);
                        }
                    }),
                    button("Удалить", new View.OnClickListener() {
                        public void onClick(View v) {
                            call("DELETE", "/api/profile/quick/" + Uri.encode(q.optString("id")), null, "Удалено");
                        }
                    }));
        }
        list.addView(button("Добавить кнопку", new View.OnClickListener() {
            public void onClick(View v) {
                addQuick(actions);
            }
        }), Ui.spaced(owner, -2, 8));

        JSONArray suggestions = data.optJSONArray("suggestions");
        if (suggestions != null && suggestions.length() > 0) {
            heading("Часто просите", "Счёт ведётся только по командам Jarvis. Само ничего не добавляется.");
            for (int i = 0; i < suggestions.length(); i++) {
                final JSONObject s = suggestions.optJSONObject(i);
                item(s.optString("label"), s.optInt("count") + " раз через Jarvis", button("Добавить",
                        new View.OnClickListener() {
                            public void onClick(View v) {
                                call("POST", "/api/profile/quick", json("label", s.optString("label"), "action",
                                        s.optString("action"), "target", s.optString("target")), "Кнопка добавлена");
                            }
                        }));
            }
            list.addView(button("Забыть счётчики", new View.OnClickListener() {
                public void onClick(View v) {
                    call("POST", "/api/profile/usage/forget", null, "Счётчики очищены");
                }
            }), Ui.spaced(owner, -2, 8));
        }
    }

    // ---------- изменения ----------

    private void choosePref(final JSONObject pref) {
        final JSONArray options = pref.optJSONArray("options");
        if (options != null && options.length() > 0) {
            final List<String> values = new ArrayList<String>();
            List<String> titles = new ArrayList<String>();
            values.add("");
            titles.add("не задано");
            JSONObject names = pref.optJSONObject("titles");
            for (int i = 0; i < options.length(); i++) {
                values.add(options.optString(i));
                titles.add(names == null ? options.optString(i) : names.optString(options.optString(i)));
            }
            new AlertDialog.Builder(owner).setTitle(pref.optString("title"))
                    .setItems(titles.toArray(new String[0]), new android.content.DialogInterface.OnClickListener() {
                        public void onClick(android.content.DialogInterface d, int which) {
                            call("PUT", "/api/profile/prefs", json("key", pref.optString("key"), "value",
                                    values.get(which)), "Сохранено");
                        }
                    }).show();
            return;
        }
        final EditText field = field("не задано", pref.optString("value"));
        ask(pref.optString("title"), new Runnable() {
            public void run() {
                call("PUT", "/api/profile/prefs", json("key", pref.optString("key"), "value",
                        field.getText().toString().trim()), "Сохранено");
            }
        }, field);
    }

    private void addAlias(JSONObject kinds) {
        final List<String> keys = keys(kinds);
        final EditText alias = field("Слово, например: телега", "");
        final EditText target = field("Программа, путь или https://…", "");
        final TextView kind = Ui.pill(owner, "Что это: " + title(kinds, keys.get(0)), false, null);
        final int[] chosen = {0};
        final JSONObject names = kinds;
        kind.setOnClickListener(new View.OnClickListener() {
            public void onClick(View v) {
                chosen[0] = (chosen[0] + 1) % keys.size();
                kind.setText("Что это: " + title(names, keys.get(chosen[0])));
            }
        });
        ask("Новое слово", new Runnable() {
            public void run() {
                call("POST", "/api/profile/aliases", json("alias", alias.getText().toString().trim(), "kind",
                        keys.get(chosen[0]), "target", target.getText().toString().trim()), "Сохранено");
            }
        }, alias, kind, target);
    }

    private void addProject() {
        final EditText name = field("Название", "");
        final EditText about = field("О проекте", "");
        final EditText stage = field("Текущий этап", "");
        final EditText next = field("Что дальше", "");
        ask("Новый проект", new Runnable() {
            public void run() {
                call("POST", "/api/profile/projects", json("name", name.getText().toString().trim(), "description",
                        about.getText().toString().trim(), "stage", stage.getText().toString().trim(), "next",
                        next.getText().toString().trim()), "Сохранено");
            }
        }, name, about, stage, next);
    }

    private void addQuick(JSONObject actions) {
        final List<String> keys = keys(actions);
        final EditText label = field("Название кнопки", "");
        final EditText target = field("Программа, сценарий, фраза, проект или https://", "");
        final TextView action = Ui.pill(owner, "Действие: " + title(actions, keys.get(0)), false, null);
        final int[] chosen = {0};
        final JSONObject names = actions;
        action.setOnClickListener(new View.OnClickListener() {
            public void onClick(View v) {
                chosen[0] = (chosen[0] + 1) % keys.size();
                action.setText("Действие: " + title(names, keys.get(chosen[0])));
            }
        });
        ask("Новая кнопка", new Runnable() {
            public void run() {
                call("POST", "/api/profile/quick", json("label", label.getText().toString().trim(), "action",
                        keys.get(chosen[0]), "target", target.getText().toString().trim()), "Кнопка добавлена");
            }
        }, label, action, target);
    }

    private void rename(final JSONObject q) {
        final EditText label = field("Название кнопки", q.optString("label"));
        ask("Переименовать", new Runnable() {
            public void run() {
                call("PUT", "/api/profile/quick/" + Uri.encode(q.optString("id")),
                        json("label", label.getText().toString().trim()), "Сохранено");
            }
        }, label);
    }

    private void order(JSONArray quick, int index, int step) {
        int other = index + step;
        if (other < 0 || other >= quick.length()) {
            return;
        }
        JSONArray ids = new JSONArray();
        for (int i = 0; i < quick.length(); i++) {
            int from = i == index ? other : i == other ? index : i;
            ids.put(quick.optJSONObject(from).optString("id"));
        }
        try {
            call("PUT", "/api/profile/quick/order", new JSONObject().put("ids", ids).toString(), "Порядок сохранён");
        } catch (org.json.JSONException ignored) {
            // не бывает
        }
    }

    // ---------- элементы ----------

    private void heading(String title, String hint) {
        list.addView(Ui.text(owner, title, 16, Palette.TEXT, true), Ui.spaced(owner, -1, 18));
        list.addView(Ui.text(owner, hint, 13, Palette.MUTED, false), Ui.spaced(owner, -1, 4));
    }

    private void item(String title, String about, View... buttons) {
        LinearLayout card = Ui.card(owner);
        card.addView(Ui.text(owner, title, 15, Palette.TEXT, true));
        card.addView(Ui.text(owner, about, 13, Palette.MUTED, false));
        LinearLayout row = Ui.row(owner);
        for (int i = 0; i < buttons.length; i++) {
            LinearLayout.LayoutParams gap = new LinearLayout.LayoutParams(-2, -2);
            gap.rightMargin = dp(6);
            row.addView(buttons[i], gap);
        }
        card.addView(row, Ui.spaced(owner, -2, 8));
        list.addView(card, Ui.spaced(owner, -1, 8));
    }

    private TextView button(String label, View.OnClickListener listener) {
        return Ui.pill(owner, label, false, listener);
    }

    private EditText field(String hint, String value) {
        EditText field = new EditText(owner);
        field.setHint(hint);
        field.setText(value);
        field.setInputType(InputType.TYPE_CLASS_TEXT);
        field.setSingleLine(true);
        Ui.field(field);
        return field;
    }

    private void ask(String title, final Runnable save, View... views) {
        LinearLayout box = Ui.column(owner);
        box.setPadding(dp(20), dp(8), dp(20), 0);
        for (View view : views) {
            box.addView(view, Ui.spaced(owner, -1, 8));
        }
        new AlertDialog.Builder(owner).setTitle(title).setView(box).setNegativeButton("Отмена", null)
                .setPositiveButton("Сохранить", new android.content.DialogInterface.OnClickListener() {
                    public void onClick(android.content.DialogInterface d, int which) {
                        save.run();
                    }
                }).show();
    }

    private static List<String> keys(JSONObject names) {
        List<String> keys = new ArrayList<String>();
        if (names != null) {
            for (Iterator<String> it = names.keys(); it.hasNext();) {
                keys.add(it.next());
            }
        }
        if (keys.isEmpty()) {
            keys.add("app");
        }
        return keys;
    }

    private static String title(JSONObject names, String key) {
        return names == null ? key : names.optString(key, key);
    }

    /** {"k1": v1, "k2": v2, …} из пар строк. */
    private static String json(String... pairs) {
        JSONObject body = new JSONObject();
        try {
            for (int i = 0; i + 1 < pairs.length; i += 2) {
                body.put(pairs[i], pairs[i + 1]);
            }
        } catch (org.json.JSONException ignored) {
            // строки всегда кладутся
        }
        return body.toString();
    }

    private int dp(int value) {
        return Ui.dp(owner, value);
    }
}
