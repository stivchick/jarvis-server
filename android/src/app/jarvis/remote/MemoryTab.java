package app.jarvis.remote;

import android.app.AlertDialog;
import android.content.DialogInterface;
import android.net.Uri;
import android.os.Handler;
import android.text.Editable;
import android.text.InputType;
import android.text.TextWatcher;
import android.view.View;
import android.widget.EditText;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.TextView;

import org.json.JSONArray;
import org.json.JSONObject;

import java.text.SimpleDateFormat;
import java.util.ArrayList;
import java.util.Date;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;

/**
 * Вкладка «Память»: что Jarvis запомнил надолго, для всех чатов (/api/memory). Просмотр по категориям, поиск по смыслу,
 * добавить, изменить, удалить. Всё решает сервер — тот же слой, что у инструментов remember, recall и forget.
 */
final class MemoryTab {
    private static final int SEARCH_DELAY_MS = 400;
    private static final int MAX_TEXT = 500;

    private final MainActivity owner;
    private final Handler handler = new Handler();
    private final List<JSONObject> items = new ArrayList<JSONObject>();
    private final Map<String, String> categories = new LinkedHashMap<String, String>();
    private String query = "";
    private String category = "";
    private int total;
    private boolean loading;
    private boolean loaded;
    private String problem = "";
    private int request; // ответы на прежние запросы не показываются

    private TextView details;
    private TextView chooser;
    private LinearLayout list;

    private final Runnable find = new Runnable() {
        public void run() {
            load();
        }
    };

    MemoryTab(MainActivity owner) {
        this.owner = owner;
    }

    // ---------- вид ----------

    /** Поиск, выбор категории, «Запомнить новое» и список. */
    View view() {
        LinearLayout box = Ui.column(owner);

        LinearLayout field = Ui.row(owner);
        field.setMinimumHeight(dp(50));
        field.setPadding(dp(14), 0, dp(14), 0);
        field.setBackground(Ui.glass(owner));
        ImageView glass = new ImageView(owner);
        glass.setImageDrawable(new Icons(Icons.SEARCH, Palette.TEXT));
        field.addView(glass, new LinearLayout.LayoutParams(dp(18), dp(18)));
        EditText search = new EditText(owner);
        search.setHint("Найти по смыслу");
        search.setInputType(InputType.TYPE_CLASS_TEXT);
        search.setSingleLine(true);
        Ui.plain(search);
        search.setPadding(dp(10), dp(10), 0, dp(10));
        search.addTextChangedListener(new TextWatcher() {
            public void beforeTextChanged(CharSequence s, int start, int count, int after) {
            }

            public void onTextChanged(CharSequence s, int start, int before, int count) {
            }

            public void afterTextChanged(Editable s) {
                query = s.toString().trim();
                handler.removeCallbacks(find);
                handler.postDelayed(find, SEARCH_DELAY_MS);
            }
        });
        field.addView(search, new LinearLayout.LayoutParams(0, -2, 1));
        box.addView(field, Ui.spaced(owner, -1, 16));

        LinearLayout buttons = Ui.row(owner);
        chooser = Ui.pill(owner, "Все категории", false, new View.OnClickListener() {
            public void onClick(View v) {
                chooseFilter();
            }
        });
        buttons.addView(chooser, new LinearLayout.LayoutParams(0, -2, 1));
        LinearLayout.LayoutParams gap = new LinearLayout.LayoutParams(0, -2, 1);
        gap.leftMargin = dp(8);
        buttons.addView(Ui.pill(owner, "Запомнить новое", true, new View.OnClickListener() {
            public void onClick(View v) {
                add();
            }
        }), gap);
        box.addView(buttons, Ui.spaced(owner, -1, 10));
        box.addView(Ui.pill(owner, "Профиль: мои слова, проекты, быстрые кнопки", false, new View.OnClickListener() {
            public void onClick(View v) {
                new ProfileDialog(owner).show();
            }
        }), Ui.spaced(owner, -1, 8));

        details = Ui.text(owner, "", 13, Palette.MUTED, false);
        box.addView(details, Ui.spaced(owner, -1, 10));
        list = Ui.column(owner);
        box.addView(list);
        draw();
        return box;
    }

    private void draw() {
        details.setText(loading ? "Загружаю…" : !problem.isEmpty() || !loaded ? ""
                : !query.isEmpty() ? "Найдено: " + items.size() : "Записей: " + total);
        chooser.setText(category.isEmpty() ? "Все категории" : title(category));
        list.removeAllViews();
        if (!problem.isEmpty()) {
            LinearLayout card = Ui.card(owner);
            card.addView(Ui.text(owner, problem, 14, Palette.TEXT, false));
            card.addView(Ui.pill(owner, "Повторить", true, new View.OnClickListener() {
                public void onClick(View v) {
                    load();
                }
            }), Ui.spaced(owner, -2, 12));
            list.addView(card, Ui.spaced(owner, -1, Ui.GAP));
            return;
        }
        if (loaded && !loading && items.isEmpty()) {
            TextView nothing = Ui.text(owner, !query.isEmpty() ? "Ничего похожего в памяти нет."
                    : !category.isEmpty() ? "В этой категории ничего нет."
                    : "Память пуста. Скажите «Запомни, что…» в чате или нажмите «Запомнить новое».",
                    14, Palette.MUTED, false);
            nothing.setPadding(0, dp(20), 0, 0);
            list.addView(nothing);
            return;
        }
        String shown = null;
        for (int i = 0; i < items.size(); i++) {
            JSONObject item = items.get(i);
            String group = item.optString("category");
            if (query.isEmpty() && category.isEmpty() && !group.equals(shown)) {
                list.addView(Ui.heading(owner, item.optString("category_title", title(group)), 17, 600),
                        Ui.spaced(owner, -1, i == 0 ? 6 : 18));
                Ui.divide(list, true);
            } else if (i == 0) {
                Ui.divide(list, true);
            }
            shown = group;
            list.addView(row(item), new LinearLayout.LayoutParams(-1, -2));
            Ui.divide(list, false);
        }
        if (!category.isEmpty() && query.isEmpty() && !items.isEmpty()) {
            list.addView(Ui.pill(owner, "Забыть всю категорию", false, new View.OnClickListener() {
                public void onClick(View v) {
                    forgetCategory();
                }
            }), Ui.spaced(owner, -1, 18));
        }
    }

    private View row(final JSONObject item) {
        LinearLayout row = Ui.row(owner);
        row.setMinimumHeight(dp(64));
        row.setPadding(0, dp(10), 0, dp(10));
        Ui.pressable(row, new android.graphics.drawable.ColorDrawable(0));
        LinearLayout words = Ui.column(owner);
        boolean outdated = item.optBoolean("outdated");
        words.addView(Ui.text(owner, item.optString("text"), 16, outdated ? Palette.MUTED : Palette.TEXT, true));
        StringBuilder note = new StringBuilder(item.optString("category_title", title(item.optString("category"))));
        note.append(" · ").append(item.optString("source_title", item.optString("source")));
        note.append(" · ").append(date(item.optLong("created")));
        if (item.optLong("updated") != item.optLong("created")) {
            note.append(" · изменено ").append(date(item.optLong("updated")));
        }
        if (outdated) {
            note.append(" · возможно, устарело");
        }
        if (!item.optString("how").isEmpty()) {
            note.append(" · найдено ").append(item.optString("how"));
        }
        words.addView(Ui.text(owner, note, 13, Palette.MUTED, false));
        row.addView(words, new LinearLayout.LayoutParams(0, -2, 1));
        ImageView arrow = new ImageView(owner);
        arrow.setImageDrawable(new Icons(Icons.MORE, Palette.TEXT));
        row.addView(arrow, new LinearLayout.LayoutParams(dp(20), dp(20)));
        row.setContentDescription(item.optString("text") + ", " + note);
        row.setOnClickListener(new View.OnClickListener() {
            public void onClick(View v) {
                actions(item);
            }
        });
        return row;
    }

    // ---------- данные ----------

    /** Вкладку открыли: загружает список заново (память могли изменить из чата). */
    void open() {
        load();
    }

    void reconnected() {
        if (!problem.isEmpty()) {
            load();
        }
    }

    private void load() {
        handler.removeCallbacks(find);
        final int mine = ++request;
        loading = true;
        problem = "";
        draw();
        final Api api = owner.api();
        final String url = "/api/memory?query=" + Uri.encode(query) + "&category=" + Uri.encode(category);
        new Thread() {
            public void run() {
                JSONObject data = null;
                String failure = "";
                try {
                    Api.Reply reply = api.send("GET", url, null);
                    JSONObject body = reply.body.startsWith("{") ? new JSONObject(reply.body) : new JSONObject();
                    if (reply.status == 200) {
                        data = body;
                    } else {
                        failure = failure(reply.status, body);
                    }
                } catch (Exception e) {
                    failure = "Нет связи с компьютером.";
                }
                final JSONObject result = data;
                final String text = failure;
                handler.post(new Runnable() {
                    public void run() {
                        if (mine != request || owner.isDestroyed()) {
                            return;
                        }
                        loading = false;
                        if (result == null) {
                            problem = text;
                        } else {
                            take(result);
                        }
                        draw();
                    }
                });
            }
        }.start();
    }

    private void take(JSONObject data) {
        loaded = true;
        total = data.optInt("total");
        JSONObject titles = data.optJSONObject("categories");
        if (titles != null && categories.isEmpty()) {
            JSONArray names = titles.names();
            for (int i = 0; names != null && i < names.length(); i++) {
                categories.put(names.optString(i), titles.optString(names.optString(i)));
            }
        }
        items.clear();
        JSONArray found = data.optJSONArray("items");
        for (int i = 0; found != null && i < found.length(); i++) {
            items.add(found.optJSONObject(i));
        }
        if (query.isEmpty()) { // по категориям в их порядке, внутри — новые первыми (так отдаёт сервер)
            final List<String> order = new ArrayList<String>(categories.keySet());
            java.util.Collections.sort(items, new java.util.Comparator<JSONObject>() {
                public int compare(JSONObject a, JSONObject b) {
                    return place(order, a) - place(order, b);
                }
            });
        }
    }

    private static int place(List<String> order, JSONObject item) {
        int at = order.indexOf(item.optString("category"));
        return at < 0 ? order.size() : at;
    }

    /** Изменение на сервере, затем список заново. */
    private void change(final String method, final String path, final String json, final String done) {
        final Api api = owner.api();
        new Thread() {
            public void run() {
                String told;
                try {
                    Api.Reply reply = api.send(method, path, json);
                    JSONObject body = reply.body.startsWith("{") ? new JSONObject(reply.body) : new JSONObject();
                    if (reply.status == 200) {
                        told = done.isEmpty() ? body.optString("message") : done;
                        if (body.optJSONArray("similar") != null) {
                            told += " Похожие прежние записи помечены как, возможно, устаревшие.";
                        }
                    } else {
                        told = failure(reply.status, body);
                    }
                } catch (Exception e) {
                    told = "Нет связи с компьютером.";
                }
                final String text = told;
                handler.post(new Runnable() {
                    public void run() {
                        if (owner.isDestroyed()) {
                            return;
                        }
                        if (!text.isEmpty()) {
                            owner.notice(text);
                        }
                        load();
                    }
                });
            }
        }.start();
    }

    private static String failure(int status, JSONObject body) {
        if (status == 404 && body.optString("detail").isEmpty() || status == 405) {
            return "Ассистент на компьютере старой версии: памяти в нём нет. Обновите его.";
        }
        if (status == 401) {
            return "Неверный API Key. Проверьте настройки.";
        }
        return body.optString("detail", "Ошибка сервера " + status + ".");
    }

    // ---------- действия ----------

    private void chooseFilter() {
        final List<String> keys = new ArrayList<String>(categories.keySet());
        String[] names = new String[keys.size() + 1];
        names[0] = "Все категории";
        for (int i = 0; i < keys.size(); i++) {
            names[i + 1] = categories.get(keys.get(i));
        }
        new AlertDialog.Builder(owner).setTitle("Категория").setItems(names, new DialogInterface.OnClickListener() {
            public void onClick(DialogInterface dialog, int which) {
                category = which == 0 ? "" : keys.get(which - 1);
                load();
            }
        }).show();
    }

    private void add() {
        ask("Запомнить надолго", "", new Text() {
            public void entered(final String text) {
                final List<String> keys = new ArrayList<String>(categories.keySet());
                if (keys.isEmpty()) {
                    keys.add("other");
                }
                String[] names = new String[keys.size()];
                for (int i = 0; i < keys.size(); i++) {
                    names[i] = title(keys.get(i));
                }
                new AlertDialog.Builder(owner).setTitle("Категория").setItems(names,
                        new DialogInterface.OnClickListener() {
                            public void onClick(DialogInterface dialog, int which) {
                                change("POST", "/api/memory", body(text, keys.get(which)), "");
                            }
                        }).show();
            }
        });
    }

    private void actions(final JSONObject item) {
        new AlertDialog.Builder(owner).setTitle(item.optString("text"))
                .setItems(new String[] {"Изменить", "Удалить"}, new DialogInterface.OnClickListener() {
                    public void onClick(DialogInterface dialog, int which) {
                        if (which == 0) {
                            edit(item);
                        } else {
                            forget(item);
                        }
                    }
                }).setNegativeButton("Закрыть", null).show();
    }

    private void edit(final JSONObject item) {
        ask("Изменить запись", item.optString("text"), new Text() {
            public void entered(String text) {
                if (!text.equals(item.optString("text"))) {
                    change("PUT", "/api/memory/" + item.optInt("id"), body(text, null), "Запись изменена.");
                }
            }
        });
    }

    private void forget(final JSONObject item) {
        new AlertDialog.Builder(owner).setTitle("Забыть навсегда?").setMessage(item.optString("text"))
                .setNegativeButton("Нет", null)
                .setPositiveButton("Забыть", new DialogInterface.OnClickListener() {
                    public void onClick(DialogInterface dialog, int which) {
                        change("DELETE", "/api/memory/" + item.optInt("id"), null, "Забыто.");
                    }
                }).show();
    }

    private void forgetCategory() {
        final String chosen = category;
        new AlertDialog.Builder(owner).setTitle("Забыть всю категорию?")
                .setMessage("«" + title(chosen) + "», записей: " + items.size() + ". Это нельзя отменить.")
                .setNegativeButton("Нет", null)
                .setPositiveButton("Забыть все", new DialogInterface.OnClickListener() {
                    public void onClick(DialogInterface dialog, int which) {
                        change("DELETE", "/api/memory?category=" + Uri.encode(chosen) + "&confirm=true", null,
                                "Категория забыта.");
                    }
                }).show();
    }

    private interface Text {
        void entered(String text);
    }

    private void ask(String title, String value, final Text then) {
        final EditText input = new EditText(owner);
        Ui.field(input);
        input.setText(value);
        input.setHint("Например: я предпочитаю краткие ответы");
        input.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_CAP_SENTENCES
                | InputType.TYPE_TEXT_FLAG_MULTI_LINE);
        input.setFilters(new android.text.InputFilter[] {new android.text.InputFilter.LengthFilter(MAX_TEXT)});
        LinearLayout box = Ui.column(owner);
        box.setPadding(dp(20), dp(8), dp(20), 0);
        box.addView(input, new LinearLayout.LayoutParams(-1, -2));
        new AlertDialog.Builder(owner).setTitle(title).setView(box)
                .setNegativeButton("Отмена", null)
                .setPositiveButton("Сохранить", new DialogInterface.OnClickListener() {
                    public void onClick(DialogInterface dialog, int which) {
                        String text = input.getText().toString().trim();
                        if (!text.isEmpty()) {
                            then.entered(text);
                        }
                    }
                }).show();
    }

    private static String body(String text, String category) {
        try {
            JSONObject json = new JSONObject().put("text", text);
            if (category != null) {
                json.put("category", category);
            }
            return json.toString();
        } catch (Exception e) {
            return "{}";
        }
    }

    private String title(String key) {
        String name = categories.get(key);
        return name == null ? key : name;
    }

    private static String date(long seconds) {
        return new SimpleDateFormat("dd.MM.yyyy HH:mm", Locale.getDefault()).format(new Date(seconds * 1000));
    }

    private int dp(int value) {
        return Ui.dp(owner, value);
    }
}
