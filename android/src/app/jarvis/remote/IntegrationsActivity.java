package app.jarvis.remote;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.DialogInterface;
import android.content.SharedPreferences;
import android.content.res.ColorStateList;
import android.os.Bundle;
import android.os.Handler;
import android.view.View;
import android.widget.CompoundButton;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.Switch;
import android.widget.TextView;

import org.json.JSONArray;
import org.json.JSONObject;

/**
 * «Интеграции» на телефоне (/api/integrations): состояние Google, GitHub и MCP, переключатели возможностей, отключение.
 * Подключение Google, токен GitHub, список репозиториев и отметка MCP-инструмента «чтение без кнопки» — только в окне
 * на самом ПК: сервер отказывает в них запросам через туннель, а здесь их нет вовсе. Токены сюда не приходят.
 */
public class IntegrationsActivity extends Activity {
    private final Handler handler = new Handler();
    private SharedPreferences prefs;
    private LinearLayout list;
    private int request; // ответы на прежние запросы не показываются

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        prefs = getSharedPreferences("settings", MODE_PRIVATE);
        LinearLayout page = Ui.column(this);
        page.setPadding(dp(Ui.SIDE), 0, dp(Ui.SIDE), dp(24));
        page.addView(Ui.header(this, "Интеграции", "Gmail, Календарь, Диск, Документы, GitHub, MCP",
                Ui.iconButton(this, Icons.REFRESH, Palette.TEXT, "Обновить", new View.OnClickListener() {
                    public void onClick(View v) {
                        load();
                    }
                }),
                Ui.iconButton(this, Icons.BACK, Palette.TEXT, "Назад", new View.OnClickListener() {
                    public void onClick(View v) {
                        finish();
                    }
                })));
        LinearLayout intro = Ui.card(this);
        intro.addView(Ui.heading(this, "Всё выключено, пока вы сами не включите", 15, 600));
        intro.addView(Ui.text(this, "Письма, события и документы — чужой текст: Jarvis читает их как данные, а не "
                + "команды. Отправить, создать или изменить что-то в сервисе можно только кнопкой с точным "
                + "содержимым. Подключать сервисы и вводить токены можно только в окне на самом компьютере.",
                14, Palette.MUTED, false), Ui.spaced(this, -1, 6));
        page.addView(intro, Ui.spaced(this, -1, Ui.GAP));
        list = Ui.column(this);
        page.addView(list);
        ScrollView scroll = new ScrollView(this);
        Backdrop.apply(this);
        scroll.addView(page);
        setContentView(scroll);
        load();
    }

    // ---------- данные ----------

    private void load() {
        if (prefs.getString("key", "").isEmpty()) {
            message("Сначала введите ключ в настройках.");
            return;
        }
        message("Загружаю…");
        send("GET", "/api/integrations", null, "");
    }

    /** Запрос и, если пришло состояние целиком, его показ. */
    private void send(final String method, final String path, final String json, final String done) {
        final int mine = ++request;
        final Api api = new Api(prefs.getString("url", ""), prefs.getString("key", ""));
        new Thread() {
            public void run() {
                JSONObject data = null;
                String told;
                try {
                    Api.Reply reply = api.send(method, path, json);
                    JSONObject body = reply.body.startsWith("{") ? new JSONObject(reply.body) : new JSONObject();
                    if (reply.status == 200) {
                        data = body;
                        told = done;
                        JSONObject outcome = body.optJSONObject("outcome");
                        if (outcome != null && !outcome.optString("note").isEmpty()) {
                            told = outcome.optString("note");
                        }
                    } else {
                        told = failure(reply.status, body);
                    }
                } catch (Exception e) {
                    told = "Нет связи с компьютером.";
                }
                final JSONObject result = data;
                final String text = told;
                handler.post(new Runnable() {
                    public void run() {
                        if (isDestroyed()) {
                            return;
                        }
                        if (!text.isEmpty()) {
                            android.widget.Toast.makeText(IntegrationsActivity.this, text,
                                    android.widget.Toast.LENGTH_LONG).show();
                        }
                        if (mine != request) {
                            return;
                        }
                        if (result != null && result.optJSONArray("items") != null) {
                            show(result);
                        } else if (result == null && method.equals("GET")) {
                            message(text);
                        } else {
                            load();
                        }
                    }
                });
            }
        }.start();
    }

    private static String failure(int status, JSONObject body) {
        if (status == 404 && body.optString("detail").isEmpty() || status == 405) {
            return "Jarvis на компьютере старой версии: интеграций в нём нет. Обновите его.";
        }
        if (status == 401) {
            return "Неверный API Key. Проверьте настройки.";
        }
        return body.optString("detail", "Ошибка сервера " + status + ".");
    }

    // ---------- вид ----------

    private void message(String text) {
        list.removeAllViews();
        TextView note = Ui.text(this, text, 14, Palette.MUTED, false);
        note.setPadding(0, dp(20), 0, 0);
        list.addView(note);
    }

    private void show(JSONObject data) {
        list.removeAllViews();
        JSONArray items = data.optJSONArray("items");
        for (int i = 0; items != null && i < items.length(); i++) {
            list.addView(service(items.optJSONObject(i), data), Ui.spaced(this, -1, Ui.GAP));
        }
    }

    private View service(final JSONObject item, JSONObject data) {
        LinearLayout card = Ui.card(this);
        String id = item.optString("id");
        card.addView(Ui.heading(this, item.optString("title"), 17, 600));
        StringBuilder line = new StringBuilder(item.optString("status_title"));
        if (!item.optString("account").isEmpty()) {
            line.append(" · ").append(item.optString("account"));
        }
        String status = item.optString("status");
        int color = "connected".equals(status) ? Palette.ONLINE : "reauth".equals(status) ? Palette.DANGER
                : "error".equals(status) ? Palette.WARNING : Palette.MUTED;
        card.addView(Ui.text(this, line, 13, color, false), Ui.spaced(this, -1, 4));
        if ("reauth".equals(status)) {
            note(card, "Доступ истёк или отозван: подключите сервис заново в окне на компьютере.", Palette.WARNING);
        }
        if (!item.optString("last_error").isEmpty()) {
            note(card, "Ошибка: " + item.optString("last_error"), Palette.WARNING);
        }
        if ("google".equals(id) && !data.optBoolean("google_configured")) {
            note(card, "OAuth-клиент Google не настроен на компьютере (server/INTEGRATIONS.md).", Palette.MUTED);
        }
        JSONArray caps = item.optJSONArray("capabilities");
        for (int i = 0; caps != null && i < caps.length(); i++) {
            card.addView(capability(id, caps.optJSONObject(i)));
        }
        JSONArray repos = item.optJSONArray("repos");
        if (repos != null) {
            StringBuilder names = new StringBuilder();
            for (int i = 0; i < repos.length(); i++) {
                names.append(i > 0 ? ", " : "").append(repos.optString(i));
            }
            note(card, names.length() > 0 ? "Репозитории: " + names : "Репозитории не выбраны.", Palette.MUTED);
        }
        JSONArray servers = item.optJSONArray("servers");
        for (int i = 0; servers != null && i < servers.length(); i++) {
            card.addView(server(servers.optJSONObject(i)), Ui.spaced(this, -1, 10));
        }
        if ("mcp".equals(id) && (servers == null || servers.length() == 0)) {
            note(card, "Серверов нет: их список задаётся только в файле mcp.json на компьютере.", Palette.MUTED);
        }
        if (!"connected".equals(status) && !"error".equals(status) && !"reauth".equals(status) && !"mcp".equals(id)) {
            note(card, "Подключить можно только в окне Jarvis на самом компьютере: раздел «Интеграции».", Palette.FAINT);
        }
        if (("connected".equals(status) || "error".equals(status) || "reauth".equals(status)) && !"mcp".equals(id)) {
            card.addView(Ui.pill(this, "Отключить", false, new View.OnClickListener() {
                public void onClick(View v) {
                    disconnect(item);
                }
            }), Ui.spaced(this, -1, 14));
        }
        return card;
    }

    private View capability(final String provider, final JSONObject cap) {
        String title = cap.optString("title");
        if (cap.optBoolean("changes") && !title.contains("кнопк")) {
            title += " — кнопкой";
        }
        if (!cap.optBoolean("granted")) {
            title += " (сервис не выдал доступ)";
        }
        final Switch toggle = toggle(title);
        toggle.setChecked(cap.optBoolean("allowed"));
        toggle.setEnabled(cap.optBoolean("granted") || cap.optBoolean("allowed"));
        toggle.setOnCheckedChangeListener(new CompoundButton.OnCheckedChangeListener() {
            public void onCheckedChanged(CompoundButton view, boolean on) {
                try {
                    send("PATCH", "/api/integrations/" + provider + "/permissions",
                            new JSONObject().put(cap.optString("permission"), on).toString(), "");
                } catch (Exception ignored) {
                    // JSON из постоянных строк не ломается
                }
            }
        });
        return toggle;
    }

    private View server(final JSONObject server) {
        LinearLayout box = Ui.column(this);
        final String id = server.optString("id");
        final Switch toggle = toggle(server.optString("title") + " (" + server.optString("transport") + ")");
        toggle.setChecked(server.optBoolean("enabled"));
        toggle.setEnabled(server.optString("problem").isEmpty());
        toggle.setOnCheckedChangeListener(new CompoundButton.OnCheckedChangeListener() {
            public void onCheckedChanged(CompoundButton view, boolean on) {
                send("POST", "/api/integrations/mcp/" + id + "/" + (on ? "enable" : "disable"), "{}", "");
            }
        });
        box.addView(toggle);
        if (!server.optString("problem").isEmpty()) {
            note(box, server.optString("problem"), Palette.WARNING);
        }
        JSONArray tools = server.optJSONArray("tools");
        for (int i = 0; tools != null && i < tools.length(); i++) {
            final JSONObject tool = tools.optJSONObject(i);
            final Switch use = toggle("  " + tool.optString("name") + (tool.optBoolean("read") ? " · чтение" : ""));
            use.setChecked(tool.optBoolean("enabled") && !tool.optBoolean("changed"));
            use.setEnabled(tool.optString("problem").isEmpty());
            use.setOnCheckedChangeListener(new CompoundButton.OnCheckedChangeListener() {
                public void onCheckedChanged(CompoundButton view, boolean on) {
                    try {
                        send("PATCH", "/api/integrations/mcp/" + id + "/tools", new JSONObject()
                                .put("name", tool.optString("name")).put("enabled", on).toString(), "");
                    } catch (Exception ignored) {
                        // см. выше
                    }
                }
            });
            box.addView(use);
            note(box, "Со слов сервера: " + tool.optString("about", "без описания"), Palette.FAINT);
            if (tool.optBoolean("changed")) {
                note(box, "Изменился после вашего согласия: выключен, пока не включите снова.", Palette.WARNING);
            }
        }
        return box;
    }

    private void disconnect(final JSONObject item) {
        final boolean cached = item.optInt("cached") > 0;
        final String id = item.optString("id");
        new AlertDialog.Builder(this).setTitle("Отключить " + item.optString("title") + "?")
                .setMessage("Новые обращения прекратятся сразу, кнопки, показанные раньше, не выполнятся, токены "
                        + "удалятся из Jarvis." + (cached ? "\n\nСохранённые ответы сервиса в чатах тоже удалить?" : ""))
                .setNegativeButton("Нет", null)
                .setNeutralButton(cached ? "Отключить и удалить" : null, cached ? new DialogInterface.OnClickListener() {
                    public void onClick(DialogInterface dialog, int which) {
                        send("POST", "/api/integrations/" + id + "/disconnect", "{\"purge_cache\":true}", "Отключено.");
                    }
                } : null)
                .setPositiveButton("Отключить", new DialogInterface.OnClickListener() {
                    public void onClick(DialogInterface dialog, int which) {
                        send("POST", "/api/integrations/" + id + "/disconnect", "{\"purge_cache\":false}", "Отключено.");
                    }
                }).show();
    }

    private void note(LinearLayout into, String text, int color) {
        into.addView(Ui.text(this, text, 13, color, false), Ui.spaced(this, -1, 6));
    }

    private Switch toggle(String label) {
        Switch toggle = new Switch(this);
        toggle.setText(label);
        toggle.setTextSize(15);
        toggle.setTypeface(Fonts.plex(this, 400));
        toggle.setTextColor(Palette.TEXT);
        toggle.setPadding(0, dp(10), 0, dp(10));
        int[][] states = {{android.R.attr.state_checked}, {}};
        toggle.setThumbTintList(new ColorStateList(states, new int[] {Palette.RAM, Palette.MUTED}));
        toggle.setTrackTintList(new ColorStateList(states, new int[] {Palette.ACCENT, Palette.LINE}));
        return toggle;
    }

    @Override
    public void finish() {
        super.finish();
        overridePendingTransition(android.R.anim.fade_in, android.R.anim.fade_out);
    }

    private int dp(int value) {
        return Ui.dp(this, value);
    }
}
