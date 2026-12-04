package app.jarvis.remote;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.DialogInterface;
import android.view.View;
import android.widget.LinearLayout;

import org.json.JSONArray;
import org.json.JSONObject;

/**
 * Пределы JARVIS Live в настройках (server/LIVE.md): в день, одна сессия, тишина. Выбор — только из значений сервера;
 * предел расходов администратора (.env) отсюда не меняется. Длинные сессии — с предупреждением о расходе.
 */
final class LiveLimits {
    private static final String[][] ROWS = {{"max_daily_minutes", "В день"}, {"max_session_minutes", "Одна сессия"},
            {"idle_timeout_seconds", "Завершать при тишине"}};

    private LiveLimits() {
    }

    static String title(String key, int value) {
        if (key.equals("idle_timeout_seconds")) {
            return value / 60 + " мин";
        }
        if (value == 0) {
            return key.equals("max_daily_minutes") ? "без внутреннего ограничения" : "длинная (с переподключением)";
        }
        return value < 60 ? value + " мин" : value % 60 == 0 ? value / 60 + " ч" : value + " мин";
    }

    /** Загружает настройки и рисует строки в box. */
    static void fill(final Activity a, final Api api, final LinearLayout box) {
        new Thread() {
            public void run() {
                JSONObject data = null;
                try {
                    Api.Reply reply = api.send("GET", "/api/live/settings", null);
                    if (reply.status == 200) {
                        data = new JSONObject(reply.body);
                    }
                } catch (Exception ignored) {
                    // ниже — пояснение
                }
                final JSONObject found = data;
                a.runOnUiThread(new Runnable() {
                    public void run() {
                        if (!a.isDestroyed()) {
                            show(a, api, box, found);
                        }
                    }
                });
            }
        }.start();
    }

    private static void show(final Activity a, final Api api, final LinearLayout box, final JSONObject data) {
        box.removeAllViews();
        if (data == null || data.optJSONObject("choices") == null) {
            box.addView(Ui.text(a, data == null ? "Пределы Live недоступны, пока нет связи." :
                    "Обновите сервер, чтобы менять пределы Live.", 14, Palette.MUTED, false));
            return;
        }
        for (final String[] row : ROWS) {
            final JSONArray values = data.optJSONObject("choices").optJSONArray(row[0]);
            if (values == null) {
                continue;
            }
            final int current = data.optInt(row[0]);
            box.addView(Ui.pill(a, row[1] + ": " + title(row[0], current), false, new View.OnClickListener() {
                public void onClick(View v) {
                    String[] labels = new String[values.length()];
                    int chosen = 0;
                    for (int i = 0; i < values.length(); i++) {
                        labels[i] = title(row[0], values.optInt(i));
                        if (values.optInt(i) == current) {
                            chosen = i;
                        }
                    }
                    new AlertDialog.Builder(a).setTitle(row[1]).setSingleChoiceItems(labels, chosen,
                            new DialogInterface.OnClickListener() {
                                public void onClick(DialogInterface d, int which) {
                                    d.dismiss();
                                    save(a, api, box, row[0], values.optInt(which));
                                }
                            }).setNegativeButton("Отмена", null).show();
                }
            }), Ui.spaced(a, -1, 8));
        }
        String cap = data.optInt("spend_cap_minutes") > 0 ? "Предел расходов администратора: "
                + title("max_daily_minutes", data.optInt("spend_cap_minutes")) + " в день. " : "";
        box.addView(Ui.text(a, cap + "Соединение Gemini Live длится около 10 минут и продлевается само; закрытая вами "
                + "сессия сама не возобновляется.", 13, Palette.MUTED, false), Ui.spaced(a, -1, 8));
        if (!data.optString("cost_note").isEmpty()) {
            box.addView(Ui.text(a, data.optString("cost_note"), 13, Palette.FAINT, false), Ui.spaced(a, -1, 6));
        }
    }

    private static void save(final Activity a, final Api api, final LinearLayout box, final String key,
                             final int value) {
        new Thread() {
            public void run() {
                JSONObject data = null;
                try {
                    Api.Reply reply = api.send("PATCH", "/api/live/settings",
                            new JSONObject().put(key, value).toString());
                    if (reply.status == 200) {
                        data = new JSONObject(reply.body);
                    }
                } catch (Exception ignored) {
                    // покажем прежнее
                }
                final JSONObject found = data;
                a.runOnUiThread(new Runnable() {
                    public void run() {
                        if (a.isDestroyed()) {
                            return;
                        }
                        if (found == null) {
                            fill(a, api, box);
                        } else {
                            show(a, api, box, found);
                        }
                    }
                });
            }
        }.start();
    }
}
