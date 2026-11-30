package app.jarvis.remote;

import android.app.Activity;
import android.content.SharedPreferences;
import android.graphics.Color;
import android.os.Bundle;
import android.text.InputType;
import android.view.View;
import android.widget.Button;
import android.widget.CompoundButton;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.Switch;
import android.widget.TextView;

import org.json.JSONObject;

import java.util.Iterator;

/** Подключение к ПК и тумблеры разрешений (хранятся и проверяются на самом ПК). */
public class SettingsActivity extends Activity {
    private SharedPreferences prefs;
    private LinearLayout rights;
    private TextView info;
    private boolean applying;

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        prefs = getSharedPreferences("settings", MODE_PRIVATE);
        LinearLayout form = new LinearLayout(this);
        form.setOrientation(LinearLayout.VERTICAL);
        form.setPadding(dp(20), dp(16), dp(20), dp(24));

        form.addView(title("Мой компьютер"));
        final EditText key = field(form, "API_ACCESS_KEY с компьютера", "key",
                InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_PASSWORD);
        final EditText gist = field(form, "ID gist (адрес обновляется сам)", "gist",
                InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS);
        final EditText url = field(form, "Адрес https://... (если без gist)", "url",
                InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        final EditText wake = field(form, "Адрес:порт для включения не из дома (необязательно)", "wakeHost",
                InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);

        Button save = new Button(this);
        save.setAllCaps(false);
        save.setText("Сохранить и проверить");
        save.setOnClickListener(new View.OnClickListener() {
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
        form.addView(save);

        Switch voice = new Switch(this);
        voice.setText("Озвучивать ответы на телефоне");
        voice.setPadding(0, dp(12), 0, dp(12));
        voice.setChecked(prefs.getBoolean("speak", true));
        voice.setOnCheckedChangeListener(new CompoundButton.OnCheckedChangeListener() {
            public void onCheckedChanged(CompoundButton view, boolean on) {
                prefs.edit().putBoolean("speak", on).apply();
            }
        });
        form.addView(voice);

        form.addView(title("Разрешения на ПК"));
        rights = new LinearLayout(this);
        rights.setOrientation(LinearLayout.VERTICAL);
        form.addView(rights);
        info = new TextView(this);
        info.setTextIsSelectable(true);
        info.setPadding(0, dp(12), 0, 0);
        form.addView(info);

        ScrollView scroll = new ScrollView(this);
        scroll.setBackgroundColor(Palette.BG);
        getWindow().setStatusBarColor(Palette.BG);
        getWindow().setNavigationBarColor(Palette.BG);
        scroll.addView(form);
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
        JSONObject titles = data.optJSONObject("permission_titles");
        JSONObject values = data.optJSONObject("permissions");
        for (Iterator<String> names = titles.keys(); names.hasNext();) {
            final String name = names.next();
            final Switch toggle = new Switch(this);
            toggle.setText(titles.optString(name));
            toggle.setPadding(0, dp(10), 0, dp(10));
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

    private void change(final String name, final boolean on, final Switch toggle) {
        toggle.setEnabled(false);
        new Thread() {
            public void run() {
                boolean done = false;
                try {
                    done = api().send("PUT", "/api/permissions",
                            new JSONObject().put(name, on).toString()).status == 200;
                } catch (Exception ignored) {
                    // ниже вернём тумблер назад
                }
                final boolean ok = done;
                runOnUiThread(new Runnable() {
                    public void run() {
                        toggle.setEnabled(true);
                        if (!ok) {
                            applying = true;
                            toggle.setChecked(!on);
                            applying = false;
                            info.setText("Не удалось изменить разрешение: нет связи с ПК.");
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
        TextView label = new TextView(this);
        label.setText(hint);
        label.setPadding(0, dp(8), 0, 0);
        form.addView(label);
        EditText edit = new EditText(this);
        edit.setInputType(type);
        edit.setSingleLine(true);
        edit.setText(prefs.getString(name, ""));
        form.addView(edit);
        return edit;
    }

    private TextView title(String text) {
        TextView view = new TextView(this);
        view.setText(text);
        view.setTextSize(20);
        view.setTextColor(Color.WHITE);
        view.setPadding(0, dp(8), 0, dp(4));
        return view;
    }

    private int dp(int value) {
        return Math.round(value * getResources().getDisplayMetrics().density);
    }
}
