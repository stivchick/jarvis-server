package app.jarvis.remote;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.res.ColorStateList;
import android.text.InputType;
import android.view.View;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.RadioButton;
import android.widget.RadioGroup;
import android.widget.ScrollView;

import org.json.JSONArray;
import org.json.JSONObject;

/**
 * JARVIS Research & Studio (server/STUDIO.md, server/RESEARCH.md): карточки созданных материалов (в чате, голосе и
 * Live), список «Материалы» и окно «Глубокое исследование». Пути на диске сервер не отдаёт; файл попадает на телефон
 * только по «Скачать», в выбранное место. Открыть на ПК можно лишь в окне на самом компьютере.
 */
final class Studio {
    /** «Скачать»: ссылка уже получена, осталось выбрать место (как у карточки файла). */
    interface Saver {
        void save(JSONObject file);
    }

    private Studio() {
    }

    /** Карточки материалов: название, тип, размер, страницы/слайды/листы; «Скачать», «В Файлы», «PDF». */
    static View cards(final Activity a, final Api api, JSONArray items, final Saver saver, final Transfers.Done say) {
        LinearLayout box = Ui.column(a);
        for (int i = 0; items != null && i < items.length(); i++) {
            JSONObject item = items.optJSONObject(i);
            if (item != null) {
                box.addView(card(a, api, item, saver, say), Ui.spaced(a, -1, 8));
            }
        }
        return box;
    }

    static View card(final Activity a, final Api api, final JSONObject item, final Saver saver,
                     final Transfers.Done say) {
        LinearLayout card = Ui.card(a);
        card.addView(Ui.text(a, item.optString("title"), 15, Palette.TEXT, true));
        StringBuilder note = new StringBuilder(item.optString("type"));
        for (String key : new String[] {"size_text", "count_text"}) {
            if (!item.optString(key).isEmpty()) {
                note.append(" · ").append(item.optString(key));
            }
        }
        if (item.optInt("version") > 1) {
            note.append(" · версия ").append(item.optInt("version"));
        }
        card.addView(Ui.text(a, item.optBoolean("exists", true) ? note.toString() : "Файл перемещён или удалён", 13,
                Palette.MUTED, false), Ui.spaced(a, -1, 4));
        if (!item.optBoolean("exists", true)) {
            return card;
        }
        final int id = item.optInt("id");
        LinearLayout row = Ui.row(a);
        row.addView(Ui.pill(a, "Скачать", true, new View.OnClickListener() {
            public void onClick(View v) {
                call(a, api, "/api/studio/" + id + "/link", null, new Result() {
                    public void done(JSONObject reply) {
                        saver.save(reply);
                    }
                }, say);
            }
        }));
        gap(a, row);
        row.addView(Ui.pill(a, "В «Файлы»", false, new View.OnClickListener() {
            public void onClick(View v) {
                call(a, api, "/api/studio/" + id + "/shelf", null, new Result() {
                    public void done(JSONObject reply) {
                        say.finished("Файл во вкладке «Файлы».");
                    }
                }, say);
            }
        }));
        JSONArray exports = item.optJSONArray("exports");
        if (exports != null && exports.toString().contains("\"pdf\"")) {
            gap(a, row);
            row.addView(Ui.pill(a, "В PDF", false, new View.OnClickListener() {
                public void onClick(View v) {
                    call(a, api, "/api/studio/" + id + "/export", "{\"format\":\"pdf\"}", new Result() {
                        public void done(JSONObject reply) {
                            say.finished("Готово: " + reply.optJSONObject("material").optString("name"));
                        }
                    }, say);
                }
            }));
        }
        card.addView(row, Ui.spaced(a, -2, 10));
        return card;
    }

    private static void gap(Activity a, LinearLayout row) {
        row.addView(new View(a), new LinearLayout.LayoutParams(Ui.dp(a, 8), 1));
    }

    interface Result {
        void done(JSONObject reply);
    }

    /** POST в фоне; итог — в потоке экрана. Отказ сервера показывается его же словами. */
    static void call(final Activity a, final Api api, final String path, final String json, final Result result,
                     final Transfers.Done say) {
        new Thread() {
            public void run() {
                JSONObject body = null;
                String why = "Нет связи с компьютером.";
                try {
                    Api.Reply reply = api.send("POST", path, json == null ? "{}" : json);
                    JSONObject data = reply.body.startsWith("{") ? new JSONObject(reply.body) : new JSONObject();
                    if (reply.status == 200) {
                        body = data;
                    } else {
                        why = data.optString("detail", reply.status == 404 ? "Сервер не поддерживает Studio: обновите его."
                                : "Сервер ответил " + reply.status + ".");
                    }
                } catch (Exception ignored) {
                    // why — нет связи
                }
                final JSONObject ok = body;
                final String problem = why;
                a.runOnUiThread(new Runnable() {
                    public void run() {
                        if (a.isDestroyed()) {
                            return;
                        }
                        if (ok != null) {
                            result.done(ok);
                        } else {
                            say.finished(problem);
                        }
                    }
                });
            }
        }.start();
    }

    /** Список «Материалы»: последние документы, презентации, таблицы, PDF и отчёты. */
    static void materials(final Activity a, final Api api, final Saver saver, final Transfers.Done say) {
        new Thread() {
            public void run() {
                JSONObject data = null;
                String why = "Нет связи с компьютером.";
                try {
                    Api.Reply reply = api.send("GET", "/api/studio?limit=30", null);
                    data = reply.status == 200 ? new JSONObject(reply.body) : null;
                    if (data == null) {
                        why = reply.status == 404 ? "Сервер не поддерживает Studio: обновите его."
                                : new JSONObject(reply.body.startsWith("{") ? reply.body : "{}").optString("detail", why);
                    }
                } catch (Exception ignored) {
                    // why
                }
                final JSONObject found = data;
                final String problem = why;
                a.runOnUiThread(new Runnable() {
                    public void run() {
                        if (a.isDestroyed()) {
                            return;
                        }
                        if (found == null) {
                            say.finished(problem);
                            return;
                        }
                        LinearLayout box = Ui.column(a);
                        int pad = Ui.dp(a, 16);
                        box.setPadding(pad, Ui.dp(a, 8), pad, pad);
                        JSONArray research = found.optJSONArray("research");
                        for (int i = 0; research != null && i < research.length(); i++) {
                            JSONObject task = research.optJSONObject(i);
                            JSONObject r = task.optJSONObject("research");
                            box.addView(Ui.text(a, "Исследование: " + task.optString("title") + " — "
                                    + (r == null ? "" : r.optString("stage_title") + ", изучено " + r.optInt("read")),
                                    14, Palette.TEXT, false), Ui.spaced(a, -1, 6));
                        }
                        JSONArray items = found.optJSONArray("materials");
                        if (items == null || items.length() == 0) {
                            box.addView(Ui.text(a, "Пока ничего нет. Попросите: «сделай презентацию о…».", 14,
                                    Palette.MUTED, false));
                        } else {
                            box.addView(cards(a, api, items, saver, say));
                        }
                        ScrollView scroll = new ScrollView(a);
                        scroll.addView(box);
                        new AlertDialog.Builder(a).setTitle("Материалы").setView(scroll)
                                .setPositiveButton("Закрыть", null).show();
                    }
                });
            }
        }.start();
    }

    interface Started {
        void started(String chat);
    }

    /** «Глубокое исследование»: тема, глубина, что сделать по итогам. Задача идёт на ПК в фоне. */
    static void research(final Activity a, final Api api, final String chat, final Started started,
                         final Transfers.Done say) {
        LinearLayout box = Ui.column(a);
        int pad = Ui.dp(a, 20);
        box.setPadding(pad, Ui.dp(a, 8), pad, 0);
        final EditText topic = new EditText(a);
        Ui.field(topic);
        topic.setHint("Тема или вопрос");
        topic.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_CAP_SENTENCES
                | InputType.TYPE_TEXT_FLAG_MULTI_LINE);
        box.addView(topic, new LinearLayout.LayoutParams(-1, -2));
        final RadioGroup depth = choices(a, box, "Глубина", new String[][] {{"quick", "Быстрое: до 8 источников"},
                {"detailed", "Подробное: до 25"}, {"deep", "Глубокое: до 50"}}, 1);
        final RadioGroup output = choices(a, box, "По итогам", new String[][] {{"", "Отчёт в чате"},
                {"docx", "Word"}, {"pdf", "PDF"}, {"pptx", "Презентация"}}, 0);
        box.addView(Ui.text(a, "Исследование идёт на компьютере в фоне; ход и «Отменить» — в карточке в чате.", 13,
                Palette.MUTED, false), Ui.spaced(a, -1, 8));
        ScrollView scroll = new ScrollView(a);
        scroll.addView(box);
        new AlertDialog.Builder(a).setTitle("Глубокое исследование").setView(scroll)
                .setNegativeButton("Отмена", null)
                .setPositiveButton("Начать", new android.content.DialogInterface.OnClickListener() {
                    public void onClick(android.content.DialogInterface d, int which) {
                        String text = topic.getText().toString().trim();
                        if (text.isEmpty()) {
                            say.finished("Нужна тема исследования.");
                            return;
                        }
                        String json;
                        try {
                            json = new JSONObject().put("topic", text).put("depth", picked(depth))
                                    .put("output", picked(output)).put("session_id", chat).toString();
                        } catch (Exception e) {
                            return;
                        }
                        call(a, api, "/api/research", json, new Result() {
                            public void done(JSONObject reply) {
                                say.finished("Начал исследование. Готовый отчёт появится в чате.");
                                started.started(reply.optString("chat"));
                            }
                        }, say);
                    }
                }).show();
    }

    private static RadioGroup choices(Activity a, LinearLayout box, String title, String[][] values, int chosen) {
        box.addView(Ui.text(a, title, 13, Palette.MUTED, false), Ui.spaced(a, -1, 10));
        RadioGroup group = new RadioGroup(a);
        for (int i = 0; i < values.length; i++) {
            RadioButton choice = new RadioButton(a);
            choice.setId(View.generateViewId());
            choice.setTag(values[i][0]);
            choice.setText(values[i][1]);
            choice.setTextColor(Palette.TEXT);
            choice.setButtonTintList(ColorStateList.valueOf(Palette.ACCENT));
            group.addView(choice);
            choice.setChecked(i == chosen);
        }
        box.addView(group);
        return group;
    }

    private static String picked(RadioGroup group) {
        View chosen = group.findViewById(group.getCheckedRadioButtonId());
        return chosen == null ? "" : String.valueOf(chosen.getTag());
    }
}
