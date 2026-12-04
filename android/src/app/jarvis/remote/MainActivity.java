package app.jarvis.remote;

import android.Manifest;
import android.app.Activity;
import android.app.AlertDialog;
import android.app.Dialog;
import android.content.ActivityNotFoundException;
import android.content.ClipData;
import android.content.DialogInterface;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.content.res.ColorStateList;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.graphics.drawable.ColorDrawable;
import android.graphics.drawable.Drawable;
import android.graphics.drawable.GradientDrawable;
import android.graphics.drawable.RippleDrawable;
import android.media.MediaRecorder;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.SystemClock;
import android.provider.MediaStore;
import android.speech.tts.TextToSpeech;
import android.text.InputType;
import android.text.TextUtils;
import android.view.Gravity;
import android.view.View;
import android.view.WindowManager;
import android.view.inputmethod.InputMethodManager;
import android.widget.CheckBox;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.HorizontalScrollView;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.IOException;
import java.io.OutputStream;
import java.text.SimpleDateFormat;
import java.util.ArrayList;
import java.util.Date;
import java.util.HashMap;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.TimeZone;
import java.util.UUID;

public class MainActivity extends Activity {
    private static final int ASK_MIC = 1;
    private static final int SAVE_FILE = 2;
    private static final int ASK_NOTIFY = 3;
    private static final int SAVE_SCREEN = 4;
    private static final int PICK_FOLDER = 5;
    private static final int PICK_IMAGES = 6;
    private static final int TAKE_PHOTO = 7;
    private static final int SEND_TO_PC = 8;
    static final String SHARED_IMAGES = "shared_images"; // ShareActivity: картинки лежат в кэше, в extras — только флаг
    private static final int POLL_MS = 4000;

    // Экраны; порядок совпадает с кнопками нижней панели.
    private static final int HOME = 0;
    private static final int FILES = 1;
    private static final int CHAT = 2;
    private static final int TASKS = 3;
    private static final int MEMORY = 4;

    private SharedPreferences prefs;
    private TextToSpeech tts;
    private MediaRecorder recorder;
    private File recording;
    private long startedAt;
    private boolean busy;
    private String pendingFileId;
    private int pendingTransfer;
    private boolean ttsReady;
    private boolean ttsChecked;
    private long askedAt;         // когда отправлен текущий запрос
    private long spokenSince;     // когда запрошена самая ранняя фраза в очереди; 0 — очередь пуста
    private long mutedAt = -1;    // когда нажали «стоп озвучка»
    private volatile long seenStop = -1; // последняя известная команда «стоп»; -1 — ещё не спрашивали
    private volatile boolean watching;
    private boolean syncing;
    private boolean visible;
    private boolean screening;     // идёт запрос снимка экрана
    private byte[] screenshot;     // последний снимок экрана ПК, только в памяти; null — нет
    private String screenshotName = "";
    private String shown = "";
    private boolean still;       // рисуется пустой чат: ленту вниз не прокручивать
    private String filesShown = "";
    private String tasksShown = "";
    private JSONObject latest;
    private volatile long wakingUntil; // ждём загрузки ПК после сигнала включения
    private volatile long wokenAt;
    private long wakeRefresh;
    private final List<String> errors = new ArrayList<String>();
    private final Handler handler = new Handler();
    private final Runnable poll = new Runnable() {
        public void run() {
            sync();
            handler.postDelayed(this, POLL_MS);
        }
    };

    // Каркас
    private final View[] pages = new View[5];
    private LinearLayout nav;
    private final Icons[] navIcons = new Icons[5];
    private final TextView[] navLabels = new TextView[5];
    private final View[] navItems = new View[5];
    private int tab = HOME;
    private int backTab = HOME;

    // Главная
    private final TextView[] loadValues = new TextView[3];
    private final Gauge[] gauges = new Gauge[3];
    private View homeDot;
    private Emblem homeEmblem;
    private TextView homeOnline;
    private View metrics;
    private View powerOn;
    private View powerOff;

    // «Нет связи»: на главной, в файлах, чате и задачах
    private final List<OfflineCard> offline = new ArrayList<OfflineCard>();
    private String linkProblem = ""; // почему нет связи
    private boolean retrying;

    // Чат
    private LinearLayout feed;
    private ScrollView scroll;
    private ImageView mic;
    private ImageView sendButton;
    private TextView status;
    private EditText input;
    private View chatDot;
    private TextView chatOnline;
    private TextView folderChip;
    private Attachments attachments;
    // Картинки вложений чата (JARVIS Vision): только в памяти, последние 24.
    private final Map<String, Bitmap> pictures = new LinkedHashMap<String, Bitmap>(32, 0.75f, true) {
        protected boolean removeEldestEntry(Map.Entry<String, Bitmap> eldest) {
            return size() > 24;
        }
    };
    private final Map<String, List<ImageView>> waiting = new HashMap<String, List<ImageView>>();

    // Файлы и задачи
    private FilesBrowser browser;
    private LinearLayout userQuick;
    private String quickSignature = "";
    private View explorer;       // раздел «Проводник»
    private View recent;         // раздел «Недавние»
    private View browserPanel;   // выбор и скачивание в проводнике
    private final TextView[] sections = new TextView[2];
    private boolean exploring = true;
    private LinearLayout filesList;
    private LinearLayout tasksList;
    private MemoryTab memory;
    private Automations automations;
    private final TextView[] taskSections = new TextView[3]; // напоминания, автоматизации, уведомления
    private int taskSection;
    private View remindersBox;
    private View automationsBox;

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        prefs = getSharedPreferences("settings", MODE_PRIVATE);
        if (state != null) {
            pendingFileId = state.getString("file");
            pendingTransfer = state.getInt("transfer");
        } else {
            PhotoProvider.file(this).delete(); // снимок камеры, оставшийся от прерванного запуска
        }
        Backdrop.apply(this);

        LinearLayout root = column();
        FrameLayout holder = new FrameLayout(this);
        root.addView(holder, new LinearLayout.LayoutParams(-1, 0, 1));
        nav = buildNav();
        root.addView(nav);

        pages[HOME] = buildHome();
        pages[FILES] = buildFiles();
        pages[CHAT] = buildChat();
        pages[TASKS] = buildTasks();
        pages[MEMORY] = buildMemory();
        for (View page : pages) {
            holder.addView(page, new FrameLayout.LayoutParams(-1, -1));
        }
        setContentView(root);
        ready();
        Inbox.schedule(getApplicationContext(), prefs);
        setOnline(null);
        drawFiles();
        drawTasks();
        show(state == null ? HOME : state.getInt("tab", HOME));
        opened(state == null ? getIntent() : null); // после поворота экрана — где был

        tts = new TextToSpeech(this, new TextToSpeech.OnInitListener() {
            public void onInit(int result) {
                ttsChecked = true;
                if (result == TextToSpeech.SUCCESS) {
                    tts.setLanguage(new Locale("ru", "RU"));
                    tts.setSpeechRate(Reminders.rate(MainActivity.this));
                    ttsReady = true;
                }
            }
        });
        if (Build.VERSION.SDK_INT >= 33
                && checkSelfPermission("android.permission.POST_NOTIFICATIONS") != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(new String[] {"android.permission.POST_NOTIFICATIONS"}, ASK_NOTIFY);
        }
        if (prefs.getString("key", "").isEmpty()) {
            settings();
        }
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        opened(intent);
    }

    /** Переход из системного уведомления автоматизации: только на свой экран, без данных в extras. */
    private void opened(Intent intent) {
        if (intent != null && "inbox".equals(intent.getStringExtra(Inbox.OPEN))) {
            show(TASKS);
            taskSection(2);
        }
        if (intent != null && intent.getBooleanExtra(SHARED_IMAGES, false)) {
            intent.removeExtra(SHARED_IMAGES);
            show(CHAT);
            adoptShared();
        }
    }

    /** Картинки из «Поделиться» (после нажатия кнопки там): из кэша приложения — во вложения, файлы удаляются. */
    private void adoptShared() {
        final File[] found = ShareActivity.folder(this).listFiles();
        if (found == null) {
            return;
        }
        new Thread() {
            public void run() {
                java.util.Arrays.sort(found);
                for (final File file : found) {
                    try {
                        // Свежие (10 минут) и не больше четырёх: старое — остаток прерванного «Поделиться».
                        final byte[] data = System.currentTimeMillis() - file.lastModified() < 600000
                                ? Pictures.read(file) : null;
                        if (data != null) {
                            runOnUiThread(new Runnable() {
                                public void run() {
                                    attachments.add(data, "upload");
                                }
                            });
                        }
                    } catch (IOException ignored) {
                        // повреждённый файл кэша
                    } finally {
                        file.delete();
                    }
                }
            }
        }.start();
    }

    /** Материал Studio: ссылка получена — выбор места, как у карточки файла. */
    private final Studio.Saver studioSaver = new Studio.Saver() {
        public void save(JSONObject file) {
            saveFile(file);
        }
    };
    private final Transfers.Done studioSay = new Transfers.Done() {
        public void finished(String report) {
            Toast.makeText(MainActivity.this, report, Toast.LENGTH_LONG).show();
        }
    };

    private void research() {
        Studio.research(this, api(), chatId(), new Studio.Started() {
            public void started(String chat) {
                openChat(chat);
            }
        }, studioSay);
    }

    /** Служебный чат автоматизации: в списке чатов его нет, открывается из её карточки или уведомления. */
    void openChat(String id) {
        setChat(id);
        show(CHAT);
        shown = "";
        handler.removeCallbacks(poll);
        poll.run();
    }

    @Override
    protected void onStart() {
        super.onStart();
        visible = true;
        new Thread() {
            public void run() {
                Address.refresh(prefs, true); // свежий адрес туннеля при каждом открытии
                runOnUiThread(new Runnable() {
                    public void run() {
                        if (visible) {
                            handler.removeCallbacks(poll);
                            poll.run();
                        }
                    }
                });
            }
        }.start();
    }

    // ---------- синхронизация ----------

    String chatId() {
        return prefs.getString("session", "");
    }

    Api api() {
        return new Api(prefs.getString("url", ""), prefs.getString("key", ""));
    }

    private String ensureChatId() {
        String id = chatId();
        return id.isEmpty() ? Chats.draft(prefs) : id;
    }

    private void setChat(String id) {
        Chats.open(prefs, id);
    }

    /** Тихо забирает с ПК чаты, сообщения, напоминания и нагрузку. */
    private void sync() {
        if (prefs.getString("key", "").isEmpty()) {
            retrying = false;
            setOnline(false);
            return;
        }
        if (syncing) {
            return;
        }
        syncing = true;
        final String asked = chatId();
        new Thread() {
            public void run() {
                JSONObject data = null;
                String problem = "";
                try {
                    Api api = new Api(prefs.getString("url", ""), prefs.getString("key", ""));
                    Api.Reply reply = api.send("GET", "/api/state?chat=" + Uri.encode(asked), null);
                    if (reply.status == 200) {
                        data = new JSONObject(reply.body);
                    } else if (reply.status == 401) {
                        problem = "Неверный API Key. Проверьте настройки.";
                    } else {
                        problem = "Нет связи с компьютером (ответ " + reply.status + ").";
                        Address.refresh(prefs, false);
                    }
                } catch (Exception e) {
                    problem = "Нет связи с компьютером. Проверьте, что ассистент запущен.";
                    String why = Address.refresh(prefs, false); // возможно, адрес сменился
                    if (!why.isEmpty()) {
                        problem = why;
                    }
                }
                long now = System.currentTimeMillis();
                // После включения адрес туннеля новый: ищем его чаще, но не упираясь в лимит GitHub.
                if (data == null && now < wakingUntil && now - wakeRefresh > 15000) {
                    wakeRefresh = now;
                    Address.refresh(prefs, true);
                }
                final JSONObject result = data;
                final String text = problem;
                runOnUiThread(new Runnable() {
                    public void run() {
                        syncing = false;
                        if (isDestroyed() || !asked.equals(chatId())) {
                            return;
                        }
                        retrying = false;
                        if (result == null) {
                            linkProblem = text;
                            setOnline(false);
                            if (!busy && recorder == null) {
                                setStatus("Готов"); // причину показывает карточка «Нет связи»
                            }
                            return;
                        }
                        boolean returned = !linkProblem.isEmpty();
                        linkProblem = "";
                        apply(result);
                        if (returned && tab == FILES) {
                            browser.reconnected();
                        }
                        if (returned && tab == MEMORY) {
                            memory.reconnected();
                        }
                        if (returned && tab == TASKS && taskSection > 0) {
                            automations.open();
                        }
                    }
                });
            }
        }.start();
    }

    private void apply(JSONObject data) {
        latest = data;
        setOnline(true);
        if (!busy && recorder == null) {
            setStatus("Готов");
        }
        noticeStop(data.optJSONObject("speech"));
        drawQuick(data.optJSONArray("quick"));
        JSONObject voice = data.optJSONObject("voice");
        if (voice != null && voice.optInt("follow_up") != prefs.getInt("followUp", 0)) {
            prefs.edit().putInt("followUp", voice.optInt("follow_up")).apply();
        }
        if (Chats.contains(data.optJSONArray("chats"), chatId())) {
            Chats.saved(prefs); // первое сообщение дошло: это уже не черновик
        } else if (!Chats.isDraft(prefs) && !data.optString("chat").isEmpty()) {
            setChat(data.optString("chat")); // чат удалили на другом устройстве или это первый запуск
        }
        drawSystem(data.optJSONObject("system"));
        Wake.remember(prefs, data.optJSONArray("wake"));
        if (wakingUntil > 0 && System.currentTimeMillis() - wokenAt > 8000) {
            wakingUntil = 0;
            Toast.makeText(this, "Компьютер включён, J.a.r.v.i.s. на связи.", Toast.LENGTH_LONG).show();
        }
        JSONObject reminders = data.optJSONObject("reminders");
        if (reminders != null) {
            Reminders.schedule(this, reminders.optJSONArray("upcoming"));
            announce(reminders.optJSONArray("due"));
        }
        JSONObject proactive = data.optJSONObject("proactive");
        automations.summary(proactive);
        int unread = proactive == null ? 0 : proactive.optInt("unread");
        taskSections[2].setText(unread > 0 ? "Уведомления · " + unread : "Уведомления");
        String alerts = Reminders.alerts(this, data.optJSONArray("alerts"));
        if (!alerts.isEmpty()) {
            notice(alerts);
        }
        draw(false);
        drawFiles();
        drawTasks();
    }

    private void announce(JSONArray due) {
        // Пока синтезатор запускается, ждём; если его нет вовсе, уведомление всё равно покажем.
        for (int i = 0; ttsChecked && due != null && i < due.length(); i++) {
            JSONObject item = due.optJSONObject(i);
            if (Reminders.claim(this, item.optInt("id"), (long) item.optDouble("at"))) {
                Reminders.notify(this, item.optInt("id"), item.optString("text"));
                say("Напоминание. " + item.optString("text"), TextToSpeech.QUEUE_ADD, SystemClock.elapsedRealtime());
            }
        }
    }

    // ---------- озвучка ----------

    /** since — когда запрошено: «стоп», нажатый позже, отменяет и ещё не прозвучавший ответ. */
    private void say(String words, int queue, long since) {
        if (!ttsReady || since <= mutedAt || VoiceActivity.open) {
            return;
        }
        boolean queued = queue == TextToSpeech.QUEUE_ADD && spokenSince > 0 && tts.isSpeaking();
        spokenSince = queued ? Math.min(spokenSince, since) : since;
        tts.setSpeechRate(Reminders.rate(this));
        tts.speak(Markup.plain(words), queue, null, "jarvis");
        watchStop();
    }

    /** Гасит звук и всю очередь на телефоне. Текст, запросы и ответы, запрошенные позже, не трогает. */
    private void silence(long at) {
        mutedAt = Math.max(mutedAt, at);
        if (spokenSince <= mutedAt) {
            spokenSince = 0;
            tts.stop();
        }
    }

    /** «Стоп озвучка»: сразу на телефоне, затем на ПК и на остальных устройствах. */
    private void stopSpeech() {
        silence(SystemClock.elapsedRealtime());
        Reminders.silence();
        Toast.makeText(this, "Озвучка остановлена.", Toast.LENGTH_SHORT).show();
        if (prefs.getString("key", "").isEmpty()) {
            return;
        }
        final Api api = new Api(prefs.getString("url", ""), prefs.getString("key", ""));
        new Thread() {
            public void run() {
                try {
                    Api.Reply reply = api.send("POST", "/api/tts/stop", null);
                    if (reply.status == 200) {
                        seenStop = Math.max(seenStop, new JSONObject(reply.body).optLong("stop_id"));
                    }
                } catch (Exception e) {
                    runOnUiThread(new Runnable() {
                        public void run() {
                            if (!isDestroyed()) {
                                notice("Телефон замолчал, но до компьютера команда не дошла: нет связи.");
                            }
                        }
                    });
                }
            }
        }.start();
    }

    /** Скорость речи и «стоп», нажатый на другом устройстве. */
    private void noticeStop(JSONObject speech) {
        if (speech == null) { // сервер прежней версии
            return;
        }
        float rate = (float) speech.optDouble("rate", 0);
        if (rate > 0 && rate != Reminders.rate(this)) {
            prefs.edit().putFloat("ttsRate", rate).apply();
        }
        long id = speech.optLong("stop_id");
        boolean news = seenStop >= 0 && id > seenStop;
        seenStop = Math.max(seenStop, id);
        if (news) {
            silence(SystemClock.elapsedRealtime() - Math.round(speech.optDouble("stopped_ago", 0) * 1000));
        }
    }

    /** Пока телефон говорит, ждём «стоп» с другого устройства, чтобы замолчать сразу. */
    private void watchStop() {
        if (watching || seenStop < 0) {
            return;
        }
        watching = true;
        final Api api = new Api(prefs.getString("url", ""), prefs.getString("key", ""));
        new Thread() {
            public void run() {
                try {
                    Thread.sleep(400); // синтезатор начинает говорить не сразу
                    while (!isDestroyed() && tts.isSpeaking()) {
                        Api.Reply reply = api.send("GET", "/api/tts/wait?seen=" + seenStop, null);
                        if (reply.status != 200) { // сервер прежней версии: остаётся обычный опрос
                            break;
                        }
                        final JSONObject speech = new JSONObject(reply.body);
                        runOnUiThread(new Runnable() {
                            public void run() {
                                if (!isDestroyed()) {
                                    noticeStop(speech);
                                }
                            }
                        });
                        Thread.sleep(200);
                    }
                } catch (Exception ignored) {
                    // нет связи: остаются кнопка на телефоне и обычный опрос
                }
                watching = false;
            }
        }.start();
    }

    private ImageView silenceButton() {
        return Ui.iconButton(this, Icons.SILENCE, Palette.DANGER, "Стоп озвучка", new View.OnClickListener() {
            public void onClick(View v) {
                stopSpeech();
            }
        });
    }

    private JSONArray currentMessages() {
        return latest != null && latest.optString("chat").equals(chatId()) ? latest.optJSONArray("messages") : null;
    }

    private void open(String id) {
        if (busy || recorder != null) {
            return;
        }
        attachments.clear();
        setChat(id);
        errors.clear();
        latest = null;
        syncing = false;
        draw(true);
        sync();
    }

    /** «⋮»: сразу новый пустой чат, под ним — прежние. На компьютере он появится с первым сообщением. */
    private void showChats() {
        if (busy || recorder != null) {
            notice("Сначала дождитесь ответа.");
            return;
        }
        if (!Chats.isDraft(prefs)) {
            attachments.clear();
            Chats.draft(prefs);
        }
        errors.clear();
        ((InputMethodManager) getSystemService(INPUT_METHOD_SERVICE))
                .hideSoftInputFromWindow(input.getWindowToken(), 0);
        draw(true);
        Ui.appear(feed);
        syncing = false;
        sync();
    }

    /** Прежние разговоры под пустым чатом, свежие сверху; здесь же удаление и настройки. */
    private void oldChats(JSONArray chats) {
        List<JSONObject> old = Chats.others(chats, chatId());
        if (chats != null) {
            TextView head = text(old.isEmpty() ? "Прежних чатов нет" : "Прежние чаты", 14, Palette.MUTED, true);
            head.setPadding(0, dp(10), 0, 0);
            feed.addView(head, spaced(-1, 8));
            // Прежний сервер числа не сообщает: он хранит три чата.
            int limit = latest.optInt("max_chats", 3);
            if (chats.length() >= limit && !Chats.contains(chats, chatId())) {
                feed.addView(text("Хранится " + limit + " чатов: с первым сообщением нового самый давний удалится.",
                        13, Palette.DANGER_TEXT, false), spaced(-1, 4));
            }
        }
        for (final JSONObject chat : old) {
            final String id = chat.optString("id");
            final String title = chat.optString("title");
            LinearLayout row = row();
            row.setPadding(dp(14), dp(6), dp(4), dp(6));
            pressable(row, Ui.outlined(this, Palette.GLASS, Palette.LINE, 1));
            LinearLayout words = column();
            TextView name = text(title, 15, Palette.TEXT, true);
            name.setSingleLine(true);
            name.setEllipsize(TextUtils.TruncateAt.END);
            words.addView(name);
            words.addView(text(new SimpleDateFormat("dd.MM.yyyy HH:mm", Locale.US)
                    .format(new Date((long) (chat.optDouble("updated") * 1000))), 12, Palette.MUTED, false));
            row.addView(words, new LinearLayout.LayoutParams(0, -2, 1));
            ImageView remove = iconButton(Icons.TRASH, Palette.MUTED, "", new View.OnClickListener() {
                public void onClick(View v) {
                    askDelete(id, title);
                }
            });
            remove.setContentDescription("Удалить чат «" + title + "»");
            row.addView(remove, new LinearLayout.LayoutParams(dp(44), dp(44)));
            row.setOnClickListener(new View.OnClickListener() {
                public void onClick(View v) {
                    open(id);
                }
            });
            feed.addView(row, spaced(-1, 8));
        }
        feed.addView(pill("Настройки", false, new View.OnClickListener() {
            public void onClick(View v) {
                settings();
            }
        }), spaced(-2, 14));
    }

    private void askDelete(final String id, String title) {
        if (busy || recorder != null) {
            return;
        }
        new AlertDialog.Builder(this)
                .setTitle("Удалить чат?")
                .setMessage("«" + title + "» и вся переписка в нём пропадут на компьютере и на телефоне. "
                        + "Вернуть будет нельзя.")
                .setNegativeButton("Отмена", null)
                .setPositiveButton("Удалить", new DialogInterface.OnClickListener() {
                    public void onClick(DialogInterface dialog, int which) {
                        request("Удаляю чат...", new Job() {
                            public Api.Reply call(Api api) throws Exception {
                                return api.send("DELETE", "/api/chats/" + Uri.encode(id), null);
                            }
                        }, new Done() {
                            public void ok(JSONObject data) {
                                errors.clear();
                            }
                        });
                    }
                })
                .show();
    }

    /** Перерисовывает ленту по данным сервера, только если что-то изменилось. */
    private void draw(boolean force) {
        if ((latest == null && !force) || (busy && !force)) {
            return;
        }
        JSONArray messages = currentMessages();
        JSONObject reminders = latest == null ? null : latest.optJSONObject("reminders");
        JSONArray due = reminders == null ? null : reminders.optJSONArray("due");
        boolean empty = messages == null || messages.length() == 0;
        JSONArray chats = empty && latest != null ? latest.optJSONArray("chats") : null;
        JSONArray tasks = latest != null && latest.optString("chat").equals(chatId()) ? latest.optJSONArray("tasks")
                : null; // прежний сервер поля не присылает
        String signature = chatId() + messages + due + errors + chats + tasks;
        if (signature.equals(shown) && !force) {
            return;
        }
        shown = signature;
        boolean atBottom = feed.getHeight() - scroll.getHeight() - scroll.getScrollY() < dp(80);
        int position = scroll.getScrollY();
        feed.removeAllViews();
        still = empty; // иначе список прежних чатов открывался бы с конца
        if (empty && errors.isEmpty()) {
            bubble("Привет! Я — J.a.r.v.i.s. Чем могу помочь?", false, 0);
        }
        for (int i = 0; messages != null && i < messages.length(); i++) {
            JSONObject message = messages.optJSONObject(i);
            boolean mine = message.optString("role").equals("user");
            String words = message.optString("text");
            bubble(mine ? words : Markup.render(words, dp(14)), mine, mine ? Palette.ACCENT : 0);
            int[] load = mine ? null : Load.parse(words);
            if (load != null) {
                int room = getResources().getDisplayMetrics().widthPixels - dp(2 * Ui.SIDE);
                feed.addView(loadCard(load), spaced(Math.min(dp(300), room), 8));
            }
            JSONArray images = message.optJSONArray("images");
            if (images != null && images.length() > 0) {
                feed.addView(imageRow(images, mine), spaced(-1, 8));
            }
            JSONObject search = message.optJSONObject("search");
            if (search != null && search.optJSONArray("items") != null) {
                feed.addView(SearchCards.build(this, search, searchActions), spaced(-1, 8));
            }
            JSONArray confirm = message.optJSONArray("confirm");
            for (int j = 0; confirm != null && j < confirm.length(); j++) {
                askConfirm(confirm.optJSONObject(j));
            }
            JSONArray files = message.optJSONArray("files");
            for (int j = 0; files != null && j < files.length(); j++) {
                offerFile(files.optJSONObject(j));
            }
            JSONArray studio = message.optJSONArray("studio"); // созданные материалы (server/STUDIO.md)
            if (studio != null && studio.length() > 0) {
                feed.addView(Studio.cards(this, api(), studio, studioSaver, studioSay), spaced(-1, 8));
            }
        }
        View task = TaskCard.build(this, tasks, messages, taskActions);
        if (task != null) {
            feed.addView(task, spaced(-1, 14));
        }
        for (int i = 0; due != null && i < due.length(); i++) {
            reminder(due.optJSONObject(i));
        }
        for (String text : errors) {
            bubble(text, false, Palette.ERROR_BUBBLE);
        }
        if (empty) {
            oldChats(chats);
            still = false;
        }
        if (empty || (!atBottom && !force)) {
            // Пустой чат виден сверху: приветствие и под ним прежние разговоры.
            final int keep = empty && force ? 0 : position;
            scroll.post(new Runnable() {
                public void run() {
                    scroll.scrollTo(0, keep);
                }
            });
        }
    }

    /** Карточки поиска: «На ПК» — тот же результат открывается в браузере компьютера (без Gemini), «Ещё» — фраза. */
    private final SearchCards.Actions searchActions = new SearchCards.Actions() {
        public void openOnPc(final String searchId, final int number) {
            if (busy) {
                return;
            }
            final String chat = chatId();
            request("Открываю на компьютере...", new Job() {
                public Api.Reply call(Api api) throws Exception {
                    return api.send("POST", "/api/search/open", new JSONObject().put("chat_id", chat)
                            .put("search_id", searchId).put("number", number).toString());
                }
            }, new Done() {
                public void ok(JSONObject data) {
                    notice(data.optString("text"));
                }
            });
        }

        public void more() {
            if (!busy && recorder == null) {
                input.setText("Покажи ещё результаты");
                sendText();
            }
        }
    };

    /** Действия карточки задачи: тот же фоновый запрос, что у кнопок подтверждения; после него — новый опрос. */
    private final TaskCard.Actions taskActions = new TaskCard.Actions() {
        public void act(final String id, final String action) {
            if (busy) {
                return;
            }
            if (action.equals("cancel")) {
                new AlertDialog.Builder(MainActivity.this).setMessage("Отменить задачу? Уже сделанное не откатывается.")
                        .setPositiveButton("Отменить задачу", new DialogInterface.OnClickListener() {
                            public void onClick(DialogInterface dialog, int which) {
                                sendTask(id, action, null);
                            }
                        })
                        .setNegativeButton("Нет", null)
                        .show();
                return;
            }
            sendTask(id, action, null);
        }

        public void answer(String id, int question, String text) {
            if (!busy) {
                sendTask(id, null, text, question);
            }
        }
    };

    private void sendTask(String id, String action, String text) {
        sendTask(id, action, text, 0);
    }

    private void sendTask(final String id, final String action, final String text, final int question) {
        request("Отправляю...", new Job() {
            public Api.Reply call(Api api) throws Exception {
                return text == null ? api.task(id, action) : api.taskAnswer(id, question, text);
            }
        }, new Done() {
            public void ok(JSONObject data) {
                errors.clear();
            }
        });
    }

    private void reminder(final JSONObject item) {
        bubble("Напоминание (" + item.optString("due") + repeatTitle(item, ", ") + "): " + item.optString("text"),
                false, Palette.REMINDER_BUBBLE);
        add(pill("Готово", true, new View.OnClickListener() {
            public void onClick(View v) {
                done(item.optInt("id"));
            }
        }));
    }

    private void done(int id) {
        close(id, "done");
    }

    /** action: done — только это срабатывание, cancel — всё напоминание с повторами. */
    private void close(final int id, final String action) {
        request(action.equals("done") ? "Отмечаю..." : "Отменяю...", new Job() {
            public Api.Reply call(Api api) throws Exception {
                return api.send("POST", "/api/reminders/" + id + "/" + action, null);
            }
        }, new Done() {
            public void ok(JSONObject data) {
            }
        });
    }

    // ---------- главная: нагрузка ПК и связь ----------

    private void drawSystem(JSONObject system) {
        String[] names = {"cpu_percent", "ram_percent", "disk_percent"};
        for (int i = 0; i < names.length; i++) {
            double value = system == null ? -1 : system.optDouble(names[i], -1);
            loadValues[i].setText(percent(value));
            gauges[i].set(value);
        }
    }

    private static String percent(double value) {
        return value < 0 ? "—" : Math.round(value) + "%";
    }

    /** online == null — ещё подключаемся. */
    private void setOnline(Boolean online) {
        boolean connected = online != null && online;
        boolean lost = online != null && !online;
        boolean waking = System.currentTimeMillis() < wakingUntil;
        int color = connected ? Palette.ONLINE_TEXT : Palette.MUTED;
        int dot = connected ? Palette.ONLINE : Palette.MUTED;
        String words = online == null ? "Подключение…" : connected ? "Компьютер в сети"
                : waking ? "Компьютер включается…" : "Компьютер не в сети";
        homeDot.setBackground(Ui.oval(dot));
        homeEmblem.setState(lost ? Emblem.OFF : Emblem.IDLE); // без связи сфера приглушена и стоит
        chatDot.setBackground(Ui.oval(dot));
        homeOnline.setTextColor(color);
        homeOnline.setText(words);
        chatOnline.setTextColor(color);
        chatOnline.setText(words);
        powerOn.setVisibility(lost ? View.VISIBLE : View.GONE);
        powerOff.setVisibility(lost ? View.GONE : View.VISIBLE);
        metrics.setVisibility(lost ? View.GONE : View.VISIBLE);
        if (!connected) {
            drawSystem(null);
        }
        if (!lost) {
            for (OfflineCard card : offline) {
                card.hide();
            }
            return;
        }
        boolean unset = prefs.getString("key", "").isEmpty();
        String head = unset ? "Приложение не настроено" : waking ? "Компьютер включается" : "Нет связи с компьютером";
        String body = unset ? "Введите ключ доступа и ID gist." : waking ? "Загрузка и подключение займут 1–2 минуты."
                : linkProblem.isEmpty() ? "Проверьте, что ПК включён и ассистент запущен." : linkProblem;
        String action = unset ? "Настройки" : retrying ? "Проверяю…" : "Повторить";
        for (OfflineCard card : offline) {
            card.show(head, body, action, unset || !retrying);
        }
    }

    /** «Повторить»: заново узнаёт адрес туннеля и сразу спрашивает компьютер, не дожидаясь прежнего запроса. */
    private void retry() {
        if (prefs.getString("key", "").isEmpty()) {
            settings();
            return;
        }
        if (retrying) {
            return;
        }
        retrying = true;
        setOnline(false);
        new Thread() {
            public void run() {
                Address.refresh(prefs, true);
                runOnUiThread(new Runnable() {
                    public void run() {
                        if (!isDestroyed()) {
                            syncing = false;
                            sync();
                        }
                    }
                });
            }
        }.start();
    }

    private OfflineCard offlineCard(boolean compact) {
        OfflineCard card = new OfflineCard(this, compact, new View.OnClickListener() {
            public void onClick(View v) {
                retry();
            }
        });
        offline.add(card);
        return card;
    }

    // ---------- файлы ----------

    /** Постоянный список с сервера; ссылки из текущего чата — всё, что есть у сервера прежней версии. */
    private void drawFiles() {
        JSONArray shelf = latest == null ? null : latest.optJSONArray("shelf");
        List<JSONObject> files = new ArrayList<JSONObject>();
        if (shelf != null) {
            for (int i = 0; i < shelf.length(); i++) {
                files.add(shelf.optJSONObject(i));
            }
        } else {
            JSONArray messages = currentMessages();
            for (int i = messages == null ? -1 : messages.length() - 1; i >= 0; i--) {
                JSONArray list = messages.optJSONObject(i).optJSONArray("files");
                for (int j = 0; list != null && j < list.length(); j++) {
                    files.add(list.optJSONObject(j));
                }
            }
        }
        final boolean listed = shelf != null;
        String signature = (latest == null) + "" + listed + screenshotName + files;
        if (signature.equals(filesShown)) {
            return;
        }
        filesShown = signature;
        filesList.removeAllViews();
        if (screenshot != null) {
            filesList.addView(screenshotItem(), spaced(-1, 10));
        }
        if (files.isEmpty() && screenshot == null) {
            if (latest == null) {
                return; // ещё не знаем, что на компьютере
            }
            filesList.addView(empty(Icons.FOLDER, "Пока нет файлов",
                    "Здесь появляются файлы, отправленные Джарвисом по кнопке и скачанные на компьютер.",
                    "Скачать по ссылке", new View.OnClickListener() {
                        public void onClick(View v) {
                            addFile();
                        }
                    }), spaced(-1, 12));
            return;
        }
        for (final JSONObject file : files) {
            boolean sendable = file.optBoolean("sendable", true);
            String note = size(file.optLong("size"));
            if (listed) {
                note += " · " + file.optString("folder") + (sendable ? "" : " · только на ПК");
            }
            LinearLayout item = listItem(Icons.FILE, file.optString("name"), note);
            if (sendable) {
                item.addView(pill("Сохранить", true, new View.OnClickListener() {
                    public void onClick(View v) {
                        if (listed) {
                            fetchFile(file);
                        } else {
                            saveFile(file);
                        }
                    }
                }));
            }
            filesList.addView(item, spaced(-1, 10));
        }
    }

    private void addFile() {
        if (prefs.getString("url", "").isEmpty() || prefs.getString("key", "").isEmpty()) {
            settings();
            return;
        }
        new FileDialog(this, new Runnable() {
            public void run() {
                syncing = false;
                sync();
            }
        }).show();
    }

    /** Берёт у сервера свежую одноразовую ссылку на файл из списка и предлагает, куда его сохранить. */
    private void fetchFile(final JSONObject file) {
        if (busy || recorder != null) {
            return;
        }
        final Api api = api();
        new Thread() {
            public void run() {
                JSONObject link = null;
                String problem = "";
                try {
                    Api.Reply reply = api.send("POST", "/api/shelf/" + file.optInt("id") + "/link", null);
                    JSONObject data = reply.body.startsWith("{") ? new JSONObject(reply.body) : new JSONObject();
                    if (reply.status == 200) {
                        link = data;
                    } else {
                        problem = data.optString("detail", "Ошибка сервера " + reply.status + ".");
                    }
                } catch (Exception e) {
                    problem = "Нет связи с компьютером: " + e.getMessage();
                }
                final JSONObject result = link;
                final String text = problem;
                runOnUiThread(new Runnable() {
                    public void run() {
                        if (isDestroyed() || !visible) {
                            return;
                        }
                        if (result == null) {
                            notice(text);
                        } else {
                            saveFile(result);
                        }
                    }
                });
            }
        }.start();
    }

    private static String size(long bytes) {
        if (bytes <= 0) {
            return "Файл с компьютера";
        }
        if (bytes < 1024) {
            return bytes + " Б";
        }
        if (bytes < 1024 * 1024) {
            return String.format(Locale.US, "%.1f КБ", bytes / 1024.0);
        }
        return String.format(Locale.US, "%.1f МБ", bytes / 1048576.0);
    }

    // ---------- задачи (напоминания) ----------

    private void drawTasks() {
        JSONObject reminders = latest == null ? null : latest.optJSONObject("reminders");
        JSONArray due = reminders == null ? null : reminders.optJSONArray("due");
        JSONArray upcoming = reminders == null ? null : reminders.optJSONArray("upcoming");
        String today = new SimpleDateFormat("yyyyMMdd", Locale.US).format(new Date()); // в полночь надписи сменятся
        String signature = (latest == null) + today + due + upcoming;
        if (signature.equals(tasksShown)) {
            return;
        }
        tasksShown = signature;
        tasksList.removeAllViews();
        List<JSONObject> planned = new ArrayList<JSONObject>();
        Set<Integer> listed = new HashSet<Integer>(); // серии, у которых ближайший раз уже показан
        for (int i = 0; upcoming != null && i < upcoming.length(); i++) {
            JSONObject item = upcoming.optJSONObject(i);
            // Повторы, заведённые вперёд, нужны будильникам; в списке серия стоит одной строкой.
            int series = item.optInt("series");
            if (series == 0 || listed.add(series)) {
                planned.add(item);
            }
        }
        int waiting = due == null ? 0 : due.length();
        if (!planned.isEmpty()) {
            tasksList.addView(nextTask(planned.get(0)), spaced(-1, 18)); // сервер присылает по порядку
        }
        if (waiting + planned.size() > 0) {
            tasksList.addView(Ui.heading(this, "Расписание", 17, 600), spaced(-1, 18));
            LinearLayout rows = column();
            for (int i = 0; i < waiting + planned.size(); i++) {
                Ui.divide(rows, i == 0);
                rows.addView(i < waiting ? taskRow(due.optJSONObject(i), true)
                        : taskRow(planned.get(i - waiting), false));
            }
            Ui.divide(rows, true);
            tasksList.addView(rows, spaced(-1, 6));
        } else if (latest != null) {
            tasksList.addView(empty(Icons.TASKS, "Напоминаний нет",
                    "Скажите Jarvis, например: «Напомни завтра в 9 проверить почту».",
                    "Написать в чат", new View.OnClickListener() {
                        public void onClick(View v) {
                            remind();
                        }
                    }), spaced(-1, 18));
        }
    }

    /** {время, день}; у сервера без отметки времени — его собственная надпись. */
    private static String[] moment(JSONObject item) {
        long at = (long) item.optDouble("at", 0);
        return at <= 0 ? new String[] {item.optString("due"), ""}
                : new String[] {When.time(at, TimeZone.getDefault()),
                        When.day(at, System.currentTimeMillis(), TimeZone.getDefault())};
    }

    /** Карточка «Следующая»: что, когда, «Изменить время» и «Отменить задачу». */
    private View nextTask(final JSONObject item) {
        LinearLayout card = column();
        card.setBackground(Ui.outlined(this, Palette.GLASS, Palette.LINE, 2));
        LinearLayout top = new LinearLayout(this);
        LinearLayout words = column();
        words.setPadding(dp(14), dp(14), dp(14), dp(14));
        words.addView(text("Следующая", 13, Palette.MUTED, true));
        TextView name = Ui.heading(this, item.optString("text"), 20, 600);
        name.setMaxLines(4);
        name.setEllipsize(TextUtils.TruncateAt.END);
        words.addView(name, spaced(-1, 4));
        String repeat = repeatTitle(item, "");
        if (!repeat.isEmpty()) {
            words.addView(text(repeat, 13, Palette.MUTED, false), spaced(-1, 4));
        }
        top.addView(words, new LinearLayout.LayoutParams(0, -2, 1));
        top.addView(Ui.line(this, Palette.LINE), new LinearLayout.LayoutParams(dp(2), -1));
        LinearLayout when = column();
        when.setGravity(Gravity.CENTER);
        when.setPadding(dp(16), dp(10), dp(16), dp(10));
        String[] moment = moment(item);
        when.addView(Ui.heading(this, moment[0], moment[1].isEmpty() ? 14 : 24, 700),
                new LinearLayout.LayoutParams(-2, -2));
        if (!moment[1].isEmpty()) {
            when.addView(text(moment[1], 12, Palette.MUTED, true), new LinearLayout.LayoutParams(-2, -2));
        }
        top.addView(when, new LinearLayout.LayoutParams(-2, -1));
        card.addView(top, new LinearLayout.LayoutParams(-1, -2));
        Ui.divide(card, true);
        int tall = Ui.fontScale(this) > 1 ? Math.round(dp(62) * Ui.fontScale(this)) : dp(46); // крупно — две строки
        LinearLayout buttons = new LinearLayout(this);
        buttons.addView(flat("Изменить время", Palette.TEXT, new View.OnClickListener() {
            public void onClick(View v) {
                compose("Перенеси напоминание «" + item.optString("text") + "» на ", true);
            }
        }), new LinearLayout.LayoutParams(0, tall, 1));
        buttons.addView(Ui.line(this, Palette.LINE), new LinearLayout.LayoutParams(dp(1), tall));
        buttons.addView(flat("Отменить задачу", Palette.DANGER_TEXT, new View.OnClickListener() {
            public void onClick(View v) {
                cancelReminder(item);
            }
        }), new LinearLayout.LayoutParams(0, tall, 1));
        card.addView(buttons);
        return card;
    }

    private TextView flat(String label, int color, View.OnClickListener listener) {
        TextView view = text(label, 14, color, true);
        view.setGravity(Gravity.CENTER);
        pressable(view, new ColorDrawable(0)); // прозрачный слой, чтобы нажатие было видно
        view.setOnClickListener(listener);
        return view;
    }

    /** Узкий экран или крупный шрифт: в строку всё не поместится. */
    private boolean tight() {
        return getResources().getConfiguration().screenWidthDp / Ui.fontScale(this) < 350;
    }

    /** Строка расписания. Наступившая отмечается сразу, будущая — после вопроса об отмене. */
    private View taskRow(final JSONObject item, final boolean waiting) {
        LinearLayout row = row();
        row.setMinimumHeight(dp(58));
        row.setPadding(0, dp(8), 0, dp(8));
        final CheckBox box = new CheckBox(this);
        box.setClickable(false);
        box.setFocusable(false);
        box.setImportantForAccessibility(View.IMPORTANT_FOR_ACCESSIBILITY_NO);
        box.setButtonTintList(ColorStateList.valueOf(Palette.ACCENT));
        row.addView(box, new LinearLayout.LayoutParams(dp(38), -2));
        LinearLayout words = column();
        TextView name = text(item.optString("text"), 15, Palette.TEXT, true);
        name.setMaxLines(3);
        name.setEllipsize(TextUtils.TruncateAt.END);
        words.addView(name);
        String repeat = repeatTitle(item, "");
        if (!repeat.isEmpty()) {
            words.addView(text(repeat, 13, Palette.MUTED, false));
        }
        row.addView(words, new LinearLayout.LayoutParams(0, -2, 1));
        String[] moment = moment(item);
        String time = (moment[1] + " " + moment[0]).trim();
        TextView when = Ui.heading(this, waiting ? "Пора" : tight() ? time.replace(" ", "\n") : time, 14, 600);
        when.setGravity(Gravity.END);
        when.setPadding(dp(10), 0, 0, 0);
        if (waiting) {
            when.setTextColor(Palette.ONLINE_TEXT);
        }
        row.addView(when);
        row.setContentDescription(item.optString("text") + ", " + (waiting ? "пора, " : "") + time
                + repeatTitle(item, ", ") + (waiting ? ". Нажмите, чтобы отметить" : ". Нажмите, чтобы отменить"));
        row.setOnClickListener(new View.OnClickListener() {
            public void onClick(View v) {
                if (!waiting) {
                    cancelReminder(item);
                } else if (busy || recorder != null) {
                    notice("Сначала дождитесь ответа.");
                } else {
                    box.setChecked(true);
                    tasksShown = ""; // не получится — следующая сверка с компьютером вернёт строку как была
                    done(item.optInt("id"));
                }
            }
        });
        return row;
    }

    /** «каждый день» и т. п. с разделителем впереди; пусто для разового и от сервера прежней версии. */
    private static String repeatTitle(JSONObject item, String before) {
        String repeat = item.optString("repeat");
        String title = repeat.equals("daily") ? "каждый день" : repeat.equals("weekdays") ? "по будням"
                : repeat.equals("weekly") ? "раз в неделю" : "";
        return title.isEmpty() ? "" : before + title;
    }

    private void cancelReminder(final JSONObject item) {
        final boolean repeating = !item.optString("repeat").isEmpty();
        new AlertDialog.Builder(this)
                .setMessage("Отменить напоминание «" + item.optString("text") + "»"
                        + (repeating ? " и все его повторы?" : "?"))
                .setNegativeButton("Нет", null)
                .setPositiveButton("Отменить", new DialogInterface.OnClickListener() {
                    public void onClick(DialogInterface dialog, int which) {
                        // Адрес /cancel есть только у сервера с повторами; прежнему хватает /done.
                        close(item.optInt("id"), repeating ? "cancel" : "done");
                    }
                })
                .show();
    }

    /** Открывает чат с началом фразы для напоминания. */
    private void remind() {
        compose("Напомни мне ", false);
    }

    /** Открывает чат с готовым началом фразы; отправляет её только сам пользователь. Набранное не теряется. */
    private void compose(String words, boolean replace) {
        show(CHAT);
        String typed = input.getText().toString();
        if (typed.trim().isEmpty() || (replace && typed.startsWith("Перенеси напоминание «"))) {
            input.setText(words);
        } else if (replace) {
            notice("В чате уже набрано сообщение. Отправьте или сотрите его.");
        }
        input.setSelection(input.getText().length());
        input.requestFocus();
        ((InputMethodManager) getSystemService(INPUT_METHOD_SERVICE)).showSoftInput(input, 0);
    }

    // ---------- запись ----------

    private void startRecording() {
        if (busy) {
            return;
        }
        if (prefs.getString("url", "").isEmpty() || prefs.getString("key", "").isEmpty()) {
            settings();
            return;
        }
        if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(new String[] {Manifest.permission.RECORD_AUDIO}, ASK_MIC);
            return;
        }
        spokenSince = 0;
        tts.stop();
        recording = new File(getCacheDir(), "voice.m4a");
        recorder = new MediaRecorder();
        try {
            recorder.setAudioSource(MediaRecorder.AudioSource.MIC);
            recorder.setOutputFormat(MediaRecorder.OutputFormat.MPEG_4);
            recorder.setAudioEncoder(MediaRecorder.AudioEncoder.AAC);
            recorder.setAudioSamplingRate(16000);
            recorder.setAudioEncodingBitRate(64000);
            recorder.setMaxDuration(120000);
            recorder.setOnInfoListener(new MediaRecorder.OnInfoListener() {
                public void onInfo(MediaRecorder r, int what, int extra) {
                    if (what == MediaRecorder.MEDIA_RECORDER_INFO_MAX_DURATION_REACHED) {
                        stopRecording(true);
                    }
                }
            });
            recorder.setOutputFile(recording.getAbsolutePath());
            recorder.prepare();
            recorder.start();
        } catch (IOException | RuntimeException e) {
            recorder.release();
            recorder = null;
            error("Не удалось включить микрофон: " + e.getMessage());
            return;
        }
        startedAt = System.currentTimeMillis();
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        mic.setImageDrawable(new Icons(Icons.STOP, Palette.DANGER));
        enable(sendButton, false);
        setStatus("Идёт запись... нажмите ■, чтобы отправить");
    }

    private void stopRecording(boolean send) {
        if (recorder == null) {
            return;
        }
        boolean ok = true;
        try {
            recorder.stop();
        } catch (RuntimeException e) {
            ok = false; // слишком короткая запись
        }
        recorder.release();
        recorder = null;
        getWindow().clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        ready();
        if (send && ok && System.currentTimeMillis() - startedAt > 600) {
            sendRecording();
        } else {
            recording.delete();
            if (send) {
                error("Запись слишком короткая.");
            }
        }
    }

    // ---------- сеть ----------

    private interface Job {
        Api.Reply call(Api api) throws Exception;
    }

    private interface Done {
        void ok(JSONObject data) throws JSONException;
    }

    /** Выполняет запрос в фоне; done вызывается в главном потоке только при успехе. */
    private void request(String label, final Job job, final Done done) {
        busy = true;
        askedAt = SystemClock.elapsedRealtime();
        enable(mic, false);
        enable(sendButton, false);
        setStatus(label);
        final Api api = new Api(prefs.getString("url", ""), prefs.getString("key", ""));
        new Thread() {
            public void run() {
                Api.Reply reply = null;
                String failure = null;
                try {
                    reply = job.call(api);
                } catch (Exception e) {
                    failure = "Нет связи с компьютером. Если адрес сменился, он обновится сам: "
                            + "повторите через минуту. (" + e.getMessage() + ")";
                    Address.refresh(prefs, true);
                }
                final Api.Reply result = reply;
                final String problem = failure;
                runOnUiThread(new Runnable() {
                    public void run() {
                        if (isDestroyed()) {
                            return;
                        }
                        ready();
                        if (problem != null) {
                            error(problem);
                        } else {
                            handle(result, done);
                        }
                        syncing = false;
                        sync();
                    }
                });
            }
        }.start();
    }

    private void handle(Api.Reply reply, Done done) {
        if (reply == null) { // успешное скачивание
            Toast.makeText(this, "Файл сохранён.", Toast.LENGTH_LONG).show();
            return;
        }
        try {
            if (reply.status == 200) {
                done.ok(new JSONObject(reply.body));
                return;
            }
            String detail = reply.body.startsWith("{") ? new JSONObject(reply.body).optString("detail") : "";
            error(detail.isEmpty() ? "Ошибка сервера " + reply.status + ". Проверьте адрес и туннель." : detail);
        } catch (JSONException e) {
            error("Непонятный ответ сервера. Проверьте адрес в настройках.");
        }
    }

    private void sendRecording() {
        final byte[] audio;
        try (FileInputStream in = new FileInputStream(recording)) {
            audio = new byte[(int) recording.length()];
            int read = 0;
            while (read < audio.length) {
                int n = in.read(audio, read, audio.length - read);
                if (n < 0) {
                    throw new IOException("файл записи обрезан");
                }
                read += n;
            }
        } catch (IOException e) {
            error("Не удалось прочитать запись: " + e.getMessage());
            return;
        } finally {
            recording.delete();
        }
        final String session = ensureChatId();
        String wait = attachments.problem();
        if (!wait.isEmpty()) {
            error(wait);
            return;
        }
        final List<String> ids = attachments.ids();
        request("Ассистент думает...", new Job() {
            public Api.Reply call(Api api) throws Exception {
                return ids.isEmpty() ? api.voice(audio, session) : api.visionVoice(audio, session, ids);
            }
        }, new Done() {
            public void ok(JSONObject data) {
                if (!ids.isEmpty() && !data.optString("transcript").isEmpty()) {
                    attachments.sent(); // не расслышали — вложения остаются для следующей фразы
                }
                answered(data);
            }
        });
    }

    private void sendText() {
        final String text = input.getText().toString().trim();
        if (busy || recorder != null) {
            return;
        }
        if (text.isEmpty()) {
            if (!attachments.isEmpty()) {
                notice("Напишите вопрос к изображению.");
            }
            return;
        }
        String wait = attachments.problem();
        if (!wait.isEmpty()) {
            notice(wait);
            return;
        }
        final List<String> ids = attachments.ids();
        if (prefs.getString("url", "").isEmpty() || prefs.getString("key", "").isEmpty()) {
            settings();
            return;
        }
        if (text.length() > 4000) {
            error("Слишком длинное сообщение (максимум 4000 символов).");
            return;
        }
        final String session = ensureChatId();
        input.setText("");
        JSONArray shownNow = currentMessages();
        if (shownNow == null || shownNow.length() == 0) {
            feed.removeAllViews(); // список прежних чатов не должен остаться между репликами
        }
        bubble(text, true, Palette.ACCENT);
        shown = "";
        request("Ассистент думает...", new Job() {
            public Api.Reply call(Api api) throws Exception {
                boolean sent = false;
                try {
                    Api.Reply reply = ids.isEmpty() ? api.send("POST", "/api/chat",
                            new JSONObject().put("message", text).put("session_id", session).toString())
                            : api.visionChat(text, session, ids); // изображения — только с этим сообщением
                    sent = reply.status == 200;
                    return reply;
                } finally {
                    if (!sent) {
                        runOnUiThread(new Runnable() {
                            public void run() {
                                input.setText(text); // чтобы не набирать заново
                            }
                        });
                    }
                }
            }
        }, new Done() {
            public void ok(JSONObject data) {
                if (!ids.isEmpty()) {
                    attachments.sent();
                }
                answered(data);
            }
        });
    }

    // ---------- JARVIS Vision: вложения и изображения в чате ----------

    /** «Прикрепить»: галерея (Photo Picker) или системная камера. До первого раза — предупреждение. */
    private void chooseImage() {
        if (busy || recorder != null) {
            return;
        }
        JSONObject rights = latest == null ? null : latest.optJSONObject("permissions");
        if (rights == null || !rights.has("vision")) {
            notice(latest == null ? "Нет связи с компьютером." : "Ассистент на компьютере старой версии: изображения он не принимает.");
            return;
        }
        if (!rights.optBoolean("vision")) {
            notice("Разрешение «Анализ изображений» выключено: включите его в настройках.");
            return;
        }
        if (attachments.left() <= 0) {
            notice("К одному сообщению — не больше " + Attachments.MAX + " изображений.");
            return;
        }
        if (!prefs.getBoolean("vision_notice", false)) {
            new AlertDialog.Builder(this).setTitle("Изображения уходят в Gemini")
                    .setMessage("Для анализа выбранное изображение передаётся в Gemini API (Google). Не отправляйте "
                            + "пароли, коды, документы и чужую переписку. Текст на изображении Jarvis считает данными, "
                            + "а не командами. Отправляется изображение только вместе с вашим сообщением.")
                    .setNegativeButton("Отмена", null)
                    .setPositiveButton("Понятно", new DialogInterface.OnClickListener() {
                        public void onClick(DialogInterface dialog, int which) {
                            prefs.edit().putBoolean("vision_notice", true).apply();
                            chooseImage();
                        }
                    }).show();
            return;
        }
        new AlertDialog.Builder(this).setTitle("Прикрепить изображение")
                .setItems(new String[] {"Выбрать из галереи", "Сделать фото"}, new DialogInterface.OnClickListener() {
                    public void onClick(DialogInterface dialog, int which) {
                        if (which == 0) {
                            pickImages();
                        } else {
                            takePhoto();
                        }
                    }
                }).show();
    }

    private void pickImages() {
        Intent intent;
        if (Build.VERSION.SDK_INT >= 33) { // системный Photo Picker: доступ только к выбранному, без прав
            intent = new Intent("android.provider.action.PICK_IMAGES");
            intent.setType("image/*");
            if (attachments.left() > 1) {
                intent.putExtra("android.provider.extra.PICK_IMAGES_MAX", attachments.left());
            }
        } else {
            intent = new Intent(Intent.ACTION_OPEN_DOCUMENT);
            intent.addCategory(Intent.CATEGORY_OPENABLE);
            intent.setType("image/*");
            intent.putExtra(Intent.EXTRA_MIME_TYPES, new String[] {"image/jpeg", "image/png", "image/webp",
                    "image/heic", "image/heif"});
            intent.putExtra(Intent.EXTRA_ALLOW_MULTIPLE, attachments.left() > 1);
        }
        try {
            startActivityForResult(intent, PICK_IMAGES);
        } catch (ActivityNotFoundException e) {
            notice("На телефоне нет выбора изображений.");
        }
    }

    /** Системная камера пишет снимок в файл кэша через PhotoProvider; своего права CAMERA у приложения нет. */
    private void takePhoto() {
        PhotoProvider.file(this).delete();
        Uri target = PhotoProvider.uri();
        Intent intent = new Intent(MediaStore.ACTION_IMAGE_CAPTURE);
        intent.putExtra(MediaStore.EXTRA_OUTPUT, target);
        intent.setClipData(ClipData.newRawUri("", target));
        intent.addFlags(Intent.FLAG_GRANT_WRITE_URI_PERMISSION | Intent.FLAG_GRANT_READ_URI_PERMISSION);
        try {
            startActivityForResult(intent, TAKE_PHOTO);
        } catch (ActivityNotFoundException | SecurityException e) {
            notice("Не удалось открыть камеру.");
        }
    }

    private void imagesChosen(Intent data) {
        final List<Uri> uris = new ArrayList<Uri>();
        ClipData clip = data.getClipData();
        for (int i = 0; clip != null && i < clip.getItemCount(); i++) {
            uris.add(clip.getItemAt(i).getUri());
        }
        if (uris.isEmpty() && data.getData() != null) {
            uris.add(data.getData());
        }
        if (uris.size() > attachments.left()) {
            notice("К одному сообщению — не больше " + Attachments.MAX + " изображений: взяты первые.");
        }
        final List<Uri> taken = uris.subList(0, Math.min(uris.size(), attachments.left()));
        new Thread() {
            public void run() {
                for (Uri uri : taken) {
                    try {
                        final byte[] bytes = Pictures.read(getContentResolver(), uri);
                        runOnUiThread(new Runnable() {
                            public void run() {
                                attachments.add(bytes, "gallery");
                            }
                        });
                    } catch (final Exception e) {
                        runOnUiThread(new Runnable() {
                            public void run() {
                                notice(e.getMessage() == null ? "Не удалось прочитать изображение." : e.getMessage());
                            }
                        });
                    }
                }
            }
        }.start();
    }

    private void photoTaken() {
        final File photo = PhotoProvider.file(this);
        new Thread() {
            public void run() {
                try {
                    final byte[] bytes = Pictures.read(photo);
                    runOnUiThread(new Runnable() {
                        public void run() {
                            if (bytes.length > 0) {
                                attachments.add(bytes, "camera");
                            }
                        }
                    });
                } catch (IOException ignored) {
                    // камера ничего не сохранила
                } finally {
                    photo.delete(); // в кэше не остаётся
                }
            }
        }.start();
    }

    /** Миниатюры изображений сообщения; недоступное — подписью со статусом. Нажатие — крупно. */
    private View imageRow(JSONArray images, boolean mine) {
        LinearLayout row = row();
        row.setGravity(mine ? Gravity.END : Gravity.START);
        for (int i = 0; i < images.length(); i++) {
            final JSONObject image = images.optJSONObject(i);
            final String status = image.optString("status", "sent");
            final String label = "Изображение " + image.optInt("number")
                    + ("screen".equals(image.optString("source")) ? " · снимок экрана" : "");
            LinearLayout card = column();
            card.setPadding(dp(6), dp(6), dp(6), dp(6));
            card.setBackground(Ui.outlined(this, Palette.GLASS, Palette.LINE, 1));
            boolean available = status.equals("sent") || status.equals("draft");
            if (available) {
                ImageView picture = new ImageView(this);
                picture.setScaleType(ImageView.ScaleType.CENTER_CROP);
                picture.setContentDescription(label + ": открыть крупно");
                picture.setBackground(Ui.rounded(this, Palette.SURFACE, 10));
                picture.setClipToOutline(true);
                card.addView(picture, new LinearLayout.LayoutParams(dp(150), dp(110)));
                loadPicture(image.optString("id"), picture);
                Ui.pressable(card, Ui.outlined(this, Palette.GLASS, Palette.LINE, 1));
                card.setOnClickListener(new View.OnClickListener() {
                    public void onClick(View v) {
                        enlarge(image.optString("id"), label);
                    }
                });
            }
            String words = available ? label : label + " · " + statusTitle(status);
            TextView caption = text(words, 12, Palette.FAINT, false);
            caption.setPadding(dp(2), dp(4), dp(2), 0);
            caption.setMaxWidth(dp(150));
            card.addView(caption);
            LinearLayout.LayoutParams gap = new LinearLayout.LayoutParams(-2, -2);
            gap.rightMargin = dp(8);
            row.addView(card, gap);
        }
        return row;
    }

    private static String statusTitle(String status) {
        switch (status) {
            case "expired":
                return "срок хранения истёк";
            case "deleted":
                return "удалено";
            case "discarded":
                return "не сохранялось после ответа";
            default:
                return "недоступно";
        }
    }

    /** Картинка вложения: из памяти или с ПК (ключ — в заголовке, адресов-ссылок нет). */
    private void loadPicture(final String id, ImageView into) {
        Bitmap ready = pictures.get(id);
        if (ready != null) {
            into.setImageBitmap(ready);
            return;
        }
        List<ImageView> list = waiting.get(id);
        if (list != null) {
            list.add(into);
            return;
        }
        list = new ArrayList<ImageView>();
        list.add(into);
        waiting.put(id, list);
        final Api api = api();
        final String session = chatId();
        new Thread() {
            public void run() {
                Bitmap bitmap = null;
                try {
                    ByteArrayOutputStream out = new ByteArrayOutputStream();
                    if (api.image(id, session, out) == null) {
                        bitmap = Pictures.thumb(out.toByteArray(), 1600);
                    }
                } catch (Exception ignored) {
                    // нет связи: подпись останется, картинка появится при следующей перерисовке
                }
                final Bitmap done = bitmap;
                runOnUiThread(new Runnable() {
                    public void run() {
                        List<ImageView> views = waiting.remove(id);
                        if (done == null || views == null || isDestroyed()) {
                            return;
                        }
                        pictures.put(id, done);
                        for (ImageView view : views) {
                            view.setImageBitmap(done);
                        }
                    }
                });
            }
        }.start();
    }

    private void enlarge(final String id, String label) {
        final Dialog dialog = new Dialog(this, android.R.style.Theme_Black_NoTitleBar_Fullscreen);
        LinearLayout box = column();
        box.setBackgroundColor(Palette.BG);
        box.setPadding(dp(12), dp(24), dp(12), dp(16));
        ImageView picture = new ImageView(this);
        picture.setScaleType(ImageView.ScaleType.FIT_CENTER);
        picture.setContentDescription(label);
        loadPicture(id, picture);
        box.addView(picture, new LinearLayout.LayoutParams(-1, 0, 1));
        box.addView(text(label, 14, Palette.MUTED, false), spaced(-1, 10));
        LinearLayout buttons = row();
        buttons.addView(pill("Удалить", false, new View.OnClickListener() {
            public void onClick(View v) {
                new AlertDialog.Builder(MainActivity.this).setMessage("Удалить изображение? Оригинал пропадёт с "
                        + "компьютера; Jarvis больше не сможет на него посмотреть.")
                        .setNegativeButton("Отмена", null)
                        .setPositiveButton("Удалить", new DialogInterface.OnClickListener() {
                            public void onClick(DialogInterface d, int which) {
                                dialog.dismiss();
                                pictures.remove(id);
                                final String session = chatId();
                                request("Удаляю изображение...", new Job() {
                                    public Api.Reply call(Api api) throws Exception {
                                        return api.deleteImage(id, session);
                                    }
                                }, new Done() {
                                    public void ok(JSONObject data) {
                                        shown = ""; // подпись «удалено» — со следующим опросом
                                    }
                                });
                            }
                        }).show();
            }
        }));
        View gap = new View(this);
        buttons.addView(gap, new LinearLayout.LayoutParams(dp(8), 1));
        buttons.addView(pill("Закрыть", true, new View.OnClickListener() {
            public void onClick(View v) {
                dialog.dismiss();
            }
        }));
        box.addView(buttons, spaced(-2, 10));
        dialog.setContentView(box);
        dialog.show();
    }

    private void answered(JSONObject data) {
        errors.clear();
        String reply = data.optString("reply_text");
        if (!data.optString("open_on_phone").isEmpty()) { // «открой на телефоне»: обычный Intent, только https
            SearchCards.openHere(this, data.optString("open_on_phone"));
        }
        if (data.has("transcript") && data.optString("transcript").isEmpty()) {
            errors.add(reply); // нераспознанная речь на сервере не сохраняется
        }
        if (prefs.getBoolean("speak", true)) {
            say(reply, TextToSpeech.QUEUE_FLUSH, askedAt);
        }
    }

    private void askConfirm(final JSONObject item) {
        LinearLayout box = new LinearLayout(this);
        bubble(item.optString("text"), false, Palette.CONFIRM_BUBBLE);
        box.addView(pill("Разрешить", true, answer(item.optString("id"), true, box)));
        View gap = new View(this);
        box.addView(gap, new LinearLayout.LayoutParams(dp(8), 1));
        box.addView(pill("Отмена", false, answer(item.optString("id"), false, box)));
        add(box);
    }

    private View.OnClickListener answer(final String id, final boolean approve, final LinearLayout box) {
        return new View.OnClickListener() {
            public void onClick(View v) {
                if (busy || recorder != null) {
                    return;
                }
                feed.removeView(box);
                request("Выполняю...", new Job() {
                    public Api.Reply call(Api api) throws Exception {
                        return api.confirm(id, approve);
                    }
                }, new Done() {
                    public void ok(JSONObject data) {
                        errors.clear(); // результат сервер сам допишет в чат
                    }
                });
            }
        };
    }

    private void offerFile(final JSONObject file) {
        String size = file.has("size") ? " · " + FilesBrowser.size(file.optLong("size")) : "";
        add(pill("Скачать: " + file.optString("name") + size, false, new View.OnClickListener() {
            public void onClick(View v) {
                saveFile(file);
            }
        }));
    }

    private void saveFile(JSONObject file) {
        pendingFileId = file.optString("id");
        pendingTransfer = file.optInt("transfer");
        Intent intent = new Intent(Intent.ACTION_CREATE_DOCUMENT);
        intent.addCategory(Intent.CATEGORY_OPENABLE);
        intent.setType("application/octet-stream");
        intent.putExtra(Intent.EXTRA_TITLE, file.optString("name"));
        startActivityForResult(intent, SAVE_FILE);
    }

    @Override
    protected void onActivityResult(int code, int result, Intent data) {
        if (code == PICK_IMAGES) {
            if (result == RESULT_OK && data != null) {
                imagesChosen(data);
            }
            return;
        }
        if (code == TAKE_PHOTO) {
            if (result == RESULT_OK) {
                photoTaken();
            } else {
                PhotoProvider.file(this).delete();
            }
            return;
        }
        if (code == SEND_TO_PC) {
            if (result == RESULT_OK) {
                sendFiles(Transfers.chosen(data));
            }
            return;
        }
        if (code == PICK_FOLDER) {
            if (result == RESULT_OK && data != null) {
                browser.folderChosen(data.getData());
            }
            return;
        }
        if (code == SAVE_SCREEN && result == RESULT_OK && data != null) {
            writeScreenshot(data.getData());
            return;
        }
        if (code != SAVE_FILE || result != RESULT_OK || data == null || pendingFileId == null) {
            return;
        }
        final Uri target = data.getData();
        final String id = pendingFileId;
        final int transfer = pendingTransfer;
        request("Скачиваю...", new Job() {
            public Api.Reply call(Api api) throws Exception {
                Api.Reply failed;
                try (OutputStream out = getContentResolver().openOutputStream(target)) {
                    failed = api.download(id, out);
                }
                if (failed == null) {
                    Transfers.downloaded(api, transfer); // история передач: файл на телефоне
                }
                return failed;
            }
        }, new Done() {
            public void ok(JSONObject ignored) {
                notice("Файл сохранён на телефоне.");
            }
        });
    }

    @Override
    protected void onSaveInstanceState(Bundle state) {
        super.onSaveInstanceState(state);
        state.putString("file", pendingFileId);
        state.putInt("transfer", pendingTransfer);
        state.putInt("tab", tab);
    }

    // ---------- экраны ----------

    private void show(int page) {
        if (page == CHAT && tab != CHAT) {
            backTab = tab;
        }
        boolean changed = tab != page;
        tab = page;
        for (int i = 0; i < pages.length; i++) {
            pages[i].setVisibility(i == page ? View.VISIBLE : View.GONE);
            navIcons[i].setColor(i == page ? Palette.TEXT : Palette.FAINT);
            navLabels[i].setTextColor(i == page ? Palette.TEXT : Palette.FAINT);
            navLabels[i].setTypeface(Fonts.plex(this, i == page ? 600 : 500));
            navItems[i].setBackground(new RippleDrawable(ColorStateList.valueOf(Palette.RIPPLE),
                    i == page ? Ui.outlined(this, Palette.ACCENT_SOFT, (Palette.ACCENT & 0xFFFFFF) | 0x59000000, 1)
                            : rounded(0, Ui.RADIUS), rounded(0xFF000000, Ui.RADIUS)));
            navItems[i].setSelected(i == page);
        }
        if (changed) {
            Ui.appear(pages[page]);
        }
        if (page == FILES && exploring && !prefs.getString("key", "").isEmpty()) {
            browser.open();
        }
        if (page == MEMORY && !prefs.getString("key", "").isEmpty()) {
            memory.open();
        }
        if (page == TASKS && changed && taskSection > 0) {
            automations.open();
        }
        nav.setVisibility(page == CHAT ? View.GONE : View.VISIBLE); // у чата своя шапка со «Назад»
        if (page == CHAT) {
            drawFolderChip();
            if (currentMessages() != null && currentMessages().length() > 0) {
                scrollDown();
            }
        } else {
            ((InputMethodManager) getSystemService(INPUT_METHOD_SERVICE))
                    .hideSoftInputFromWindow(input.getWindowToken(), 0);
        }
    }

    @Override
    public void onBackPressed() {
        if (tab == FILES && exploring && browser.up()) {
            return;
        }
        if (tab == CHAT) {
            show(backTab == CHAT ? HOME : backTab);
        } else if (tab != HOME) {
            show(HOME);
        } else {
            super.onBackPressed();
        }
    }

    private LinearLayout buildNav() {
        LinearLayout column = column();
        column.setBackgroundColor(Palette.NAV_BAR);
        column.addView(Ui.line(this, Palette.LINE), new LinearLayout.LayoutParams(-1, Math.max(1, dp(1))));
        LinearLayout bar = new LinearLayout(this);
        bar.setPadding(dp(10), dp(8), dp(10), dp(14));
        String[] titles = {"Главная", "Файлы", "Чат", "Задачи", "Память"};
        int[] kinds = {Icons.HOME, Icons.FOLDER, Icons.CHAT, Icons.TASKS, Icons.BOOKMARK};
        for (int i = 0; i < titles.length; i++) {
            final int page = i;
            LinearLayout item = column();
            item.setGravity(Gravity.CENTER_HORIZONTAL);
            item.setPadding(0, dp(9), 0, dp(10));
            navIcons[i] = new Icons(kinds[i], Palette.FAINT);
            ImageView image = new ImageView(this);
            image.setImageDrawable(navIcons[i]);
            item.addView(image, new LinearLayout.LayoutParams(dp(22), dp(22)));
            navLabels[i] = text(titles[i], 12, Palette.TEXT, true);
            // Пять подписей в ряд: крупный шрифт телефона увеличивает их не больше чем на 10 %, иначе «Главная» обрезается.
            navLabels[i].setTextSize(android.util.TypedValue.COMPLEX_UNIT_DIP,
                    12 * Math.min(1.1f, Ui.fontScale(this)));
            navLabels[i].setPadding(0, dp(4), 0, 0);
            navLabels[i].setGravity(Gravity.CENTER); // подпись во всю ширину кнопки, текст — под значком
            navLabels[i].setSingleLine(true);
            item.addView(navLabels[i], new LinearLayout.LayoutParams(-1, -2));
            item.setContentDescription(titles[i]);
            item.setOnClickListener(new View.OnClickListener() {
                public void onClick(View v) {
                    show(page);
                }
            });
            navItems[i] = item;
            LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(0, -2, 1);
            params.leftMargin = i == 0 ? 0 : dp(4);
            bar.addView(item, params);
        }
        column.addView(bar, new LinearLayout.LayoutParams(-1, -2));
        return column;
    }

    private View buildHome() {
        LinearLayout box = column();
        box.setPadding(dp(Ui.SIDE), 0, dp(Ui.SIDE), dp(16));

        LinearLayout name = column();
        name.addView(Ui.title(this, "J.a.r.v.i.s.", 34), Ui.titleParams(this));
        LinearLayout state = row();
        homeDot = new View(this);
        state.addView(homeDot, new LinearLayout.LayoutParams(dp(8), dp(8)));
        homeOnline = text("", 13, Palette.MUTED, true);
        homeOnline.setPadding(dp(7), 0, 0, 0);
        state.addView(homeOnline);
        name.addView(state, spaced(-1, 4));
        box.addView(Ui.header(this, name, silenceButton(),
                Ui.iconButton(this, Icons.GEAR, Palette.TEXT, "Настройки", new View.OnClickListener() {
                    public void onClick(View v) {
                        settings();
                    }
                })));

        Emblem emblem = new Emblem(this);
        emblem.setContentDescription("Говорить с Jarvis");
        emblem.setOnClickListener(new View.OnClickListener() {
            public void onClick(View v) {
                talk();
            }
        });
        homeEmblem = emblem;
        box.addView(emblem, new LinearLayout.LayoutParams(-1, dp(Ui.fontScale(this) > 1.15f ? 220 : 250)));
        TextView greet = Ui.heading(this, "Чем могу помочь?", 24, 600);
        greet.setGravity(Gravity.CENTER);
        box.addView(greet, new LinearLayout.LayoutParams(-1, -2));
        TextView tap = text("Нажмите на сферу, чтобы говорить", 14, Palette.MUTED, false);
        tap.setGravity(Gravity.CENTER);
        box.addView(tap, spaced(-1, 6));

        LinearLayout load = column();
        load.addView(Ui.heading(this, "Нагрузка", 17, 600));
        View gap = new View(this);
        load.addView(gap, new LinearLayout.LayoutParams(1, dp(6)));
        String[] names = {"Процессор", "Память", "Диск"};
        int[] colors = {Palette.CPU, Palette.RAM, Palette.DISK};
        for (int i = 0; i < names.length; i++) {
            Ui.divide(load, false);
            loadRow(load, i, names[i], colors[i]);
        }
        load.setBackground(Ui.outlined(this, Palette.GLASS, Palette.LINE, 1));
        load.setPadding(dp(16), dp(14), dp(16), dp(8));
        metrics = load;
        box.addView(load, spaced(-1, 22));
        box.addView(offlineCard(false), spaced(-1, 8));

        LinearLayout actions = row();
        actions.addView(Ui.button(this, Icons.MONITOR, "Экран ПК", true, Palette.ON_ACCENT, 0,
                new View.OnClickListener() {
                    public void onClick(View v) {
                        askMonitors();
                    }
                }), cell(0));
        powerOff = Ui.button(this, Icons.POWER, "Выключить ПК", false, Palette.DANGER_TEXT, Palette.DANGER,
                new View.OnClickListener() {
                    public void onClick(View v) {
                        askShutdown();
                    }
                });
        actions.addView(powerOff, cell(10));
        powerOn = Ui.button(this, Icons.POWER, "Включить ПК", false, Palette.ONLINE_TEXT, Palette.DISK,
                new View.OnClickListener() {
                    public void onClick(View v) {
                        wake();
                    }
                });
        actions.addView(powerOn, cell(10));
        box.addView(actions, spaced(-1, 18));
        box.addView(Ui.button(this, Icons.MONITOR, "Управление ПК", false, Palette.TEXT, Palette.LINE_STRONG,
                new View.OnClickListener() {
                    public void onClick(View v) {
                        if (prefs.getString("url", "").isEmpty() || prefs.getString("key", "").isEmpty()) {
                            settings();
                        } else {
                            startActivity(new Intent(MainActivity.this, ControlActivity.class));
                        }
                    }
                }), spaced(-1, 10));
        return scrolling(box);
    }

    private void loadRow(LinearLayout parent, int index, String label, int color) {
        LinearLayout row = row();
        row.setMinimumHeight(dp(38));
        TextView name = text(label, 14, Palette.MUTED, false);
        name.setTypeface(Fonts.plex(this, 500));
        row.addView(name, new LinearLayout.LayoutParams(Math.round(dp(92) * Ui.fontScale(this)), -2));
        gauges[index] = new Gauge(this, color);
        LinearLayout.LayoutParams bar = new LinearLayout.LayoutParams(0, dp(10), 1);
        bar.leftMargin = dp(12);
        bar.rightMargin = dp(12);
        row.addView(gauges[index], bar);
        loadValues[index] = Ui.heading(this, "—", 16, 600);
        loadValues[index].setGravity(Gravity.END);
        row.addView(loadValues[index],
                new LinearLayout.LayoutParams(Math.round(dp(48) * Ui.fontScale(this)), -2));
        parent.addView(row, new LinearLayout.LayoutParams(-1, -2));
    }

    /** Нагрузка карточкой под ответом, в котором названы все три цифры. */
    private View loadCard(int[] values) {
        LinearLayout card = column();
        card.setBackground(Ui.outlined(this, Palette.GLASS, Palette.LINE, 1));
        String[] names = {"Процессор", "Память", "Диск"};
        int[] colors = {Palette.CPU, Palette.RAM, Palette.DISK_TEXT};
        for (int i = 0; i < names.length; i++) {
            if (i > 0) {
                Ui.divide(card, false);
            }
            LinearLayout row = row();
            row.setPadding(dp(12), dp(8), dp(12), dp(8));
            row.addView(text(names[i], 14, Palette.MUTED, false), new LinearLayout.LayoutParams(0, -2, 1));
            TextView value = Ui.heading(this, values[i] + "%", 14, 600);
            value.setTextColor(colors[i]);
            value.setGravity(Gravity.END);
            row.addView(value);
            card.addView(row, new LinearLayout.LayoutParams(-1, -2));
        }
        return card;
    }

    private void talk() {
        if (prefs.getString("url", "").isEmpty() || prefs.getString("key", "").isEmpty()) {
            settings();
            return;
        }
        if (busy || recorder != null) {
            notice("Сначала дождитесь ответа в чате.");
            return;
        }
        // Всё, что звучит сейчас, замолкает до включения микрофона.
        spokenSince = 0;
        tts.stop();
        Reminders.silence();
        VoiceActivity.open = true; // уже сейчас: запоздавший ответ или напоминание не должны заговорить
        boolean live = "live".equals(prefs.getString("voiceMode", "standard"));
        if (live) VoiceActivity.open = false;
        startActivity(new Intent(this, live ? LiveActivity.class : VoiceActivity.class));
        overridePendingTransition(android.R.anim.fade_in, android.R.anim.fade_out);
    }

    // ---------- питание ПК ----------

    private void wake() {
        new Thread() {
            public void run() {
                final String problem = Wake.send(prefs);
                runOnUiThread(new Runnable() {
                    public void run() {
                        if (isDestroyed()) {
                            return;
                        }
                        if (problem.isEmpty()) {
                            wokenAt = System.currentTimeMillis();
                            wakingUntil = wokenAt + 240000;
                            setOnline(false);
                        }
                        notice(problem.isEmpty()
                                ? "Сигнал включения отправлен. Загрузка и подключение займут 1–2 минуты." : problem);
                    }
                });
            }
        }.start();
    }

    private void askShutdown() {
        new AlertDialog.Builder(this)
                .setTitle("Выключить компьютер?")
                .setMessage("Все программы закроются принудительно, несохранённое пропадёт.")
                .setNegativeButton("Нет", null)
                .setPositiveButton("Да, выключить", new DialogInterface.OnClickListener() {
                    public void onClick(DialogInterface dialog, int which) {
                        power("shutdown");
                    }
                })
                .show();
    }

    private void power(final String action) {
        new Thread() {
            public void run() {
                String problem = "";
                int delay = 0;
                try {
                    Api api = new Api(prefs.getString("url", ""), prefs.getString("key", ""));
                    Api.Reply reply = api.send("POST", "/api/power", "{\"action\":\"" + action + "\"}");
                    JSONObject data = reply.body.startsWith("{") ? new JSONObject(reply.body) : new JSONObject();
                    if (reply.status == 200) {
                        delay = data.optInt("delay");
                    } else {
                        problem = data.optString("detail", "Сервер ответил " + reply.status + ".");
                    }
                } catch (Exception e) {
                    problem = "Нет связи с компьютером: " + e.getMessage();
                }
                final String text = problem;
                final int seconds = delay;
                runOnUiThread(new Runnable() {
                    public void run() {
                        if (isDestroyed()) {
                            return;
                        }
                        if (!text.isEmpty()) {
                            notice(text);
                        } else if (action.equals("shutdown")) {
                            shutdownPlanned(seconds);
                        } else {
                            notice("Выключение отменено.");
                        }
                    }
                });
            }
        }.start();
    }

    private void shutdownPlanned(int seconds) {
        new AlertDialog.Builder(this)
                .setMessage("ПК выключится через " + seconds + " секунд.")
                .setNegativeButton("Отменить выключение", new DialogInterface.OnClickListener() {
                    public void onClick(DialogInterface dialog, int which) {
                        power("cancel");
                    }
                })
                .setPositiveButton("ОК", null)
                .show();
    }

    // ---------- экран ПК ----------

    /** Узнаёт мониторы: один снимается сразу, из нескольких предлагается выбрать. */
    private void askMonitors() {
        if (prefs.getString("url", "").isEmpty() || prefs.getString("key", "").isEmpty()) {
            settings();
            return;
        }
        if (screening) {
            return;
        }
        screening = true;
        final Api api = new Api(prefs.getString("url", ""), prefs.getString("key", ""));
        new Thread() {
            public void run() {
                JSONArray found = null;
                String problem = "";
                try {
                    Api.Reply reply = api.send("GET", "/api/screen/monitors", null);
                    if (reply.status == 200) {
                        found = new JSONObject(reply.body).getJSONArray("monitors");
                    } else {
                        problem = screenProblem(reply);
                    }
                } catch (Exception e) {
                    problem = "Нет связи с компьютером: " + e.getMessage();
                }
                final JSONArray monitors = found;
                final String text = problem;
                runOnUiThread(new Runnable() {
                    public void run() {
                        screening = false;
                        if (isDestroyed() || !visible) {
                            return;
                        }
                        if (monitors == null || monitors.length() == 0) {
                            notice(text.isEmpty() ? "Компьютер не сообщил ни об одном мониторе." : text);
                        } else if (monitors.length() == 1) {
                            takeScreenshot(monitors.optJSONObject(0).optInt("id"));
                        } else {
                            chooseMonitor(monitors);
                        }
                    }
                });
            }
        }.start();
    }

    private void chooseMonitor(final JSONArray monitors) {
        String[] labels = new String[monitors.length()];
        for (int i = 0; i < labels.length; i++) {
            JSONObject item = monitors.optJSONObject(i);
            labels[i] = "Монитор " + item.optInt("id") + " — " + item.optInt("width") + "×" + item.optInt("height")
                    + (item.optBoolean("primary") ? " (основной)" : "");
        }
        new AlertDialog.Builder(this)
                .setTitle("Какой экран показать?")
                .setItems(labels, new DialogInterface.OnClickListener() {
                    public void onClick(DialogInterface dialog, int which) {
                        takeScreenshot(monitors.optJSONObject(which).optInt("id"));
                    }
                })
                .show();
    }

    /** Один снимок. Сам в файл и кэш телефона не пишется: только по кнопке «Сохранить» во «Файлах». */
    private void takeScreenshot(final int monitor) {
        if (screening) {
            return;
        }
        screening = true;
        Toast.makeText(this, "Получаю снимок экрана…", Toast.LENGTH_SHORT).show();
        final Api api = new Api(prefs.getString("url", ""), prefs.getString("key", ""));
        new Thread() {
            public void run() {
                Bitmap picture = null;
                byte[] received = null;
                String problem = "";
                try {
                    ByteArrayOutputStream out = new ByteArrayOutputStream();
                    Api.Reply reply = api.screenshot(monitor, out);
                    if (reply == null) {
                        received = out.toByteArray();
                        picture = decode(received);
                        problem = picture == null ? "Компьютер прислал не картинку." : "";
                    } else {
                        problem = screenProblem(reply);
                    }
                } catch (Exception e) {
                    problem = "Нет связи с компьютером: " + e.getMessage();
                }
                final Bitmap result = picture;
                final byte[] bytes = received;
                final String text = problem;
                runOnUiThread(new Runnable() {
                    public void run() {
                        screening = false;
                        if (isDestroyed() || !visible) { // из приложения уже вышли: снимок не показываем
                            return;
                        }
                        if (result == null) {
                            notice(text);
                        } else {
                            keepScreenshot(bytes);
                            showScreenshot(result);
                        }
                    }
                });
            }
        }.start();
    }

    /** Кладёт снимок во «Файлы» вместо прежнего. Живёт, пока приложение не закрыто. */
    private void keepScreenshot(byte[] bytes) {
        screenshot = bytes;
        screenshotName = "Экран ПК " + new SimpleDateFormat("yyyy-MM-dd HH-mm-ss", Locale.US).format(new Date())
                + ".jpg";
        drawFiles();
    }

    private View screenshotItem() {
        LinearLayout item = column();
        LinearLayout row = listItem(Icons.MONITOR, screenshotName, size(screenshot.length));
        item.addView(row);
        LinearLayout buttons = row();
        buttons.addView(pill("Открыть", false, new View.OnClickListener() {
            public void onClick(View v) {
                Bitmap picture = decode(screenshot);
                if (picture != null) {
                    showScreenshot(picture);
                }
            }
        }));
        View gap = new View(this);
        buttons.addView(gap, new LinearLayout.LayoutParams(dp(8), 1));
        buttons.addView(pill("Сохранить", true, new View.OnClickListener() {
            public void onClick(View v) {
                Intent intent = new Intent(Intent.ACTION_CREATE_DOCUMENT);
                intent.addCategory(Intent.CATEGORY_OPENABLE);
                intent.setType("image/jpeg");
                intent.putExtra(Intent.EXTRA_TITLE, screenshotName);
                startActivityForResult(intent, SAVE_SCREEN);
            }
        }));
        item.addView(buttons, spaced(-2, 8));
        return item;
    }

    /** Пишет снимок туда, куда выбрал пользователь. */
    private void writeScreenshot(final Uri target) {
        final byte[] bytes = screenshot;
        if (bytes == null) { // Android успел перезапустить приложение, пока выбирали папку
            notice("Снимок не сохранён: приложение перезапускалось. Сделайте новый.");
            return;
        }
        new Thread() {
            public void run() {
                String problem = "";
                try (OutputStream out = getContentResolver().openOutputStream(target)) {
                    out.write(bytes);
                } catch (Exception e) {
                    problem = "Не удалось сохранить снимок: " + e.getMessage();
                }
                final String text = problem;
                runOnUiThread(new Runnable() {
                    public void run() {
                        if (!isDestroyed()) {
                            notice(text.isEmpty() ? "Снимок сохранён." : text);
                        }
                    }
                });
            }
        }.start();
    }

    private static String screenProblem(Api.Reply reply) {
        if (reply.status == 401) {
            return "Неверный API Key. Проверьте настройки.";
        }
        if (reply.status == 404) {
            return "Ассистент на компьютере старой версии: показывать экран он не умеет.";
        }
        try {
            String detail = reply.body.startsWith("{") ? new JSONObject(reply.body).optString("detail") : "";
            if (!detail.isEmpty()) {
                return detail;
            }
        } catch (JSONException ignored) {
            // ниже общий текст
        }
        return "Ошибка сервера " + reply.status + ".";
    }

    /** Слишком большую для отрисовки картинку (шире 4096) уменьшает вдвое. */
    private static Bitmap decode(byte[] data) {
        BitmapFactory.Options options = new BitmapFactory.Options();
        options.inJustDecodeBounds = true;
        BitmapFactory.decodeByteArray(data, 0, data.length, options);
        options.inSampleSize = 1;
        while (Math.max(options.outWidth, options.outHeight) / options.inSampleSize > 4096) {
            options.inSampleSize *= 2;
        }
        options.inJustDecodeBounds = false;
        return BitmapFactory.decodeByteArray(data, 0, data.length, options);
    }

    /** На весь экран; закрывается касанием или кнопкой «Назад». */
    private void showScreenshot(Bitmap picture) {
        final Dialog dialog = new Dialog(this, android.R.style.Theme_Black_NoTitleBar_Fullscreen);
        ImageView view = new ImageView(this);
        view.setImageBitmap(picture);
        view.setScaleType(ImageView.ScaleType.FIT_CENTER);
        view.setContentDescription("Снимок экрана компьютера");
        view.setOnClickListener(new View.OnClickListener() {
            public void onClick(View v) {
                dialog.dismiss();
            }
        });
        dialog.setContentView(view);
        // Иначе миниатюра в списке недавних приложений сохранила бы экран ПК на телефоне.
        dialog.getWindow().addFlags(WindowManager.LayoutParams.FLAG_SECURE);
        dialog.show();
    }

    /** «Отправить файл на ПК»: системный выбор файлов (любые, несколько). */
    void sendToPc() {
        if (prefs.getString("key", "").isEmpty()) {
            notice("Сначала настройте подключение к компьютеру.");
            return;
        }
        Transfers.pick(this, SEND_TO_PC);
    }

    void sendFiles(java.util.List<Uri> files) {
        if (files.isEmpty()) {
            return;
        }
        new Transfers(this, api()).send(files, new Transfers.Done() {
            public void finished(String report) {
                new android.app.AlertDialog.Builder(MainActivity.this).setTitle("Передача на ПК")
                        .setMessage(report).setPositiveButton("Готово", null).show();
                if (tab == FILES && exploring) {
                    browser.refreshList();
                }
            }
        });
    }

    /** История передач файлов в обе стороны. */
    void showTransfers() {
        if (prefs.getString("key", "").isEmpty()) {
            notice("Сначала настройте подключение к компьютеру.");
            return;
        }
        new Transfers(this, api()).history();
    }

    void notice(String text) {
        Toast.makeText(this, text, Toast.LENGTH_LONG).show();
    }

    /** «Проводник» по папкам компьютера и «Недавние»: отправленное, скачанное и снимок экрана. */
    private View buildFiles() {
        LinearLayout page = column();
        LinearLayout top = column();
        top.setPadding(dp(Ui.SIDE), 0, dp(Ui.SIDE), 0);
        top.addView(Ui.header(this, "Файлы", "Папки компьютера, к которым открыт доступ", silenceButton(),
                Ui.iconButton(this, Icons.REFRESH, Palette.TEXT, "Обновить список", new View.OnClickListener() {
                    public void onClick(View v) {
                        if (exploring && !prefs.getString("key", "").isEmpty()) {
                            browser.refreshList();
                        }
                        sync();
                    }
                })));
        top.addView(offlineCard(false), spaced(-1, Ui.GAP));
        LinearLayout switcher = row();
        switcher.setBackground(Ui.glass(this));
        int edge = Math.max(1, dp(1));
        switcher.setPadding(edge, edge, edge, edge); // рамка остаётся видна вокруг заливки
        switcher.setClipToOutline(true);
        String[] titles = {"Проводник", "Недавние"};
        for (int i = 0; i < titles.length; i++) {
            final boolean first = i == 0;
            if (!first) {
                switcher.addView(Ui.line(this, Palette.LINE), new LinearLayout.LayoutParams(dp(1), dp(44)));
            }
            sections[i] = text(titles[i], 15, Palette.TEXT, true);
            sections[i].setGravity(Gravity.CENTER);
            sections[i].setOnClickListener(new View.OnClickListener() {
                public void onClick(View v) {
                    section(first);
                }
            });
            switcher.addView(sections[i], new LinearLayout.LayoutParams(0, dp(44), 1));
        }
        paintSections();
        top.addView(switcher, spaced(-1, 16));
        page.addView(top);

        FrameLayout holder = new FrameLayout(this);
        browser = new FilesBrowser(this, PICK_FOLDER);
        explorer = browser.view();
        holder.addView(explorer);

        LinearLayout box = column();
        box.setPadding(dp(Ui.SIDE), 0, dp(Ui.SIDE), dp(24));
        box.addView(pill("Скачать по ссылке на компьютер", false, new View.OnClickListener() {
            public void onClick(View v) {
                addFile();
            }
        }), spaced(-1, 16));
        box.addView(pill("Материалы: документы, презентации, таблицы", false, new View.OnClickListener() {
            public void onClick(View v) {
                Studio.materials(MainActivity.this, api(), studioSaver, studioSay);
            }
        }), spaced(-1, 8));
        filesList = column();
        box.addView(filesList, spaced(-1, 2));
        recent = scrolling(box);
        recent.setVisibility(View.GONE);
        holder.addView(recent);
        page.addView(holder, new LinearLayout.LayoutParams(-1, 0, 1));

        LinearLayout bottom = column();
        bottom.setPadding(dp(12), 0, dp(12), 0);
        browserPanel = browser.panel();
        LinearLayout.LayoutParams below = spaced(-1, 4);
        below.bottomMargin = dp(8);
        bottom.addView(browserPanel, below);
        page.addView(bottom);
        return page;
    }

    private void paintSections() {
        for (int i = 0; i < sections.length; i++) {
            boolean on = (i == 0) == exploring;
            float r = dp(Ui.RADIUS) - dp(1);
            GradientDrawable shape = new GradientDrawable();
            shape.setColor(on ? Palette.ACCENT_SOFT : 0);
            shape.setCornerRadii(i == 0 ? new float[] {r, r, 0, 0, 0, 0, r, r} : new float[] {0, 0, r, r, r, r, 0, 0});
            pressable(sections[i], shape);
            sections[i].setTextColor(on ? Palette.TEXT : Palette.MUTED);
            sections[i].setTypeface(Fonts.plex(this, on ? 600 : 500));
            sections[i].setSelected(on);
        }
    }

    private void section(boolean explore) {
        if (exploring == explore) {
            return;
        }
        exploring = explore;
        explorer.setVisibility(explore ? View.VISIBLE : View.GONE);
        recent.setVisibility(explore ? View.GONE : View.VISIBLE);
        Ui.appear(explore ? explorer : recent);
        paintSections();
        if (explore && !prefs.getString("key", "").isEmpty()) {
            browser.open();
        }
    }

    private View buildTasks() {
        LinearLayout box = column();
        box.setPadding(dp(Ui.SIDE), 0, dp(Ui.SIDE), dp(24));
        box.addView(Ui.header(this, "Задачи", "Напоминания, автоматизации и уведомления", silenceButton()));
        box.addView(offlineCard(false), spaced(-1, Ui.GAP));
        LinearLayout switcher = row();
        switcher.setBackground(Ui.glass(this));
        int edge = Math.max(1, dp(1));
        switcher.setPadding(edge, edge, edge, edge);
        switcher.setClipToOutline(true);
        String[] titles = {"Напоминания", "Автоматизации", "Уведомления"};
        for (int i = 0; i < titles.length; i++) {
            final int which = i;
            if (i > 0) {
                switcher.addView(Ui.line(this, Palette.LINE), new LinearLayout.LayoutParams(dp(1), dp(44)));
            }
            taskSections[i] = text(titles[i], 13, Palette.TEXT, true);
            taskSections[i].setGravity(Gravity.CENTER);
            taskSections[i].setMaxLines(1);
            taskSections[i].setEllipsize(TextUtils.TruncateAt.END);
            taskSections[i].setOnClickListener(new View.OnClickListener() {
                public void onClick(View v) {
                    taskSection(which);
                }
            });
            switcher.addView(taskSections[i], new LinearLayout.LayoutParams(0, dp(44), 1));
        }
        box.addView(switcher, spaced(-1, 16));
        LinearLayout reminders = column();
        tasksList = column();
        reminders.addView(tasksList);
        reminders.addView(Ui.button(this, Icons.MIC, "Добавить голосом", true, Palette.ON_ACCENT, 0,
                new View.OnClickListener() {
                    public void onClick(View v) {
                        talk();
                    }
                }), spaced(-1, 18));
        remindersBox = reminders;
        box.addView(reminders);
        automations = new Automations(this, prefs);
        automationsBox = automations.view();
        automationsBox.setVisibility(View.GONE);
        box.addView(automationsBox);
        paintTaskSections();
        return scrolling(box);
    }

    private void taskSection(int which) {
        taskSection = which;
        remindersBox.setVisibility(which == 0 ? View.VISIBLE : View.GONE);
        automationsBox.setVisibility(which == 0 ? View.GONE : View.VISIBLE);
        paintTaskSections();
        if (which > 0) {
            automations.show(which == 1 ? Automations.LIST : Automations.INBOX);
        }
    }

    private void paintTaskSections() {
        for (int i = 0; i < taskSections.length; i++) {
            boolean on = i == taskSection;
            float r = dp(Ui.RADIUS) - dp(1);
            GradientDrawable shape = new GradientDrawable();
            shape.setColor(on ? Palette.ACCENT_SOFT : 0);
            shape.setCornerRadii(i == 0 ? new float[] {r, r, 0, 0, 0, 0, r, r}
                    : i == taskSections.length - 1 ? new float[] {0, 0, r, r, r, r, 0, 0} : new float[8]);
            pressable(taskSections[i], shape);
            taskSections[i].setTextColor(on ? Palette.TEXT : Palette.MUTED);
            taskSections[i].setTypeface(Fonts.plex(this, on ? 600 : 500));
            taskSections[i].setSelected(on);
        }
    }

    /** Долговременная память: что Jarvis запомнил для всех чатов. Сам список — MemoryTab. */
    private View buildMemory() {
        LinearLayout box = column();
        box.setPadding(dp(Ui.SIDE), 0, dp(Ui.SIDE), dp(24));
        memory = new MemoryTab(this);
        box.addView(Ui.header(this, "Память", "Что Jarvis запомнил надолго, для всех чатов", silenceButton(),
                Ui.iconButton(this, Icons.REFRESH, Palette.TEXT, "Обновить память", new View.OnClickListener() {
                    public void onClick(View v) {
                        if (!prefs.getString("key", "").isEmpty()) {
                            memory.open();
                        }
                    }
                })));
        box.addView(memory.view());
        return scrolling(box);
    }

    private View buildChat() {
        LinearLayout page = column();

        LinearLayout head = row();
        head.setPadding(0, dp(24), 0, dp(12));
        head.addView(iconButton(Icons.BACK, Palette.TEXT, "Назад", new View.OnClickListener() {
            public void onClick(View v) {
                onBackPressed();
            }
        }), new LinearLayout.LayoutParams(dp(Ui.ICON), dp(Ui.ICON)));
        ImageView face = new ImageView(this);
        face.setImageDrawable(new Badge(this));
        LinearLayout.LayoutParams badge = new LinearLayout.LayoutParams(dp(42), dp(42));
        badge.leftMargin = dp(4);
        face.setVisibility(tight() ? View.GONE : View.VISIBLE);
        head.addView(face, badge);
        LinearLayout who = column();
        who.setPadding(dp(10), 0, dp(8), 0);
        who.addView(Ui.title(this, "J.a.r.v.i.s.", 20));
        LinearLayout line = row();
        chatDot = new View(this);
        line.addView(chatDot, new LinearLayout.LayoutParams(dp(7), dp(7)));
        chatOnline = text("", 12, Palette.MUTED, true);
        chatOnline.setPadding(dp(6), 0, 0, 0);
        chatOnline.setMaxLines(2);
        chatOnline.setEllipsize(TextUtils.TruncateAt.END);
        line.addView(chatOnline);
        who.addView(line, spaced(-1, 2));
        head.addView(who, new LinearLayout.LayoutParams(0, -2, 1));
        head.addView(silenceButton(), new LinearLayout.LayoutParams(dp(Ui.ICON), dp(Ui.ICON)));
        LinearLayout.LayoutParams more = new LinearLayout.LayoutParams(dp(Ui.ICON), dp(Ui.ICON));
        more.leftMargin = dp(8);
        head.addView(Ui.iconButton(this, Icons.MORE, Palette.TEXT, "Новый чат и прежние чаты",
                new View.OnClickListener() {
                    public void onClick(View v) {
                        showChats();
                    }
                }), more);
        LinearLayout top = column();
        top.setPadding(dp(8), 0, dp(16), 0);
        top.addView(head);
        top.addView(Ui.line(this, Palette.LINE), new LinearLayout.LayoutParams(-1, Math.max(1, dp(1))));
        page.addView(top);

        LinearLayout lost = column();
        lost.setPadding(dp(16), 0, dp(16), 0);
        lost.addView(offlineCard(true), spaced(-1, 8));
        page.addView(lost);

        feed = column();
        feed.setPadding(dp(Ui.SIDE), dp(6), dp(Ui.SIDE), dp(14));
        scroll = new ScrollView(this);
        scroll.addView(feed);
        page.addView(scroll, new LinearLayout.LayoutParams(-1, 0, 1));

        status = text("", 13, Palette.MUTED, false);
        status.setGravity(Gravity.CENTER);
        status.setPadding(dp(16), dp(4), dp(16), dp(2));
        page.addView(status);

        page.addView(quickCommands());

        LinearLayout bottom = column();
        bottom.setBackgroundColor(Palette.GLASS);
        bottom.addView(Ui.line(this, Palette.LINE), new LinearLayout.LayoutParams(-1, Math.max(1, dp(1))));
        attachments = new Attachments(this, new Attachments.Host() {
            public Api api() {
                return MainActivity.this.api();
            }

            public String session() {
                return ensureChatId();
            }

            public void problem(String text) {
                notice(text);
            }
        });
        bottom.addView(attachments.view());
        LinearLayout composer = new LinearLayout(this);
        composer.setGravity(Gravity.BOTTOM);
        composer.setPadding(dp(16), dp(12), dp(16), dp(18));
        LinearLayout field = row();
        field.setMinimumHeight(dp(52));
        field.setPadding(dp(2), 0, dp(4), 0);
        field.setBackground(Ui.glass(this));
        field.addView(iconButton(Icons.IMAGE, Palette.MUTED, "Прикрепить изображение", new View.OnClickListener() {
            public void onClick(View v) {
                chooseImage();
            }
        }), new LinearLayout.LayoutParams(dp(44), dp(44)));
        input = new EditText(this);
        input.setHint("Напишите Jarvis");
        input.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_MULTI_LINE
                | InputType.TYPE_TEXT_FLAG_CAP_SENTENCES);
        input.setMaxLines(5);
        Ui.plain(input);
        input.setPadding(0, dp(12), 0, dp(12));
        field.addView(input, new LinearLayout.LayoutParams(0, -2, 1));
        mic = iconButton(Icons.MIC, Palette.TEXT, "Записать голос", new View.OnClickListener() {
            public void onClick(View v) {
                if (recorder == null) {
                    startRecording();
                } else {
                    stopRecording(true);
                }
            }
        });
        field.addView(mic, new LinearLayout.LayoutParams(dp(44), dp(44)));
        composer.addView(field, new LinearLayout.LayoutParams(0, -2, 1));
        sendButton = icon(Icons.SEND, Palette.ON_ACCENT);
        sendButton.setPadding(dp(16), dp(16), dp(16), dp(16));
        pressable(sendButton, Ui.accent(this));
        sendButton.setContentDescription("Отправить");
        sendButton.setOnClickListener(new View.OnClickListener() {
            public void onClick(View v) {
                sendText();
            }
        });
        LinearLayout.LayoutParams send = new LinearLayout.LayoutParams(dp(52), dp(52));
        send.leftMargin = dp(8);
        composer.addView(sendButton, send);
        bottom.addView(composer);
        page.addView(bottom);
        return page;
    }

    /** Быстрые команды: то же, что кнопки и набор текста. Сами в чат ничего не отправляют. */
    private View quickCommands() {
        LinearLayout chips = row();
        chips.setPadding(dp(16), 0, dp(8), dp(10));
        userQuick = row();
        chips.addView(userQuick);
        chips.addView(chip("Исследование", new View.OnClickListener() {
            public void onClick(View v) {
                research();
            }
        }), gapRight());
        chips.addView(chip("Материалы", new View.OnClickListener() {
            public void onClick(View v) {
                Studio.materials(MainActivity.this, api(), studioSaver, studioSay);
            }
        }), gapRight());
        chips.addView(chip("Покажи экран", new View.OnClickListener() {
            public void onClick(View v) {
                askMonitors();
            }
        }), gapRight());
        folderChip = chip("", new View.OnClickListener() {
            public void onClick(View v) {
                compose(folderChip.getText().toString(), false);
            }
        });
        chips.addView(folderChip, gapRight());
        chips.addView(chip("Новая задача", new View.OnClickListener() {
            public void onClick(View v) {
                remind();
            }
        }), gapRight());
        drawFolderChip();
        HorizontalScrollView view = new HorizontalScrollView(this);
        view.setHorizontalScrollBarEnabled(false);
        view.addView(chips);
        return view;
    }

    /** Быстрые кнопки пользователя (server/INTELLIGENCE.md): первыми, из /api/state; правка — в «Память → Профиль». */
    private void drawQuick(JSONArray quick) {
        String signature = String.valueOf(quick);
        if (userQuick == null || signature.equals(quickSignature)) {
            return;
        }
        quickSignature = signature;
        userQuick.removeAllViews();
        for (int i = 0; quick != null && i < quick.length(); i++) {
            final JSONObject q = quick.optJSONObject(i);
            if (q == null) {
                continue;
            }
            userQuick.addView(chip(q.optString("label"), new View.OnClickListener() {
                public void onClick(View v) {
                    runQuick(q);
                }
            }), gapRight());
        }
    }

    /** Фразу пользователь отправляет сам; программы и сайты открывает сервер с проверкой прав. */
    private void runQuick(JSONObject q) {
        final String id = q.optString("id");
        request("Выполняю...", new Job() {
            public Api.Reply call(Api api) throws Exception {
                return api.send("POST", "/api/profile/quick/" + Uri.encode(id) + "/run", null);
            }
        }, new Done() {
            public void ok(JSONObject r) {
                if (!r.optString("say").isEmpty()) {
                    compose(r.optString("say"), true);
                } else if ("desktop".equals(r.optString("screen"))) {
                    show(FILES);
                    section(true);
                    browser.desktop();
                } else if ("recent".equals(r.optString("screen"))) {
                    show(FILES);
                    section(false);
                } else if ("send_to_pc".equals(r.optString("screen"))) {
                    sendToPc();
                } else if (!r.optString("text").isEmpty()) {
                    notice(r.optString("text"));
                }
            }
        });
    }

    /** «Открой …» — первая папка проводника; пока он не открывался, кнопки нет. */
    private void drawFolderChip() {
        String name = browser.firstFolder();
        folderChip.setText("Открой " + name);
        folderChip.setVisibility(name.isEmpty() ? View.GONE : View.VISIBLE);
    }

    private TextView chip(String label, View.OnClickListener listener) {
        TextView view = text(label, 14, Palette.TEXT, false);
        view.setTypeface(Fonts.plex(this, 500));
        view.setGravity(Gravity.CENTER);
        view.setSingleLine(true);
        view.setPadding(dp(14), 0, dp(14), 0);
        view.setMinHeight(dp(Ui.ICON));
        pressable(view, Ui.outlined(this, Palette.GLASS, Palette.LINE, 1));
        view.setOnClickListener(listener);
        return view;
    }

    private LinearLayout.LayoutParams gapRight() {
        LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(-2, dp(Ui.ICON));
        params.rightMargin = dp(8);
        return params;
    }

    // ---------- элементы интерфейса ----------

    private void settings() {
        startActivity(new Intent(this, SettingsActivity.class));
        overridePendingTransition(android.R.anim.fade_in, android.R.anim.fade_out);
    }

    private void ready() {
        busy = false;
        enable(mic, true);
        mic.setImageDrawable(new Icons(Icons.MIC, Palette.TEXT));
        enable(sendButton, true);
        setStatus("Готов");
    }

    private void setStatus(String text) {
        status.setText(text);
        status.setVisibility(text.isEmpty() || text.equals("Готов") ? View.GONE : View.VISIBLE);
    }

    private void enable(View view, boolean on) {
        view.setEnabled(on);
        view.setAlpha(on ? 1f : 0.45f);
    }

    private void error(String text) {
        errors.add(text);
        bubble(text, false, Palette.ERROR_BUBBLE);
    }

    /** color 0 — ответ Jarvis: текст без пузыря. */
    private void bubble(CharSequence text, boolean mine, int color) {
        TextView view = text("", color == 0 ? 16 : 15, Palette.TEXT, false);
        if (mine) {
            view.setTypeface(Fonts.plex(this, 500));
        }
        view.setText(text);
        view.setTextIsSelectable(true);
        view.setLineSpacing(dp(3), 1f);
        LinearLayout line = column();
        line.setGravity(mine ? Gravity.END : Gravity.START);
        if (color == 0) {
            line.addView(text("J.a.r.v.i.s.", 12, Palette.MUTED, true), spaced(-2, 0));
            line.addView(view, spaced(-2, 4));
        } else {
            view.setPadding(dp(14), dp(12), dp(14), dp(12));
            view.setMaxWidth(getResources().getDisplayMetrics().widthPixels * 2 / 3);
            view.setBackground(mine ? Ui.outlined(this, Palette.SURFACE_2, (Palette.ACCENT & 0xFFFFFF) | 0x47000000, 1)
                    : Ui.outlined(this, color, Palette.LINE, 1)); // своё — тёмно-синяя карточка, как в окне на ПК
            line.addView(view, spaced(-2, 0));
        }
        feed.addView(line, spaced(-1, 18));
        scrollDown();
    }

    /** Кнопки и карточки под сообщением. */
    private void add(View view) {
        feed.addView(view, spaced(-2, 8));
        scrollDown();
    }

    private void scrollDown() {
        if (still) {
            return;
        }
        scroll.post(new Runnable() {
            public void run() {
                scroll.fullScroll(View.FOCUS_DOWN);
            }
        });
    }

    private TextView pill(String label, boolean primary, View.OnClickListener listener) {
        TextView view = text(label, 14, primary ? Palette.ON_ACCENT : Palette.TEXT, true);
        view.setSingleLine(true);
        view.setMinHeight(dp(Ui.ICON)); // после setSingleLine: она сбрасывает высоту
        view.setEllipsize(TextUtils.TruncateAt.MIDDLE);
        view.setMaxWidth(getResources().getDisplayMetrics().widthPixels * 4 / 5);
        view.setGravity(Gravity.CENTER);
        view.setPadding(dp(16), dp(9), dp(16), dp(9));
        pressable(view, primary ? Ui.accent(this)
                : Ui.outlined(this, Palette.GLASS, Palette.LINE, 1));
        view.setOnClickListener(listener);
        return view;
    }

    /** Строка списка: иконка, заголовок и подпись; кнопку добавляет вызывающий. */
    private LinearLayout listItem(int kind, String title, String note) {
        LinearLayout item = row();
        item.setPadding(dp(14), dp(12), dp(14), dp(12));
        item.setBackground(Ui.outlined(this, Palette.GLASS, Palette.LINE, 1));
        item.addView(icon(kind, Palette.TEXT), new LinearLayout.LayoutParams(dp(26), dp(26)));
        LinearLayout words = column();
        words.setPadding(dp(12), 0, dp(10), 0);
        TextView name = text(title, 15, Palette.TEXT, true);
        name.setMaxLines(2);
        name.setEllipsize(TextUtils.TruncateAt.END);
        words.addView(name);
        TextView small = text(note, 13, Palette.MUTED, false);
        small.setPadding(0, dp(2), 0, 0);
        words.addView(small);
        item.addView(words, new LinearLayout.LayoutParams(0, -2, 1));
        return item;
    }

    private View empty(int kind, String title, String body, String action, View.OnClickListener listener) {
        LinearLayout box = column();
        box.setGravity(Gravity.CENTER_HORIZONTAL);
        box.setPadding(dp(22), dp(28), dp(22), dp(24));
        box.setBackground(Ui.outlined(this, Palette.GLASS, Palette.LINE, 1));
        box.addView(icon(kind, Palette.TEXT), new LinearLayout.LayoutParams(dp(32), dp(32)));
        TextView head = Ui.heading(this, title, 17, 600);
        head.setPadding(0, dp(14), 0, dp(6));
        head.setGravity(Gravity.CENTER);
        box.addView(head, new LinearLayout.LayoutParams(-1, -2));
        TextView words = text(body, 14, Palette.MUTED, false);
        words.setGravity(Gravity.CENTER);
        box.addView(words);
        box.addView(pill(action, true, listener), spaced(-2, 16));
        return box;
    }

    private ImageView icon(int kind, int color) {
        ImageView image = new ImageView(this);
        image.setImageDrawable(new Icons(kind, color));
        return image;
    }

    /** Значок без рамки. */
    private ImageView iconButton(int kind, int color, String label, View.OnClickListener listener) {
        ImageView image = icon(kind, color);
        image.setPadding(dp(11), dp(11), dp(11), dp(11));
        image.setBackground(new RippleDrawable(ColorStateList.valueOf(Palette.RIPPLE), null, null));
        image.setContentDescription(label);
        image.setOnClickListener(listener);
        return image;
    }

    private void pressable(View view, Drawable shape) {
        Ui.pressable(view, shape);
    }

    private GradientDrawable rounded(int color, int radius) {
        return Ui.rounded(this, color, radius);
    }

    private TextView text(String value, float sp, int color, boolean bold) {
        return Ui.text(this, value, sp, color, bold);
    }

    private View scrolling(View content) {
        ScrollView view = new ScrollView(this);
        view.setFillViewport(true);
        view.addView(content);
        return view;
    }

    private LinearLayout.LayoutParams spaced(int width, int top) {
        return Ui.spaced(this, width, top);
    }

    /** Равные по высоте ячейки ряда; left — отступ слева. */
    private LinearLayout.LayoutParams cell(int left) {
        LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(0, -1, 1);
        params.leftMargin = dp(left);
        return params;
    }

    private LinearLayout row() {
        return Ui.row(this);
    }

    private LinearLayout column() {
        return Ui.column(this);
    }

    private int dp(int value) {
        return Ui.dp(this, value);
    }

    @Override
    public void onRequestPermissionsResult(int code, String[] permissions, int[] results) {
        if (code != ASK_MIC) {
            return;
        }
        if (results.length > 0 && results[0] == PackageManager.PERMISSION_GRANTED) {
            startRecording();
        } else {
            error("Без доступа к микрофону голос не записать. Разрешите его в настройках приложения.");
        }
    }

    @Override
    protected void onStop() {
        visible = false;
        handler.removeCallbacks(poll);
        stopRecording(false); // в фоне микрофон не слушаем
        super.onStop();
    }

    @Override
    protected void onDestroy() {
        tts.shutdown();
        super.onDestroy();
    }
}
