package app.jarvis.remote;

import android.content.ContentResolver;
import android.content.Intent;
import android.graphics.drawable.GradientDrawable;
import android.net.Uri;
import android.os.Handler;
import android.os.SystemClock;
import android.provider.DocumentsContract;
import android.text.Editable;
import android.text.InputType;
import android.text.TextUtils;
import android.text.TextWatcher;
import android.view.View;
import android.view.WindowManager;
import android.webkit.MimeTypeMap;
import android.widget.EditText;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.ProgressBar;
import android.widget.ScrollView;
import android.widget.TextView;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.IOException;
import java.io.OutputStream;
import java.text.SimpleDateFormat;
import java.util.ArrayList;
import java.util.Date;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;

/**
 * Проводник по папкам компьютера (folders из config.json). Телефон получает только названия и свойства; файл
 * скачивается, лишь когда пользователь отметил его и нажал «Скачать». Что видно и что можно скачать, решает сервер.
 */
final class FilesBrowser {
    private static final int MAX_SELECTED = 50;
    private static final int SEARCH_DELAY_MS = 400;

    /** Файл, выбранный для скачивания. */
    private static final class Item {
        final int root;
        final String path;
        final String name;
        final long size;
        volatile long got;
        volatile String result; // null — ещё не закончен
        volatile boolean saved;

        Item(int root, String path, String name, long size) {
            this.root = root;
            this.path = path;
            this.name = name;
            this.size = size;
        }
    }

    private final MainActivity owner;
    private final int pickCode;
    private final Handler handler = new Handler();

    // где мы
    private int root = -1; // -1 — список папок из config.json
    private String path = "";
    private String query = "";
    private String rootName = "";
    private final List<JSONObject> entries = new ArrayList<JSONObject>();
    private int total;
    private int next = -1; // откуда брать следующую часть; -1 — всё показано
    private boolean loading;
    private boolean loaded;
    private boolean quiet; // поле поиска меняет сам код
    private String problem = "";
    private int request; // ответы на прежние запросы не показываются

    // выбор и скачивание
    private final Map<String, Item> selected = new LinkedHashMap<String, Item>();
    private List<Item> waiting;                  // ждут, пока пользователь выберет папку на телефоне
    private List<Item> batch = new ArrayList<Item>();
    private boolean downloading;
    private volatile boolean cancelled;
    private int current;

    private ImageView back;
    private TextView where;
    private TextView details;
    private EditText search;
    private LinearLayout list;
    private LinearLayout panel;

    private final Runnable find = new Runnable() {
        public void run() {
            load(0);
        }
    };

    FilesBrowser(MainActivity owner, int pickCode) {
        this.owner = owner;
        this.pickCode = pickCode;
    }

    // ---------- вид ----------

    View view() {
        LinearLayout box = Ui.column(owner);
        box.setPadding(dp(Ui.SIDE), 0, dp(Ui.SIDE), dp(16));

        LinearLayout place = Ui.row(owner);
        place.setPadding(0, dp(Ui.GAP), 0, 0);
        back = new ImageView(owner);
        back.setImageDrawable(new Icons(Icons.BACK, Palette.TEXT));
        back.setPadding(0, dp(9), dp(12), dp(9));
        back.setContentDescription("На уровень выше");
        back.setOnClickListener(new View.OnClickListener() {
            public void onClick(View v) {
                up();
            }
        });
        place.addView(back, new LinearLayout.LayoutParams(dp(38), dp(42)));
        LinearLayout words = Ui.column(owner);
        where = Ui.text(owner, "", 16, Palette.TEXT, true);
        where.setSingleLine(true);
        where.setEllipsize(TextUtils.TruncateAt.START); // видно, где мы сейчас, а не откуда пришли
        words.addView(where);
        details = Ui.text(owner, "", 12, Palette.MUTED, false);
        words.addView(details);
        place.addView(words, new LinearLayout.LayoutParams(0, -2, 1));
        place.addView(Ui.pill(owner, "Обновить", false, new View.OnClickListener() {
            public void onClick(View v) {
                load(0);
            }
        }));
        box.addView(place);

        search = new EditText(owner);
        search.setHint("Часть названия в этой папке");
        search.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS);
        search.setSingleLine(true);
        Ui.field(search);
        search.addTextChangedListener(new TextWatcher() {
            public void beforeTextChanged(CharSequence s, int start, int count, int after) {
            }

            public void onTextChanged(CharSequence s, int start, int before, int count) {
            }

            public void afterTextChanged(Editable s) {
                if (!quiet) {
                    query = s.toString().trim();
                    handler.removeCallbacks(find);
                    handler.postDelayed(find, SEARCH_DELAY_MS);
                }
            }
        });
        box.addView(search, Ui.spaced(owner, -1, 10));
        list = Ui.column(owner);
        box.addView(list);
        draw();

        ScrollView scroll = new ScrollView(owner);
        scroll.setFillViewport(true);
        scroll.addView(box);
        return scroll;
    }

    /** Панель выбора и скачивания; живёт под списком. */
    View panel() {
        panel = Ui.card(owner);
        panel.setVisibility(View.GONE);
        return panel;
    }

    private void draw() {
        back.setVisibility(root < 0 ? View.GONE : View.VISIBLE);
        search.setVisibility(root < 0 ? View.GONE : View.VISIBLE);
        where.setText(root < 0 ? "Папки на компьютере" : rootName + (path.isEmpty() ? "" : " / "
                + path.replace("/", " / ")));
        details.setText(loading ? "Загружаю…" : !problem.isEmpty() || !loaded || root < 0 ? ""
                : (query.isEmpty() ? "Всего: " : "Найдено: ") + total);
        list.removeAllViews();
        if (!problem.isEmpty()) {
            LinearLayout box = Ui.card(owner);
            box.addView(Ui.text(owner, problem, 14, Palette.TEXT, false));
            box.addView(Ui.pill(owner, "Повторить", true, new View.OnClickListener() {
                public void onClick(View v) {
                    load(0);
                }
            }), Ui.spaced(owner, -2, 12));
            list.addView(box, Ui.spaced(owner, -1, Ui.GAP));
        } else if (loaded && !loading && entries.isEmpty()) {
            TextView nothing = Ui.text(owner, !query.isEmpty() ? "В этой папке ничего не найдено."
                    : root < 0 ? "В config.json на компьютере нет доступных папок."
                    : "Здесь нет файлов, которые можно получить на телефон.", 14, Palette.MUTED, false);
            nothing.setPadding(0, dp(20), 0, 0);
            list.addView(nothing);
        }
        for (JSONObject entry : entries) {
            list.addView(row(entry), Ui.spaced(owner, -1, 8));
        }
        if (next >= 0 && problem.isEmpty()) {
            list.addView(Ui.pill(owner, loading ? "Загружаю…" : "Показать ещё (" + (total - entries.size()) + ")",
                    false, new View.OnClickListener() {
                        public void onClick(View v) {
                            if (!loading) {
                                load(next);
                            }
                        }
                    }), Ui.spaced(owner, -1, Ui.GAP));
        }
    }

    private View row(final JSONObject entry) {
        final boolean folder = entry.optBoolean("folder");
        final String name = entry.optString("name");
        final boolean sendable = entry.optBoolean("sendable");
        final boolean marked = !folder && selected.containsKey(join(path, name));
        LinearLayout row = Ui.row(owner);
        row.setPadding(dp(14), dp(12), dp(14), dp(12));
        GradientDrawable shape = Ui.stroked(owner, marked ? Palette.CARD_HI : Palette.CARD, 14);
        if (marked) {
            shape.setStroke(dp(2), Palette.ACCENT);
        }
        Ui.pressable(row, shape);
        ImageView icon = new ImageView(owner);
        icon.setImageDrawable(new Icons(marked ? Icons.CHECK : folder ? Icons.FOLDER : Icons.FILE,
                marked ? Palette.ACCENT : folder ? Palette.ACCENT_SOFT : Palette.MUTED));
        row.addView(icon, new LinearLayout.LayoutParams(dp(26), dp(26)));
        LinearLayout words = Ui.column(owner);
        words.setPadding(dp(12), 0, dp(8), 0);
        TextView title = Ui.text(owner, name, 15, Palette.TEXT, true);
        title.setMaxLines(2);
        title.setEllipsize(TextUtils.TruncateAt.MIDDLE);
        words.addView(title);
        String note;
        if (root < 0) {
            note = entry.optString("hint");
        } else {
            note = date(entry.optLong("modified"));
            if (!folder) {
                note = size(entry.optLong("size")) + " · " + note + (sendable ? "" : " · только на ПК");
            }
        }
        words.addView(Ui.text(owner, note, 13, Palette.MUTED, false));
        row.addView(words, new LinearLayout.LayoutParams(0, -2, 1));
        if (folder) {
            row.addView(Ui.text(owner, "›", 22, Palette.MUTED, false));
        } else {
            row.setAlpha(sendable ? 1f : 0.55f);
            row.setContentDescription(name + ", " + note + (marked ? ", отмечен" : ""));
        }
        row.setOnClickListener(new View.OnClickListener() {
            public void onClick(View v) {
                if (folder) {
                    enter(entry);
                } else if (!sendable) {
                    owner.notice("Файл больше 50 МБ: на телефон он не передаётся.");
                } else {
                    mark(entry);
                }
            }
        });
        return row;
    }

    // ---------- переходы ----------

    /** Вкладку открыли: первый раз загружает список. */
    void open() {
        if (!loaded && !loading) {
            load(0);
        }
    }

    /** Связь вернулась: то, что не загрузилось, загружается снова. */
    void reconnected() {
        if (!problem.isEmpty()) {
            load(0);
        }
    }

    /** На уровень выше. false — выше уже некуда. */
    boolean up() {
        if (root < 0) {
            return false;
        }
        if (path.isEmpty()) {
            root = -1;
        } else {
            path = path.substring(0, Math.max(0, path.lastIndexOf('/')));
        }
        moved();
        return true;
    }

    private void enter(JSONObject entry) {
        if (root < 0) {
            root = entry.optInt("root");
            rootName = entry.optString("name");
            path = "";
        } else {
            path = join(path, entry.optString("name"));
        }
        moved();
    }

    /** Отметки действуют только в одной папке. */
    private void moved() {
        selected.clear();
        quiet = true;
        search.setText("");
        quiet = false;
        query = "";
        entries.clear();
        loaded = false;
        drawPanel();
        load(0);
    }

    private static String join(String folder, String name) {
        return folder.isEmpty() ? name : folder + "/" + name;
    }

    private void load(final int offset) {
        handler.removeCallbacks(find);
        final int mine = ++request;
        loading = true;
        problem = "";
        if (offset == 0) {
            entries.clear();
            next = -1;
        }
        draw();
        final Api api = owner.api();
        final int folder = root;
        final String url = folder < 0 ? "/api/browse" : "/api/browse?root=" + folder + "&path=" + Uri.encode(path)
                + "&query=" + Uri.encode(query) + "&offset=" + offset;
        new Thread() {
            public void run() {
                JSONObject data = null;
                String failure = "";
                try {
                    Api.Reply reply = api.send("GET", url, null);
                    JSONObject body = reply.body.startsWith("{") ? new JSONObject(reply.body) : new JSONObject();
                    if (reply.status == 200) {
                        data = body;
                    } else if (reply.status == 404 || reply.status == 405) {
                        failure = "Ассистент на компьютере старой версии: проводника в нём нет. Список «Недавние» "
                                + "работает.";
                    } else if (reply.status == 401) {
                        failure = "Неверный API Key. Проверьте настройки.";
                    } else {
                        failure = body.optString("detail", "Ошибка сервера " + reply.status + ".");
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
                            take(folder, result);
                        }
                        draw();
                    }
                });
            }
        }.start();
    }

    private void take(int folder, JSONObject data) {
        loaded = true;
        JSONArray found = data.optJSONArray(folder < 0 ? "roots" : "entries");
        for (int i = 0; found != null && i < found.length(); i++) {
            JSONObject item = found.optJSONObject(i);
            if (folder < 0) {
                try {
                    item.put("folder", true).put("hint", item.optString("folder"));
                } catch (org.json.JSONException ignored) {
                    continue;
                }
            }
            entries.add(item);
        }
        total = folder < 0 ? entries.size() : data.optInt("total");
        next = data.isNull("next") ? -1 : data.optInt("next", -1);
    }

    // ---------- выбор ----------

    private void mark(JSONObject entry) {
        if (downloading) {
            owner.notice("Дождитесь конца скачивания.");
            return;
        }
        String key = join(path, entry.optString("name"));
        if (selected.remove(key) == null) {
            if (selected.size() >= MAX_SELECTED) {
                owner.notice("За один раз — не больше " + MAX_SELECTED + " файлов.");
                return;
            }
            selected.put(key, new Item(root, key, entry.optString("name"), entry.optLong("size")));
        }
        batch.clear(); // прежний итог больше не нужен
        draw();
        drawPanel();
    }

    private void drawPanel() {
        panel.removeAllViews();
        boolean report = !batch.isEmpty();
        panel.setVisibility(report || !selected.isEmpty() ? View.VISIBLE : View.GONE);
        if (report) {
            drawBatch();
            return;
        }
        if (selected.isEmpty()) {
            return;
        }
        long bytes = 0;
        for (Item item : selected.values()) {
            bytes += item.size;
        }
        panel.addView(Ui.text(owner, "Выбрано: " + selected.size() + " · " + size(bytes), 15, Palette.TEXT, true));
        // Android 11 и новее не отдаёт приложениям саму папку «Загрузки», только вложенные.
        panel.addView(Ui.text(owner, "Саму папку «Загрузки» Android выбрать не даст — создайте в ней свою.", 12,
                Palette.MUTED, false));
        LinearLayout buttons = Ui.row(owner);
        buttons.addView(Ui.pill(owner, "Скачать", true, new View.OnClickListener() {
            public void onClick(View v) {
                pickFolder();
            }
        }), new LinearLayout.LayoutParams(0, -2, 1));
        View gap = new View(owner);
        buttons.addView(gap, new LinearLayout.LayoutParams(dp(10), 1));
        buttons.addView(Ui.pill(owner, "Сбросить", false, new View.OnClickListener() {
            public void onClick(View v) {
                selected.clear();
                draw();
                drawPanel();
            }
        }));
        panel.addView(buttons, Ui.spaced(owner, -1, 10));
    }

    private void drawBatch() {
        int saved = 0;
        long all = 0;
        long got = 0;
        for (Item item : batch) {
            saved += item.saved ? 1 : 0;
            all += item.size;
            got += item.result == null ? Math.min(item.got, item.size) : item.size;
        }
        panel.addView(Ui.text(owner, downloading ? "Скачиваю " + (current + 1) + " из " + batch.size()
                : "Скачано " + saved + " из " + batch.size(), 15, Palette.TEXT, true));
        if (downloading) {
            ProgressBar bar = new ProgressBar(owner, null, android.R.attr.progressBarStyleHorizontal);
            bar.setMax(1000);
            bar.setProgress(all == 0 ? 0 : (int) (got * 1000 / all));
            panel.addView(bar, Ui.spaced(owner, -1, 4));
        }
        LinearLayout lines = Ui.column(owner);
        for (int i = 0; i < batch.size(); i++) {
            Item item = batch.get(i);
            String line;
            int color = Palette.MUTED;
            if (item.result != null) {
                line = (item.saved ? "✓ " : "✗ ") + item.name + (item.result.isEmpty() ? "" : " — " + item.result);
                color = item.saved ? Palette.GREEN : Palette.RED;
            } else if (downloading && i == current) {
                line = "↓ " + item.name + " — " + (item.size == 0 ? 0 : item.got * 100 / item.size) + "%";
                color = Palette.TEXT;
            } else {
                line = "… " + item.name;
            }
            TextView view = Ui.text(owner, line, 13, color, false);
            view.setPadding(0, dp(3), 0, 0);
            lines.addView(view);
        }
        ScrollView scroll = new ScrollView(owner);
        scroll.addView(lines);
        panel.addView(scroll, new LinearLayout.LayoutParams(-1, batch.size() > 5 ? dp(130) : -2));
        panel.addView(Ui.pill(owner, downloading ? "Остановить" : "Закрыть", false, new View.OnClickListener() {
            public void onClick(View v) {
                if (downloading) {
                    cancelled = true;
                } else {
                    batch.clear();
                    drawPanel();
                }
            }
        }), Ui.spaced(owner, -2, 10));
    }

    // ---------- скачивание ----------

    private void pickFolder() {
        waiting = new ArrayList<Item>(selected.values());
        try {
            owner.startActivityForResult(new Intent(Intent.ACTION_OPEN_DOCUMENT_TREE), pickCode);
        } catch (RuntimeException e) {
            owner.notice("На телефоне нет приложения для выбора папки.");
        }
    }

    /** Пользователь выбрал, куда сохранить отмеченные файлы. */
    void folderChosen(final Uri tree) {
        if (waiting == null || waiting.isEmpty()) {
            owner.notice("Выбор потерян: приложение перезапускалось. Отметьте файлы ещё раз.");
            return;
        }
        if (downloading) {
            return;
        }
        batch = waiting;
        waiting = null;
        selected.clear();
        downloading = true;
        cancelled = false;
        current = 0;
        draw();
        drawPanel();
        owner.getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        final List<Item> items = batch;
        final Api api = owner.api();
        final ContentResolver resolver = owner.getContentResolver();
        new Thread() {
            public void run() {
                for (int i = 0; i < items.size(); i++) {
                    final int number = i;
                    handler.post(new Runnable() {
                        public void run() {
                            current = number;
                            refresh();
                        }
                    });
                    Item item = items.get(i);
                    if (cancelled) {
                        item.result = "отменено";
                    } else {
                        save(api, resolver, tree, item);
                    }
                }
                handler.post(new Runnable() {
                    public void run() {
                        downloading = false;
                        owner.getWindow().clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
                        refresh();
                    }
                });
            }
        }.start();
    }

    private void refresh() {
        if (!owner.isDestroyed()) {
            drawPanel();
        }
    }

    /** Один файл: свежая ссылка, новый документ на телефоне, проверка размера. Неполный файл удаляется. */
    private void save(Api api, ContentResolver resolver, Uri tree, final Item item) {
        Uri target = null;
        String failure = "";
        try {
            Api.Reply reply = api.send("POST", "/api/browse/link",
                    new JSONObject().put("root", item.root).put("path", item.path).toString());
            if (reply.status != 200) {
                item.result = detail(reply);
                return;
            }
            JSONObject link = new JSONObject(reply.body);
            long expected = link.getLong("size");
            Uri folder = DocumentsContract.buildDocumentUriUsingTree(tree, DocumentsContract.getTreeDocumentId(tree));
            target = DocumentsContract.createDocument(resolver, folder, mime(item.name), item.name);
            if (target == null) {
                item.result = "не удалось создать файл в этой папке";
                return;
            }
            Counter counter;
            try (OutputStream out = resolver.openOutputStream(target)) {
                counter = new Counter(out, item);
                Api.Reply refused = api.download(link.getString("id"), counter);
                if (refused != null) {
                    failure = detail(refused);
                }
            }
            if (failure.isEmpty() && item.got != expected) {
                failure = "скачан не полностью";
            }
        } catch (Exception e) {
            failure = cancelled ? "отменено" : "не скачан: нет связи или места на телефоне";
        }
        if (failure.isEmpty()) {
            item.saved = true;
        } else if (target != null) {
            try {
                DocumentsContract.deleteDocument(resolver, target);
            } catch (Exception e) {
                failure += "; неполный файл остался на телефоне";
            }
        }
        item.result = failure;
    }

    /** Считает скачанное, показывает ход и прерывает по кнопке «Остановить». */
    private final class Counter extends OutputStream {
        private final OutputStream out;
        private final Item item;
        private long shown;

        Counter(OutputStream out, Item item) {
            this.out = out;
            this.item = item;
        }

        @Override
        public void write(int one) throws IOException {
            write(new byte[] {(byte) one}, 0, 1);
        }

        @Override
        public void write(byte[] buffer, int from, int count) throws IOException {
            if (cancelled) {
                throw new IOException("остановлено");
            }
            out.write(buffer, from, count);
            item.got += count;
            long now = SystemClock.elapsedRealtime();
            if (now - shown > 250) {
                shown = now;
                handler.post(new Runnable() {
                    public void run() {
                        refresh();
                    }
                });
            }
        }

        @Override
        public void flush() throws IOException {
            out.flush();
        }
    }

    private static String detail(Api.Reply reply) {
        try {
            String text = reply.body.startsWith("{") ? new JSONObject(reply.body).optString("detail") : "";
            return text.isEmpty() ? "ошибка сервера " + reply.status : text;
        } catch (org.json.JSONException e) {
            return "ошибка сервера " + reply.status;
        }
    }

    private static String mime(String name) {
        String type = MimeTypeMap.getSingleton().getMimeTypeFromExtension(
                name.substring(name.lastIndexOf('.') + 1).toLowerCase(Locale.US));
        return type == null ? "application/octet-stream" : type;
    }

    private static String size(long bytes) {
        if (bytes < 1024) {
            return bytes + " Б";
        }
        if (bytes < 1024 * 1024) {
            return String.format(new Locale("ru"), "%.1f КБ", bytes / 1024.0);
        }
        if (bytes < 1024L * 1024 * 1024) {
            return String.format(new Locale("ru"), "%.1f МБ", bytes / 1048576.0);
        }
        return String.format(new Locale("ru"), "%.1f ГБ", bytes / 1073741824.0);
    }

    private static String date(long seconds) {
        return new SimpleDateFormat("dd.MM.yyyy HH:mm", Locale.US).format(new Date(seconds * 1000));
    }

    private int dp(int value) {
        return Ui.dp(owner, value);
    }
}
