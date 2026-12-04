package app.jarvis.remote;

import android.app.Activity;
import android.content.SharedPreferences;
import android.content.res.ColorStateList;
import android.os.Bundle;
import android.text.InputType;
import android.view.View;
import android.widget.CompoundButton;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.RadioButton;
import android.widget.RadioGroup;
import android.widget.ScrollView;
import android.widget.Switch;
import android.widget.TextView;

import org.json.JSONObject;

import java.util.Iterator;

/** Подключение к ПК и тумблеры разрешений (хранятся и проверяются на самом ПК). */
public class SettingsActivity extends Activity {
    private SharedPreferences prefs;
    private LinearLayout rights;
    private LinearLayout liveLimits;
    private TextView info;
    private boolean applying;

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        prefs = getSharedPreferences("settings", MODE_PRIVATE);
        LinearLayout page = Ui.column(this);
        page.setPadding(dp(Ui.SIDE), 0, dp(Ui.SIDE), dp(24));
        page.addView(header());

        LinearLayout form = section(page, "Мой компьютер");
        final EditText key = field(form, "API_ACCESS_KEY с компьютера", "key",
                InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_PASSWORD);
        final EditText gist = field(form, "ID gist (адрес обновляется сам)", "gist",
                InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS);
        final EditText url = field(form, "Адрес https://... (если без gist)", "url",
                InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        final EditText wake = field(form, "Адрес:порт для включения не из дома (необязательно)", "wakeHost",
                InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);

        TextView save = Ui.pill(this, "Сохранить и проверить", true, new View.OnClickListener() {
            public void onClick(View v) {
                String address = url.getText().toString().trim();
                if (!address.isEmpty() && !address.contains("://")) {
                    address = "https://" + address;
                }
                if (address.startsWith("http://")) {
                    info.setText("Нужен адрес https:// (туннель).");
                    return;
                }
                String outside = wake.getText().toString().trim();
                if (!outside.isEmpty() && !outside.matches("[A-Za-z0-9.-]+(:[0-9]{1,5})?")) {
                    info.setText("Адрес для включения: имя или IP и порт, например home.example.com:9");
                    return;
                }
                String id = gist.getText().toString().trim();
                String secret = key.getText().toString().trim();
                SharedPreferences.Editor edit = prefs.edit().putString("url", address)
                        .putString("gist", id).putString("key", secret).putString("wakeHost", outside);
                if (!id.equals(prefs.getString("gist", "")) || !secret.equals(prefs.getString("key", ""))) {
                    edit.remove("stamp");
                }
                edit.apply();
                load(url);
            }
        });
        form.addView(save, Ui.spaced(this, -1, 16));

        Switch voice = toggle("Озвучивать ответы на телефоне");
        voice.setChecked(prefs.getBoolean("speak", true));
        voice.setOnCheckedChangeListener(new CompoundButton.OnCheckedChangeListener() {
            public void onCheckedChanged(CompoundButton view, boolean on) {
                prefs.edit().putBoolean("speak", on).apply();
            }
        });
        Switch barge = toggle("Прерывание: замолкать, если заговорили во время ответа");
        barge.setChecked(prefs.getBoolean("bargeIn", true));
        barge.setOnCheckedChangeListener(new CompoundButton.OnCheckedChangeListener() {
            public void onCheckedChanged(CompoundButton view, boolean on) {
                prefs.edit().putBoolean("bargeIn", on).apply();
            }
        });
        LinearLayout phone = section(page, "Телефон");
        phone.addView(voice);
        phone.addView(barge);

        LinearLayout live = section(page, "JARVIS Live");
        liveLimits = Ui.column(this);
        live.addView(liveLimits, Ui.spaced(this, -1, 6));

        LinearLayout access = section(page, "Разрешения на ПК");
        rights = Ui.column(this);
        access.addView(rights);
        info = Ui.text(this, "", 14, Palette.MUTED, false);
        info.setTextIsSelectable(true);
        info.setPadding(0, dp(8), 0, 0);
        access.addView(info);

        LinearLayout services = section(page, "Интеграции");
        services.addView(Ui.text(this, "Gmail, Календарь, Диск, Документы, GitHub и MCP: состояние, возможности, "
                + "отключение. Подключают их только в окне на самом компьютере.", 14, Palette.MUTED, false),
                Ui.spaced(this, -1, 6));
        services.addView(Ui.pill(this, "Открыть интеграции", false, new View.OnClickListener() {
            public void onClick(View v) {
                startActivity(new android.content.Intent(SettingsActivity.this, IntegrationsActivity.class));
            }
        }), Ui.spaced(this, -1, 12));

        ScrollView scroll = new ScrollView(this);
        Backdrop.apply(this);
        scroll.addView(page);
        setContentView(scroll);
        load(url);
    }

    private void load(final EditText url) {
        rights.removeAllViews();
        if (prefs.getString("key", "").isEmpty()) {
            info.setText("Введите ключ и ID gist (или адрес), затем нажмите «Сохранить».");
            return;
        }
        info.setText("Подключаюсь...");
        new Thread() {
            public void run() {
                String problem = Address.refresh(prefs, true);
                JSONObject data = null;
                try {
                    Api.Reply reply = api().send("GET", "/api/state", null);
                    if (reply.status == 200) {
                        data = new JSONObject(reply.body);
                    } else if (reply.status == 401) {
                        problem = "Неверный API Key.";
                    } else {
                        problem = problem + "\nСервер ответил " + reply.status + ".";
                    }
                } catch (Exception e) {
                    problem = problem + "\nНет связи с компьютером: " + e.getMessage();
                }
                final JSONObject result = data;
                final String text = problem.trim();
                runOnUiThread(new Runnable() {
                    public void run() {
                        if (isDestroyed()) {
                            return;
                        }
                        url.setText(prefs.getString("url", ""));
                        if (result == null) {
                            info.setText("Разрешения недоступны, пока нет связи.\n" + text);
                        } else {
                            show(result);
                        }
                    }
                });
            }
        }.start();
    }

    private void show(JSONObject data) {
        rights.removeAllViews();
        LiveLimits.fill(this, api(), liveLimits); // пределы Live (server/LIVE.md)
        autonomy(data.optJSONObject("autonomy_levels"), data.optString("autonomy"));
        JSONObject titles = data.optJSONObject("permission_titles");
        JSONObject values = data.optJSONObject("permissions");
        for (Iterator<String> names = titles.keys(); names.hasNext();) {
            final String name = names.next();
            final Switch toggle = toggle(titles.optString(name));
            toggle.setChecked(values.optBoolean(name));
            toggle.setOnCheckedChangeListener(new CompoundButton.OnCheckedChangeListener() {
                public void onCheckedChanged(CompoundButton view, boolean on) {
                    if (!applying) {
                        change(name, on, toggle);
                    }
                }
            });
            rights.addView(toggle);
        }
        info.setText("Подключено.\n«Джарвис» на ПК: " + data.optString("jarvis")
                + (data.optBoolean("pc_control") ? "" : "\nУправление ПК выключено в .env на компьютере."));
    }

    /** Уровень автономности (server/AUTONOMY.md): сколько обычных действий выполняется без кнопки. */
    private void autonomy(JSONObject levels, String current) {
        if (levels == null) {
            return; // прежний сервер
        }
        rights.addView(Ui.text(this, "Самостоятельность", 15, Palette.TEXT, true));
        RadioGroup group = new RadioGroup(this);
        for (Iterator<String> keys = levels.keys(); keys.hasNext();) {
            final String key = keys.next();
            RadioButton choice = new RadioButton(this);
            choice.setId(View.generateViewId());
            choice.setText(levels.optString(key));
            choice.setTextColor(Palette.TEXT);
            choice.setButtonTintList(ColorStateList.valueOf(Palette.ACCENT));
            choice.setMinHeight(Ui.dp(this, Ui.ICON));
            group.addView(choice);
            choice.setChecked(key.equals(current));
            choice.setOnClickListener(new View.OnClickListener() {
                public void onClick(View v) {
                    setAutonomy(key);
                }
            });
        }
        rights.addView(group);
        rights.addView(Ui.text(this, "Удаление, перезапись, отправка писем и ввод текста — всегда кнопкой.", 13,
                Palette.FAINT, false));
    }

    private void setAutonomy(final String level) {
        new Thread() {
            public void run() {
                String why = "Не удалось изменить уровень: нет связи с ПК.";
                try {
                    if (api().send("PUT", "/api/autonomy", new JSONObject().put("level", level).toString()).status
                            == 200) {
                        why = "";
                    }
                } catch (Exception ignored) {
                    // ниже — сообщение
                }
                final String problem = why;
                runOnUiThread(new Runnable() {
                    public void run() {
                        if (!problem.isEmpty()) {
                            info.setText(problem);
                        }
                    }
                });
            }
        }.start();
    }

    private void change(final String name, final boolean on, final Switch toggle) {
        toggle.setEnabled(false);
        new Thread() {
            public void run() {
                boolean done = false;
                String why = "Не удалось изменить разрешение: нет связи с ПК.";
                try {
                    Api.Reply reply = api().send("PUT", "/api/permissions",
                            new JSONObject().put(name, on).toString());
                    done = reply.status == 200;
                    if (reply.status == 400) { // отказ сервера: например, экран включается только на самом ПК
                        why = new JSONObject(reply.body).optString("detail", why);
                    }
                } catch (Exception ignored) {
                    // ниже вернём тумблер назад
                }
                final boolean ok = done;
                final String problem = why;
                runOnUiThread(new Runnable() {
                    public void run() {
                        toggle.setEnabled(true);
                        if (!ok) {
                            applying = true;
                            toggle.setChecked(!on);
                            applying = false;
                            info.setText(problem);
                        }
                    }
                });
            }
        }.start();
    }

    private Api api() {
        return new Api(prefs.getString("url", ""), prefs.getString("key", ""));
    }

    private EditText field(LinearLayout form, String hint, String name, int type) {
        TextView label = Ui.text(this, hint, 13, Palette.MUTED, false);
        label.setPadding(0, dp(12), 0, dp(6));
        form.addView(label);
        EditText edit = new EditText(this);
        edit.setInputType(type);
        edit.setSingleLine(true);
        edit.setText(prefs.getString(name, ""));
        Ui.field(edit);
        form.addView(edit, new LinearLayout.LayoutParams(-1, -2));
        return edit;
    }

    private View header() {
        return Ui.header(this, "Настройки", "", Ui.iconButton(this, Icons.BACK, Palette.TEXT, "Назад",
                new View.OnClickListener() {
                    public void onClick(View v) {
                        finish();
                    }
                }));
    }

    /** Карточка с заголовком; возвращает её, чтобы добавить содержимое. */
    private LinearLayout section(LinearLayout page, String title) {
        LinearLayout card = Ui.card(this);
        card.addView(Ui.heading(this, title, 17, 600));
        page.addView(card, Ui.spaced(this, -1, Ui.GAP));
        return card;
    }

    private Switch toggle(String label) {
        Switch toggle = new Switch(this);
        toggle.setText(label);
        toggle.setTextSize(15);
        toggle.setTypeface(Fonts.plex(this, 400));
        toggle.setTextColor(Palette.TEXT);
        toggle.setPadding(0, dp(12), 0, dp(12));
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
        return Math.round(value * getResources().getDisplayMetrics().density);
    }
}
