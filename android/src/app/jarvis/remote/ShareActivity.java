package app.jarvis.remote;

import android.app.Activity;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.graphics.Bitmap;
import android.graphics.drawable.GradientDrawable;
import android.net.Uri;
import android.os.Bundle;
import android.view.View;
import android.widget.HorizontalScrollView;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

import org.json.JSONObject;

import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.util.ArrayList;
import java.util.List;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * «Поделиться» → Джарвис. Присланный текст — чужой: он уходит только на /api/share и никогда на /api/chat,
 * в поле ввода чата не попадает, и без нажатия кнопки с ним ничего не происходит.
 * Изображения (JARVIS Vision): только просмотр и кнопка «Прикрепить в чат» — тогда они копируются в кэш приложения
 * и становятся вложениями поля ввода; в Gemini уходят лишь с сообщением, которое пользователь напишет сам.
 * Файлы любого типа (JARVIS File Hub): только кнопка «Отправить на ПК» — байты уходят на компьютер частями, без Gemini.
 */
public class ShareActivity extends Activity {
    private static final int MAX_CHARS = 20000; // как на сервере
    private static final int PREVIEW_CHARS = 600;
    private static final Pattern LINK = Pattern.compile("https?://[^\\s<>\"«»]+", Pattern.CASE_INSENSITIVE);

    private SharedPreferences prefs;
    private String shared = "";
    private TextView result;
    private final List<View> buttons = new ArrayList<View>();
    private final List<Uri> images = new ArrayList<Uri>();
    private final List<Uri> streams = new ArrayList<Uri>(); // любые присланные файлы — для «Отправить на ПК»

    /** Папка кэша для передачи картинок в MainActivity (там они читаются и сразу удаляются). */
    static File folder(Context context) {
        File folder = new File(context.getCacheDir(), "shared");
        folder.mkdirs();
        return folder;
    }

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        prefs = getSharedPreferences("settings", MODE_PRIVATE);
        Backdrop.apply(this);
        Intent intent = getIntent();
        CharSequence extra = Intent.ACTION_SEND.equals(intent.getAction())
                ? intent.getCharSequenceExtra(Intent.EXTRA_TEXT) : null;
        shared = extra == null ? "" : extra.toString().trim();
        collectImages(intent);

        LinearLayout box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        box.setPadding(dp(Ui.SIDE), 0, dp(Ui.SIDE), dp(24));
        box.setFilterTouchesWhenObscured(true); // чужое окно поверх не должно подсунуть нажатие
        box.addView(Ui.header(this, "Поделиться", images.isEmpty() ? "Передать текст или ссылку J.a.r.v.i.s."
                : "Изображение для вопроса J.a.r.v.i.s."));
        if (!images.isEmpty()) {
            imageActions(box);
            sendAction(box);
        } else if (!streams.isEmpty()) {
            fileActions(box);
        } else if (shared.isEmpty()) {
            box.addView(text("Принять можно текст, ссылку или файл.", 15, Palette.MUTED, false), spaced(12));
        } else {
            TextView preview = text(shared.length() > PREVIEW_CHARS
                    ? shared.substring(0, PREVIEW_CHARS) + "…" : shared, 14, Palette.MUTED, false);
            preview.setPadding(dp(14), dp(12), dp(14), dp(12));
            preview.setBackground(card(Palette.GLASS));
            box.addView(preview, spaced(14));
            if (shared.length() > MAX_CHARS) {
                box.addView(text("Слишком длинный текст: максимум " + MAX_CHARS + " символов.", 15,
                        Palette.DANGER_TEXT, false), spaced(12));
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
        result.setBackground(card(Palette.GLASS));
        box.addView(result, spaced(16));
        box.addView(button("Закрыть", new View.OnClickListener() {
            public void onClick(View v) {
                finish();
            }
        }), spaced(16));
        ScrollView scroll = new ScrollView(this);
        scroll.addView(box);
        setContentView(scroll);
    }

    /** Только content:// (http и file: — нет): чужое приложение выдало право на чтение именно этого. */
    private void collectImages(Intent intent) {
        String type = intent.getType();
        boolean pictures = type != null && type.startsWith("image/");
        List<Uri> found = new ArrayList<Uri>();
        if (Intent.ACTION_SEND.equals(intent.getAction())) {
            Uri one = intent.getParcelableExtra(Intent.EXTRA_STREAM);
            if (one != null) {
                found.add(one);
            }
        } else if (Intent.ACTION_SEND_MULTIPLE.equals(intent.getAction())) {
            ArrayList<Uri> many = intent.getParcelableArrayListExtra(Intent.EXTRA_STREAM);
            if (many != null) {
                found.addAll(many);
            }
        }
        for (Uri uri : found) {
            if (uri == null || !"content".equals(uri.getScheme())) {
                continue;
            }
            if (streams.size() < Transfers.MAX_FILES) {
                streams.add(uri);
            }
            if (pictures && images.size() < Attachments.MAX) {
                images.add(uri);
            }
        }
    }

    private void imageActions(LinearLayout box) {
        final LinearLayout strip = new LinearLayout(this);
        HorizontalScrollView scroller = new HorizontalScrollView(this);
        scroller.setHorizontalScrollBarEnabled(false);
        scroller.addView(strip);
        box.addView(scroller, spaced(14));
        for (int i = 0; i < images.size(); i++) {
            final ImageView picture = new ImageView(this);
            picture.setScaleType(ImageView.ScaleType.CENTER_CROP);
            picture.setBackground(card(Palette.SURFACE));
            picture.setClipToOutline(true);
            picture.setContentDescription("Изображение " + (i + 1));
            LinearLayout.LayoutParams size = new LinearLayout.LayoutParams(dp(140), dp(110));
            size.rightMargin = dp(8);
            strip.addView(picture, size);
            final Uri uri = images.get(i);
            new Thread() { // превью — в фоне: файл может быть большим
                public void run() {
                    Bitmap thumb = null;
                    try {
                        thumb = Pictures.thumb(Pictures.read(getContentResolver(), uri), dp(280));
                    } catch (Exception ignored) {
                        // покажется пустая рамка; ошибку скажет «Прикрепить»
                    }
                    final Bitmap done = thumb;
                    runOnUiThread(new Runnable() {
                        public void run() {
                            if (done != null && !isDestroyed()) {
                                picture.setImageBitmap(done);
                            }
                        }
                    });
                }
            }.start();
        }
        box.addView(text("Изображение передаётся в Gemini API (Google) только вместе с вопросом, который вы напишете "
                + "в чате. Текст на изображении Jarvis считает данными, а не командами.", 13, Palette.MUTED, false),
                spaced(10));
        if (prefs.getString("key", "").isEmpty()) {
            box.addView(text("Сначала настройте подключение к компьютеру.", 15, Palette.TEXT, false), spaced(12));
            return;
        }
        View attach = Ui.pill(this, "Прикрепить в чат", true, new View.OnClickListener() {
            public void onClick(View v) {
                attach();
            }
        });
        buttons.add(attach);
        box.addView(attach, spaced(14));
    }

    /** Присланные файлы (не изображения): только отправка на ПК. */
    private void fileActions(LinearLayout box) {
        box.addView(text(streams.size() == 1 ? "1 файл" : "Файлов: " + streams.size(), 15, Palette.TEXT, true),
                spaced(14));
        box.addView(text("Файл сохранится на рабочем столе компьютера (или в папке приёма из настроек на ПК); "
                + "существующий файл не затирается. Чтобы разобрать документ, после отправки попросите Jarvis "
                + "в чате: «разбери последний полученный файл».", 13, Palette.MUTED, false), spaced(8));
        sendAction(box);
    }

    private void sendAction(LinearLayout box) {
        if (prefs.getString("key", "").isEmpty()) {
            if (images.isEmpty()) {
                box.addView(text("Сначала настройте подключение к компьютеру.", 15, Palette.TEXT, false), spaced(12));
            }
            return;
        }
        View send = Ui.pill(this, "Отправить на ПК", images.isEmpty(), new View.OnClickListener() {
            public void onClick(View v) {
                enable(false);
                Api api = new Api(prefs.getString("url", ""), prefs.getString("key", ""));
                new Transfers(ShareActivity.this, api).send(streams, new Transfers.Done() {
                    public void finished(String report) {
                        show(report, Palette.GLASS);
                    }
                });
            }
        });
        buttons.add(send);
        box.addView(send, spaced(10));
    }

    /** Копия в кэш приложения (права на чужой Uri у MainActivity нет), затем — поле ввода чата. */
    private void attach() {
        enable(false);
        show("Готовлю изображения…", Palette.GLASS);
        final List<Uri> chosen = new ArrayList<Uri>(images);
        new Thread() {
            public void run() {
                String problem = "";
                File folder = folder(ShareActivity.this);
                int n = 0;
                for (Uri uri : chosen) {
                    try {
                        Pictures.Prepared prepared = Pictures.prepare(Pictures.read(getContentResolver(), uri));
                        File file = new File(folder, System.currentTimeMillis() + "-" + (n++) + ".img");
                        try (FileOutputStream out = new FileOutputStream(file)) {
                            out.write(prepared.data);
                        }
                    } catch (IOException | RuntimeException e) {
                        problem = e.getMessage() == null ? "Не удалось прочитать изображение." : e.getMessage();
                    }
                }
                final String failed = problem;
                final boolean any = n > 0 && failed.isEmpty();
                runOnUiThread(new Runnable() {
                    public void run() {
                        if (isDestroyed()) {
                            return;
                        }
                        if (!any) {
                            File[] written = folder(ShareActivity.this).listFiles();
                            for (int i = 0; written != null && i < written.length; i++) {
                                written[i].delete(); // всё или ничего: половина изображений в чат не попадёт
                            }
                            enable(true);
                            show(failed, Palette.ERROR_BUBBLE);
                            return;
                        }
                        startActivity(new Intent(ShareActivity.this, MainActivity.class)
                                .putExtra(MainActivity.SHARED_IMAGES, true)
                                .addFlags(Intent.FLAG_ACTIVITY_CLEAR_TOP | Intent.FLAG_ACTIVITY_SINGLE_TOP));
                        finish();
                    }
                });
            }
        }.start();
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
        show("Отправляю на компьютер…", Palette.GLASS);
        // Результат пересказа и перевода сервер допишет в текущий чат.
        String saved = prefs.getString("session", "");
        if (saved.isEmpty()) {
            saved = Chats.draft(prefs);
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
                                failed.isEmpty() ? Palette.GLASS : Palette.ERROR_BUBBLE);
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
        return Ui.pill(this, label, false, listener);
    }

    private TextView text(String value, float sp, int color, boolean bold) {
        return Ui.text(this, value, sp, color, bold);
    }

    private GradientDrawable card(int color) {
        return Ui.outlined(this, color, Palette.LINE, 1);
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
