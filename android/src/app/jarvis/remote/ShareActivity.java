package app.jarvis.remote;

import android.app.Activity;
import android.content.Intent;
import android.content.SharedPreferences;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.os.Bundle;
import android.view.View;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

import org.json.JSONObject;

import java.util.ArrayList;
import java.util.List;
import java.util.UUID;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * «Поделиться» → Джарвис. Присланный текст — чужой: он уходит только на /api/share и никогда на /api/chat,
 * в поле ввода чата не попадает, и без нажатия кнопки с ним ничего не происходит.
 */
public class ShareActivity extends Activity {
    private static final int MAX_CHARS = 20000; // как на сервере
    private static final int PREVIEW_CHARS = 600;
    private static final Pattern LINK = Pattern.compile("https?://[^\\s<>\"«»]+", Pattern.CASE_INSENSITIVE);

    private SharedPreferences prefs;
    private String shared = "";
    private TextView result;
    private final List<View> buttons = new ArrayList<View>();

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        prefs = getSharedPreferences("settings", MODE_PRIVATE);
        getWindow().setStatusBarColor(Palette.BG_TOP);
        getWindow().setNavigationBarColor(Palette.NAV);
        Intent intent = getIntent();
        CharSequence extra = Intent.ACTION_SEND.equals(intent.getAction())
                ? intent.getCharSequenceExtra(Intent.EXTRA_TEXT) : null;
        shared = extra == null ? "" : extra.toString().trim();

        LinearLayout box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        box.setPadding(dp(18), dp(18), dp(18), dp(24));
        box.setFilterTouchesWhenObscured(true); // чужое окно поверх не должно подсунуть нажатие
        box.addView(text("Поделиться с Джарвисом", 22, Palette.TEXT, true));
        if (shared.isEmpty()) {
            box.addView(text("Принять можно только текст или ссылку.", 15, Palette.MUTED, false), spaced(12));
        } else {
            TextView preview = text(shared.length() > PREVIEW_CHARS
                    ? shared.substring(0, PREVIEW_CHARS) + "…" : shared, 14, Palette.MUTED, false);
            preview.setPadding(dp(14), dp(12), dp(14), dp(12));
            preview.setBackground(card(Palette.CARD));
            box.addView(preview, spaced(14));
            if (shared.length() > MAX_CHARS) {
                box.addView(text("Слишком длинный текст: максимум " + MAX_CHARS + " символов.", 15,
                        Palette.RED, false), spaced(12));
            } else if (prefs.getString("key", "").isEmpty()) {
                box.addView(text("Сначала настройте подключение к компьютеру.", 15, Palette.TEXT, false),
                        spaced(12));
                box.addView(button("Настройки", new View.OnClickListener() {
                    public void onClick(View v) {
                        startActivity(new Intent(ShareActivity.this, SettingsActivity.class));
                        finish();
                    }
                }), spaced(10));
            } else {
                actions(box);
            }
        }
        result = text("", 15, Palette.TEXT, false);
        result.setTextIsSelectable(true);
        result.setVisibility(View.GONE);
        result.setPadding(dp(14), dp(12), dp(14), dp(12));
        result.setBackground(card(Palette.BOT_BUBBLE));
        box.addView(result, spaced(16));
        box.addView(button("Закрыть", new View.OnClickListener() {
            public void onClick(View v) {
                finish();
            }
        }), spaced(16));
        ScrollView scroll = new ScrollView(this);
        scroll.setBackgroundColor(Palette.BG);
        scroll.addView(box);
        setContentView(scroll);
    }

    private void actions(LinearLayout box) {
        box.addView(action("Пересказать", "summarize", shared), spaced(14));
        box.addView(action("Перевести", "translate", shared), spaced(10));
        box.addView(action("Сохранить в заметки", "note", shared), spaced(10));
        String link = firstLink(shared);
        if (!link.isEmpty()) {
            box.addView(action("Открыть на ПК", "open", link), spaced(10));
            // Открывается ровно этот адрес, поэтому он виден целиком.
            box.addView(text("Откроется: " + link, 13, Palette.MUTED, false), spaced(6));
        }
    }

    private static String firstLink(String value) {
        Matcher found = LINK.matcher(value);
        if (!found.find()) {
            return "";
        }
        String url = trimEnd(found.group());
        // Скобка вокруг ссылки, а не часть адреса.
        while (url.endsWith(")") && count(url, ')') > count(url, '(')) {
            url = trimEnd(url.substring(0, url.length() - 1));
        }
        return url;
    }

    private static String trimEnd(String url) {
        return url.replaceAll("[.,;:!?']+$", "");
    }

    private static int count(String value, char wanted) {
        int total = 0;
        for (int i = 0; i < value.length(); i++) {
            total += value.charAt(i) == wanted ? 1 : 0;
        }
        return total;
    }

    private View action(String label, final String name, final String value) {
        View view = button(label, new View.OnClickListener() {
            public void onClick(View v) {
                send(name, value);
            }
        });
        buttons.add(view);
        return view;
    }

    private void send(final String action, final String value) {
        enable(false);
        show("Отправляю на компьютер…", Palette.BOT_BUBBLE);
        // Результат пересказа и перевода сервер допишет в текущий чат.
        String saved = prefs.getString("session", "");
        if (saved.isEmpty()) {
            saved = UUID.randomUUID().toString().replace("-", "");
            prefs.edit().putString("session", saved).apply();
        }
        final String session = saved;
        new Thread() {
            public void run() {
                String reply = "";
                String problem = "";
                try {
                    Address.refresh(prefs, true); // приложение могло быть закрыто, а адрес туннеля — смениться
                    Api api = new Api(prefs.getString("url", ""), prefs.getString("key", ""));
                    String json = new JSONObject().put("action", action).put("text", value)
                            .put("session_id", session).toString();
                    Api.Reply answer = api.send("POST", "/api/share", json);
                    JSONObject data = answer.body.startsWith("{") ? new JSONObject(answer.body) : new JSONObject();
                    if (answer.status == 200) {
                        reply = data.optString("reply_text");
                    } else if (answer.status == 404 || answer.status == 405) {
                        // Прежний сервер такого адреса не знает. Слать текст в чат вместо этого нельзя.
                        problem = "Ассистент на компьютере старой версии: принимать «Поделиться» он не умеет.";
                    } else if (answer.status == 401) {
                        problem = "Неверный API Key. Проверьте настройки.";
                    } else {
                        problem = data.optString("detail", "Ошибка сервера " + answer.status + ".");
                    }
                } catch (Exception e) {
                    problem = "Нет ответа от компьютера. Если запрос успел дойти, он мог выполниться. ("
                            + e.getMessage() + ")";
                }
                final String done = reply;
                final String failed = problem;
                runOnUiThread(new Runnable() {
                    public void run() {
                        if (isDestroyed()) {
                            return;
                        }
                        enable(true);
                        show(failed.isEmpty() ? Markup.render(done, 0) : failed,
                                failed.isEmpty() ? Palette.BOT_BUBBLE : Palette.ERROR_BUBBLE);
                    }
                });
            }
        }.start();
    }

    private void show(CharSequence value, int color) {
        result.setText(value);
        result.setBackground(card(color));
        result.setVisibility(View.VISIBLE);
    }

    private void enable(boolean on) {
        for (View view : buttons) {
            view.setEnabled(on);
            view.setAlpha(on ? 1f : 0.45f);
        }
    }

    private TextView button(String label, View.OnClickListener listener) {
        TextView view = text(label, 15, Palette.TEXT, true);
        view.setGravity(android.view.Gravity.CENTER);
        view.setPadding(dp(16), dp(13), dp(16), dp(13));
        GradientDrawable shape = card(Palette.CARD_HI);
        shape.setStroke(dp(1), Palette.STROKE);
        view.setBackground(shape);
        view.setOnClickListener(listener);
        return view;
    }

    private TextView text(String value, float sp, int color, boolean bold) {
        TextView view = new TextView(this);
        view.setText(value);
        view.setTextSize(sp);
        view.setTextColor(color);
        if (bold) {
            view.setTypeface(Typeface.DEFAULT_BOLD);
        }
        return view;
    }

    private GradientDrawable card(int color) {
        GradientDrawable shape = new GradientDrawable();
        shape.setColor(color);
        shape.setCornerRadius(dp(16));
        return shape;
    }

    private LinearLayout.LayoutParams spaced(int top) {
        LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(-1, -2);
        params.topMargin = dp(top);
        return params;
    }

    private int dp(int value) {
        return Math.round(value * getResources().getDisplayMetrics().density);
    }
}
