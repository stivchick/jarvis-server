package app.jarvis.remote;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.Intent;
import android.database.Cursor;
import android.net.Uri;
import android.os.Handler;
import android.provider.OpenableColumns;
import android.view.View;
import android.widget.LinearLayout;
import android.widget.ProgressBar;
import android.widget.ScrollView;
import android.widget.TextView;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.IOException;
import java.io.InputStream;
import java.text.SimpleDateFormat;
import java.util.ArrayList;
import java.util.Date;
import java.util.List;
import java.util.Locale;

/**
 * JARVIS File Hub на телефоне (server/FILES.md): отправка файлов на ПК частями (SAF, поток из ContentResolver,
 * прогресс, отмена) и история передач. Сервер сам выбирает папку (по умолчанию — рабочий стол) и не затирает
 * существующее. Gemini здесь не участвует.
 */
final class Transfers {
    static final int MAX_FILES = 20;
    private static final int CHUNK = 8 * 1024 * 1024;

    private final Activity owner;
    private final Api api;
    private final Handler handler = new Handler();
    private volatile boolean cancelled;
    private volatile String active; // текущая загрузка — для отмены

    Transfers(Activity owner, Api api) {
        this.owner = owner;
        this.api = api;
    }

    /** Системный выбор файлов: любой тип, несколько сразу. */
    static void pick(Activity activity, int code) {
        Intent intent = new Intent(Intent.ACTION_OPEN_DOCUMENT);
        intent.addCategory(Intent.CATEGORY_OPENABLE);
        intent.setType("*/*");
        intent.putExtra(Intent.EXTRA_ALLOW_MULTIPLE, true);
        activity.startActivityForResult(intent, code);
    }

    /** Ссылки из ответа выбора файлов. */
    static List<Uri> chosen(Intent data) {
        List<Uri> found = new ArrayList<Uri>();
        if (data == null) {
            return found;
        }
        if (data.getClipData() != null) {
            for (int i = 0; i < data.getClipData().getItemCount() && found.size() < MAX_FILES; i++) {
                found.add(data.getClipData().getItemAt(i).getUri());
            }
        } else if (data.getData() != null) {
            found.add(data.getData());
        }
        return found;
    }

    /** Отправляет файлы по очереди; done получает итог («Отправлено на ПК: 2 из 2…»). */
    void send(final List<Uri> files, final Done done) {
        if (files.isEmpty()) {
            return;
        }
        cancelled = false;
        LinearLayout box = Ui.column(owner);
        box.setPadding(dp(20), dp(12), dp(20), 0);
        final TextView title = Ui.text(owner, "Подготовка…", 15, Palette.TEXT, true);
        final TextView line = Ui.text(owner, "", 13, Palette.MUTED, false);
        final ProgressBar bar = new ProgressBar(owner, null, android.R.attr.progressBarStyleHorizontal);
        bar.setMax(1000);
        box.addView(title);
        box.addView(line, Ui.spaced(owner, -1, 6));
        box.addView(bar, Ui.spaced(owner, -1, 10));
        final AlertDialog dialog = new AlertDialog.Builder(owner)
                .setTitle("Отправка на ПК")
                .setView(box)
                .setCancelable(false)
                .setNegativeButton("Отменить", null)
                .create();
        dialog.show();
        dialog.getButton(AlertDialog.BUTTON_NEGATIVE).setOnClickListener(new View.OnClickListener() {
            public void onClick(View v) {
                cancelled = true;
                title.setText("Отменяю…");
            }
        });
        new Thread() {
            public void run() {
                final StringBuilder report = new StringBuilder();
                int ok = 0;
                for (int i = 0; i < files.size(); i++) {
                    final int number = i + 1;
                    final Uri uri = files.get(i);
                    final String name = name(uri);
                    final long size = size(uri);
                    ui(new Runnable() {
                        public void run() {
                            title.setText(number + " из " + files.size() + ": " + name);
                            bar.setProgress(0);
                        }
                    });
                    String result;
                    try {
                        if (cancelled) {
                            throw new Stop();
                        }
                        result = upload(uri, name, size, line, bar);
                        ok++;
                    } catch (Stop e) {
                        result = name + ": отменено";
                    } catch (Exception e) {
                        result = name + ": " + (e.getMessage() == null ? "ошибка связи" : e.getMessage());
                    } finally {
                        String left = active;
                        active = null;
                        if (left != null) {
                            try {
                                api.send("DELETE", "/api/files/upload/" + left, null);
                            } catch (IOException ignored) {
                                // сервер сам уберёт брошенную загрузку
                            }
                        }
                    }
                    report.append(result).append('\n');
                }
                final String text = "Отправлено на ПК: " + ok + " из " + files.size() + "\n" + report.toString().trim();
                ui(new Runnable() {
                    public void run() {
                        dialog.dismiss();
                        done.finished(text);
                    }
                });
            }
        }.start();
    }

    private String upload(Uri uri, String name, final long size, final TextView line, final ProgressBar bar)
            throws Exception {
        if (size < 0) {
            throw new IOException("размер файла неизвестен");
        }
        Api.Reply start = api.send("POST", "/api/files/upload",
                new JSONObject().put("name", name).put("size", size).toString());
        JSONObject body = json(start);
        String upload = body.optString("upload");
        active = upload;
        int chunk = Math.max(64 * 1024, Math.min(CHUNK, body.optInt("chunk", CHUNK)));
        byte[] buffer = new byte[(int) Math.min(chunk, Math.max(1, size))];
        long offset = 0;
        InputStream in = owner.getContentResolver().openInputStream(uri);
        if (in == null) {
            throw new IOException("файл недоступен");
        }
        try {
            while (offset < size) {
                if (cancelled) {
                    throw new Stop();
                }
                int filled = 0;
                int want = (int) Math.min(buffer.length, size - offset);
                while (filled < want) {
                    int n = in.read(buffer, filled, want - filled);
                    if (n < 0) {
                        throw new IOException("файл короче, чем сообщила система");
                    }
                    filled += n;
                }
                JSONObject got = json(api.putBytes("/api/files/upload/" + upload + "?offset=" + offset, buffer, filled));
                offset = got.optLong("received", offset + filled);
                final long now = offset;
                ui(new Runnable() {
                    public void run() {
                        bar.setProgress(size == 0 ? 1000 : (int) (now * 1000 / size));
                        line.setText(FilesBrowser.size(now) + " из " + FilesBrowser.size(size));
                    }
                });
            }
        } finally {
            in.close();
        }
        if (cancelled) {
            throw new Stop();
        }
        JSONObject saved = json(api.send("POST", "/api/files/upload/" + upload + "/finish", "{}"));
        active = null;
        return saved.optString("message", name + ": сохранён");
    }

    /** История передач в обе стороны. */
    void history() {
        final LinearLayout list = Ui.column(owner);
        list.setPadding(dp(20), dp(8), dp(20), dp(8));
        list.addView(Ui.text(owner, "Загружаю…", 14, Palette.MUTED, false));
        ScrollView scroll = new ScrollView(owner);
        scroll.addView(list);
        new AlertDialog.Builder(owner).setTitle("Передачи файлов").setView(scroll)
                .setPositiveButton("Закрыть", null).show();
        new Thread() {
            public void run() {
                JSONObject data = null;
                String failure = "";
                try {
                    data = json(api.send("GET", "/api/files/transfers", null));
                } catch (Exception e) {
                    failure = e.getMessage() == null ? "Нет связи с компьютером." : e.getMessage();
                }
                final JSONObject result = data;
                final String problem = failure;
                ui(new Runnable() {
                    public void run() {
                        list.removeAllViews();
                        if (result == null) {
                            list.addView(Ui.text(owner, problem, 14, Palette.TEXT, false));
                            return;
                        }
                        list.addView(Ui.text(owner, "Файлы с телефона сохраняются: "
                                + result.optString("receive_folder", "desktop").replace("desktop", "рабочий стол")
                                + ". Предел файла: " + result.optString("max_text"), 13, Palette.MUTED, false));
                        JSONArray items = result.optJSONArray("items");
                        if (items == null || items.length() == 0) {
                            list.addView(Ui.text(owner, "Передач ещё не было.", 14, Palette.TEXT, false),
                                    Ui.spaced(owner, -1, 12));
                        }
                        for (int i = 0; items != null && i < items.length(); i++) {
                            list.addView(row(items.optJSONObject(i)), Ui.spaced(owner, -1, 12));
                        }
                    }
                });
            }
        }.start();
    }

    private View row(JSONObject t) {
        LinearLayout row = Ui.column(owner);
        boolean toPc = "to_pc".equals(t.optString("direction"));
        String name = t.optString("saved_name", "");
        row.addView(Ui.text(owner, name.isEmpty() ? t.optString("name") : name, 15, Palette.TEXT, true));
        String where = toPc && "done".equals(t.optString("status"))
                ? " · " + t.optString("folder") + (t.optBoolean("exists", true) ? "" : " (файла там уже нет)") : "";
        String when = new SimpleDateFormat("d MMM, HH:mm", new Locale("ru"))
                .format(new Date(t.optLong("created") * 1000));
        row.addView(Ui.text(owner, (toPc ? "Телефон → ПК" : "ПК → телефон") + " · "
                + FilesBrowser.size(t.optLong("size")) + " · " + status(t.optString("status")) + where + " · " + when,
                13, Palette.MUTED, false));
        return row;
    }

    private static String status(String status) {
        switch (status) {
            case "ready": return "ждёт скачивания";
            case "downloading": return "скачивается";
            case "sending": return "отправляется";
            case "done": return "готово";
            case "cancelled": return "отменено";
            case "error": return "ошибка";
            default: return status;
        }
    }

    /** Отметка, что файл с ПК сохранён на телефоне (история передач). Ошибки не важны. */
    static void downloaded(final Api api, final int transfer) {
        if (transfer <= 0) {
            return;
        }
        new Thread() {
            public void run() {
                try {
                    api.send("POST", "/api/files/transfers/" + transfer + "/status", "{\"status\":\"done\"}");
                } catch (IOException ignored) {
                    // история — не главное
                }
            }
        }.start();
    }

    /**
     * Карточки файлов с ПК в голосе и Live (в чате — свои): имя, размер и «Скачать». Файл попадает на телефон только
     * по нажатию, в выбранное пользователем место (ACTION_CREATE_DOCUMENT); ссылка одноразовая.
     */
    static final class Saver {
        private final Activity owner;
        private final int code;
        private JSONObject pending;

        Saver(Activity owner, int code) {
            this.owner = owner;
            this.code = code;
        }

        View cards(JSONArray files) {
            LinearLayout box = Ui.column(owner);
            for (int i = 0; files != null && i < files.length(); i++) {
                final JSONObject file = files.optJSONObject(i);
                if (file == null || file.optString("id").isEmpty()) {
                    continue;
                }
                LinearLayout card = Ui.card(owner);
                card.addView(Ui.text(owner, file.optString("name"), 15, Palette.TEXT, true));
                card.addView(Ui.text(owner, FilesBrowser.size(file.optLong("size")) + " · с компьютера", 13,
                        Palette.MUTED, false));
                card.addView(Ui.pill(owner, "Скачать", true, new View.OnClickListener() {
                    public void onClick(View v) {
                        save(file);
                    }
                }), Ui.spaced(owner, -2, 10));
                box.addView(card, Ui.spaced(owner, -1, 8));
            }
            return box;
        }

        /** Выбор места для файла по одноразовой ссылке (карточка файла или материал Studio). */
        void save(JSONObject file) {
            pending = file;
            Intent intent = new Intent(Intent.ACTION_CREATE_DOCUMENT);
            intent.addCategory(Intent.CATEGORY_OPENABLE);
            intent.setType("application/octet-stream");
            intent.putExtra(Intent.EXTRA_TITLE, file.optString("name"));
            owner.startActivityForResult(intent, code);
        }

        /** Карточки материалов Studio в голосе и Live: «Скачать» — через этот же выбор места. */
        View studio(Api api, JSONArray items, Done say) {
            return Studio.cards(owner, api, items, new Studio.Saver() {
                public void save(JSONObject file) {
                    Saver.this.save(file);
                }
            }, say);
        }

        /** true — ответ был для «Скачать». done получает итог для показа. */
        boolean result(int request, int result, Intent data, final Api api, final Done done) {
            if (request != code) {
                return false;
            }
            final JSONObject file = pending;
            pending = null;
            if (result != Activity.RESULT_OK || data == null || data.getData() == null || file == null) {
                return true;
            }
            final Uri target = data.getData();
            final Handler handler = new Handler();
            new Thread() {
                public void run() {
                    String text;
                    try (java.io.OutputStream out = owner.getContentResolver().openOutputStream(target)) {
                        Api.Reply failed = api.download(file.optString("id"), out);
                        if (failed == null) {
                            downloaded(api, file.optInt("transfer"));
                            text = "Файл сохранён на телефоне: " + file.optString("name");
                        } else {
                            text = failed.status == 404 ? "Ссылка на файл устарела: попросите отправить его снова."
                                    : "Не удалось скачать файл (" + failed.status + ").";
                        }
                    } catch (Exception e) {
                        text = "Не удалось скачать файл: нет связи с компьютером.";
                    }
                    final String report = text;
                    handler.post(new Runnable() {
                        public void run() {
                            done.finished(report);
                        }
                    });
                }
            }.start();
            return true;
        }
    }

    private static JSONObject json(Api.Reply reply) throws Exception {
        JSONObject body = reply.body.startsWith("{") ? new JSONObject(reply.body) : new JSONObject();
        if (reply.status == 404 || reply.status == 405) {
            throw new IOException("ассистент на компьютере старой версии, перезапустите его");
        }
        if (reply.status == 401) {
            throw new IOException("неверный API Key");
        }
        if (reply.status >= 400) {
            Object detail = body.opt("detail");
            throw new IOException(detail instanceof String ? (String) detail : "ошибка сервера " + reply.status);
        }
        return body;
    }

    private String name(Uri uri) {
        try (Cursor c = owner.getContentResolver().query(uri, new String[] {OpenableColumns.DISPLAY_NAME}, null, null,
                null)) {
            if (c != null && c.moveToFirst() && !c.isNull(0)) {
                return c.getString(0);
            }
        } catch (Exception ignored) {
            // имя возьмём из адреса
        }
        String last = uri.getLastPathSegment();
        return last == null || last.isEmpty() ? "файл" : last.substring(last.lastIndexOf('/') + 1);
    }

    private long size(Uri uri) {
        try (Cursor c = owner.getContentResolver().query(uri, new String[] {OpenableColumns.SIZE}, null, null, null)) {
            if (c != null && c.moveToFirst() && !c.isNull(0)) {
                return c.getLong(0);
            }
        } catch (Exception ignored) {
            // неизвестен
        }
        return -1;
    }

    private void ui(Runnable job) {
        handler.post(job);
    }

    private int dp(int value) {
        return Ui.dp(owner, value);
    }

    /** Отмена пользователем. */
    private static final class Stop extends Exception {
    }

    interface Done {
        void finished(String report);
    }
}
