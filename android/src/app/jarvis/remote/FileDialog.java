package app.jarvis.remote;

import android.app.AlertDialog;
import android.content.DialogInterface;
import android.text.InputType;
import android.view.View;
import android.view.WindowManager;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

import org.json.JSONArray;
import org.json.JSONObject;

/**
 * Окно «Добавить / Скачать файл»: имя или путь на ПК либо ссылка https. Что разрешено, решает сервер
 * (папки, белый список, разрешения). Чат не нужен.
 */
final class FileDialog {
    private final MainActivity owner;
    private final Runnable added; // список на сервере изменился
    private EditText input;
    private TextView note;
    private LinearLayout matches;
    private Button submit;
    private AlertDialog dialog;

    FileDialog(MainActivity owner, Runnable added) {
        this.owner = owner;
        this.added = added;
    }

    void show() {
        int pad = dp(20);
        LinearLayout box = new LinearLayout(owner);
        box.setOrientation(LinearLayout.VERTICAL);
        box.setPadding(pad, dp(8), pad, 0);
        TextView hint = new TextView(owner);
        hint.setText("Имя или путь файла на компьютере либо ссылка https на скачивание. Ссылки — только "
                + "с сайтов из белого списка на ПК.");
        hint.setTextColor(Palette.MUTED);
        box.addView(hint);
        input = new EditText(owner);
        input.setHint("отчёт.pdf или https://…");
        input.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        input.setSingleLine(true);
        box.addView(input);
        note = new TextView(owner);
        note.setTextIsSelectable(true);
        note.setPadding(0, dp(6), 0, dp(6));
        note.setVisibility(View.GONE);
        box.addView(note);
        matches = new LinearLayout(owner);
        matches.setOrientation(LinearLayout.VERTICAL);
        box.addView(matches);
        ScrollView scroll = new ScrollView(owner);
        scroll.addView(box);

        dialog = new AlertDialog.Builder(owner)
                .setTitle("Добавить / Скачать файл")
                .setView(scroll)
                .setNegativeButton("Закрыть", null)
                .setPositiveButton("Добавить", null)
                .create();
        dialog.getWindow().setSoftInputMode(WindowManager.LayoutParams.SOFT_INPUT_ADJUST_RESIZE);
        dialog.setOnShowListener(new DialogInterface.OnShowListener() {
            public void onShow(DialogInterface shown) {
                // Свой обработчик: после нажатия окно не закрывается, в нём видны ответ и совпадения.
                submit = dialog.getButton(AlertDialog.BUTTON_POSITIVE);
                submit.setOnClickListener(new View.OnClickListener() {
                    public void onClick(View v) {
                        send(input.getText().toString().trim());
                    }
                });
            }
        });
        dialog.show();
    }

    private void send(final String source) {
        if (source.isEmpty() || !submit.isEnabled()) {
            return;
        }
        submit.setEnabled(false);
        matches.removeAllViews();
        say(source.contains("://") ? "Проверяю и скачиваю на компьютер…" : "Ищу на компьютере…", Palette.MUTED);
        final Api api = owner.api();
        final String chat = owner.chatId();
        new Thread() {
            public void run() {
                JSONObject data = null;
                String problem = "";
                try {
                    String json = new JSONObject().put("source", source).put("session_id", chat).toString();
                    Api.Reply reply = api.send("POST", "/api/shelf", json);
                    JSONObject body = reply.body.startsWith("{") ? new JSONObject(reply.body) : new JSONObject();
                    if (reply.status == 200) {
                        data = body;
                    } else if (reply.status == 404 || reply.status == 405) {
                        problem = "Ассистент на компьютере старой версии: добавлять файлы отсюда он не умеет.";
                    } else if (reply.status == 401) {
                        problem = "Неверный API Key. Проверьте настройки.";
                    } else {
                        problem = body.optString("detail", "Ошибка сервера " + reply.status + ".");
                    }
                } catch (Exception e) {
                    problem = "Нет ответа от компьютера. Если запрос успел дойти, он мог выполниться. ("
                            + e.getMessage() + ")";
                }
                final JSONObject result = data;
                final String text = problem;
                owner.runOnUiThread(new Runnable() {
                    public void run() {
                        if (owner.isDestroyed()) {
                            return;
                        }
                        submit.setEnabled(true);
                        if (result == null) {
                            say(text, Palette.RED);
                            return;
                        }
                        say(result.optString("message"), Palette.TEXT);
                        JSONArray found = result.optJSONArray("matches");
                        if (found == null) {
                            input.setText("");
                            added.run();
                        } else {
                            offer(found);
                        }
                    }
                });
            }
        }.start();
    }

    /** Несколько подходящих файлов: нажатие добавляет выбранный по полному пути. */
    private void offer(JSONArray found) {
        for (int i = 0; i < found.length(); i++) {
            final String path = found.optString(i);
            TextView row = new TextView(owner);
            row.setText(path);
            row.setTextColor(Palette.ACCENT_SOFT);
            row.setPadding(0, dp(10), 0, dp(10));
            row.setOnClickListener(new View.OnClickListener() {
                public void onClick(View v) {
                    send(path);
                }
            });
            matches.addView(row);
        }
    }

    private void say(String text, int color) {
        note.setText(text);
        note.setTextColor(color);
        note.setVisibility(View.VISIBLE);
    }

    private int dp(int value) {
        return Math.round(value * owner.getResources().getDisplayMetrics().density);
    }
}
