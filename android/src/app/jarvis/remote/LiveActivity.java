package app.jarvis.remote;

import android.Manifest;
import android.app.Activity;
import android.app.AlertDialog;
import android.content.Context;
import android.content.DialogInterface;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.graphics.Bitmap;
import android.media.AudioAttributes;
import android.media.AudioFormat;
import android.media.AudioManager;
import android.media.AudioRecord;
import android.media.AudioTrack;
import android.media.MediaRecorder;
import android.media.audiofx.AcousticEchoCanceler;
import android.media.audiofx.NoiseSuppressor;
import android.net.Uri;
import android.os.Bundle;
import android.provider.MediaStore;
import android.util.Base64;
import android.view.View;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.util.ArrayDeque;
import java.util.Arrays;
import java.util.concurrent.LinkedBlockingQueue;

/** JARVIS Live на телефоне (server/LIVE.md): разговор в реальном времени через сервер Джарвиса. Ключ Gemini на
 *  телефоне не хранится. Микрофон — только пока экран открыт и идёт сессия: при уходе в фон, ошибке и обрыве
 *  сессия закрывается, сама не возобновляется и не переподключается. Звук нигде не сохраняется. */
public final class LiveActivity extends Activity {
    static final int IN_RATE = 16000, OUT_RATE = 24000;
    static final int CHUNK = IN_RATE / 10 * 2;    // 100 мс PCM16
    static final int OUT_QUEUE = 100;             // фрагментов ответа в очереди, не больше
    static final int ECHO_TAIL = 300;             // мс: столько после последнего звука ещё может прийти эхо
    static final int BEFORE = 3;                  // кадров по 100 мс до перебивания уходят вместе с ним
    private static final int ASK_MIC = 41, PICK = 42, SHOOT = 43, SAVE = 44;
    private final Transfers.Saver saver = new Transfers.Saver(this, SAVE);

    private SharedPreferences prefs;
    private AudioManager audio;
    private Emblem emblem;
    private TextView title, hint, meter, said, answer, screenNote, output;
    private LinearLayout confirms;
    private LinearLayout results; // карточки поиска: до нового поиска или конца разговора
    private ImageButtonRow rowButtons;
    private volatile LiveSocket socket;
    private volatile boolean running, muted, speaking, choosing;
    private volatile boolean cut;          // пользователь перебил: остаток ответа не играет до конца хода
    private volatile long playingUntil;    // до этого времени из динамика может звучать ответ
    private AudioRecord record;
    private AudioTrack track;
    private AcousticEchoCanceler canceler;
    private NoiseSuppressor suppressor;
    private LiveAudio route;
    private final LinkedBlockingQueue<byte[]> playback = new LinkedBlockingQueue<byte[]>(OUT_QUEUE);
    private final AudioManager.OnAudioFocusChangeListener focus = new AudioManager.OnAudioFocusChangeListener() {
        public void onAudioFocusChange(int change) {
            if (change != AudioManager.AUDIOFOCUS_LOSS && change != AudioManager.AUDIOFOCUS_LOSS_TRANSIENT) return;
            runOnUiThread(new Runnable() {
                public void run() { // звонок или другое приложение: Live уступает и не возобновляется сам
                    if (running) end("Разговор завершён: звук нужен звонку или другому приложению.");
                }
            });
        }
    };
    private String state = "closed";

    /** Состояние сервера → вид сферы. */
    static int look(String state) {
        switch (state) {
            case "listening": case "interrupted": return Emblem.LISTENING;
            case "processing": return Emblem.THINKING;
            case "speaking": return Emblem.SPEAKING;
            case "waiting_confirmation": return Emblem.CONFIRM;
            case "error": return Emblem.ERROR;
            case "connecting": case "reconnecting": return Emblem.IDLE;
            default: return Emblem.OFF;
        }
    }

    static String titleOf(String state) {
        switch (state) {
            case "connecting": return "Подключаюсь";
            case "reconnecting": return "Переподключаюсь";
            case "listening": case "interrupted": return "Слушаю";
            case "processing": return "Думаю";
            case "speaking": return "Говорю";
            case "waiting_confirmation": return "Жду кнопку";
            case "error": return "Ошибка";
            default: return "Завершено";
        }
    }

    static String clock(int seconds) {
        return seconds / 60 + ":" + (seconds % 60 < 10 ? "0" : "") + seconds % 60;
    }

    @Override
    protected void onCreate(Bundle saved) {
        super.onCreate(saved);
        prefs = getSharedPreferences("settings", MODE_PRIVATE);
        audio = (AudioManager) getSystemService(Context.AUDIO_SERVICE);
        setVolumeControlStream(AudioManager.STREAM_MUSIC); // громкость Live — мультимедийная
        Backdrop.apply(this);
        setContentView(build());
        route = new LiveAudio(audio, prefs, new Runnable() {
            public void run() {
                output.setText("Звук: " + route.label());
            }
        });
        show("closed", "");
        if (prefs.getBoolean("liveConsent", false)) begin();
        else consent();
    }

    private int dp(int v) {
        return Ui.dp(this, v);
    }

    private View build() {
        LinearLayout root = Ui.column(this);
        root.setPadding(dp(Ui.SIDE), 0, dp(Ui.SIDE), dp(24));
        LinearLayout head = Ui.row(this);
        head.setPadding(0, dp(Ui.TOP), 0, dp(12));
        head.addView(Ui.title(this, "J.a.r.v.i.s. Live", 22), new LinearLayout.LayoutParams(0, -2, 1));
        head.addView(Ui.pill(this, "Standard", false, new View.OnClickListener() {
            public void onClick(View v) {
                prefs.edit().putString("voiceMode", "standard").apply();
                end("");
                VoiceActivity.open = true;
                startActivity(new Intent(LiveActivity.this, VoiceActivity.class));
                finish();
            }
        }));
        title = Ui.text(this, "", 14, Palette.TEXT, true);
        title.setPadding(dp(12), 0, 0, 0);
        title.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
        head.addView(title);
        root.addView(head);
        root.addView(Ui.line(this, Palette.LINE), new LinearLayout.LayoutParams(-1, Math.max(1, dp(1))));

        LinearLayout words = Ui.column(this);
        emblem = new Emblem(this);
        emblem.setContentDescription("Эмблема Jarvis");
        words.addView(emblem, new LinearLayout.LayoutParams(-1, dp(280)));
        hint = Ui.text(this, "", 14, Palette.MUTED, false);
        hint.setMinLines(2);
        words.addView(hint, Ui.spaced(this, -1, 8));
        meter = Ui.text(this, "", 13, Palette.MUTED, false);
        words.addView(meter, Ui.spaced(this, -1, 4));
        output = Ui.pill(this, "Звук: " + LiveAudio.title(prefs.getString("liveOutput", LiveAudio.AUTO)), false,
                new View.OnClickListener() {
                    public void onClick(View v) {
                        chooseOutput();
                    }
                });
        output.setContentDescription("Куда звучит Live");
        LinearLayout outputRow = Ui.row(this);
        outputRow.addView(output);
        words.addView(outputRow, Ui.spaced(this, -1, 8));
        screenNote = Ui.text(this, "", 14, Palette.DANGER, true);
        words.addView(screenNote, Ui.spaced(this, -1, 4));
        said = Ui.heading(this, "", 24, 500);
        words.addView(said, Ui.spaced(this, -1, 8));
        answer = Ui.text(this, "", 16, Palette.TEXT, false);
        words.addView(answer, Ui.spaced(this, -1, 10));
        confirms = Ui.column(this);
        words.addView(confirms, new LinearLayout.LayoutParams(-1, -2));
        results = Ui.column(this);
        words.addView(results, Ui.spaced(this, -1, 12));
        ScrollView scroll = new ScrollView(this);
        scroll.setFillViewport(true);
        scroll.addView(words);
        root.addView(scroll, new LinearLayout.LayoutParams(-1, 0, 1));

        rowButtons = new ImageButtonRow();
        LinearLayout buttons = Ui.row(this);
        buttons.setPadding(0, dp(16), 0, 0);
        rowButtons.mute = Ui.button(this, Icons.MIC, "Микрофон", false, Palette.TEXT, Palette.LINE,
                new View.OnClickListener() {
                    public void onClick(View v) {
                        toggleMute();
                    }
                });
        buttons.addView(rowButtons.mute, new LinearLayout.LayoutParams(0, -2, 1));
        LinearLayout photo = Ui.button(this, Icons.IMAGE, "Фото", false, Palette.TEXT, Palette.LINE,
                new View.OnClickListener() {
                    public void onClick(View v) {
                        pickImage();
                    }
                });
        buttons.addView(photo, gap());
        LinearLayout camera = Ui.button(this, Icons.CAMERA, "Снимок", false, Palette.TEXT, Palette.LINE,
                new View.OnClickListener() {
                    public void onClick(View v) {
                        shoot();
                    }
                });
        buttons.addView(camera, gap());
        rowButtons.end = Ui.button(this, -1, "Завершить", true, Palette.ON_ACCENT, 0, new View.OnClickListener() {
            public void onClick(View v) {
                if (running) end("Разговор завершён.");
                else begin(); // снова — только по нажатию
            }
        });
        buttons.addView(rowButtons.end, gap());
        root.addView(buttons);
        return root;
    }

    private static final class ImageButtonRow {
        LinearLayout mute, end;
    }

    private LinearLayout.LayoutParams gap() {
        LinearLayout.LayoutParams p = new LinearLayout.LayoutParams(0, -2, 1);
        p.leftMargin = dp(8);
        return p;
    }

    private void consent() {
        new AlertDialog.Builder(this)
                .setTitle("JARVIS Live")
                .setMessage("В режиме Live ваш голос в реальном времени передаётся в Gemini Live API (Google) через "
                        + "ваш сервер Джарвиса. Это может расходовать платную квоту. Фото и снимки отправляются "
                        + "только кнопкой. Продолжить?")
                .setNegativeButton("Отмена", new DialogInterface.OnClickListener() {
                    public void onClick(DialogInterface d, int w) {
                        finish();
                    }
                })
                .setPositiveButton("Продолжить", new DialogInterface.OnClickListener() {
                    public void onClick(DialogInterface d, int w) {
                        prefs.edit().putBoolean("liveConsent", true).apply();
                        begin();
                    }
                }).setCancelable(false).show();
    }

    // ---------- сессия ----------

    private void begin() {
        if (running) return;
        if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(new String[] {Manifest.permission.RECORD_AUDIO}, ASK_MIC);
            return;
        }
        running = true;
        muted = false;
        said.setText("");
        answer.setText("");
        confirms.removeAllViews();
        show("connecting", "Проверяю, доступен ли Live…");
        final Api api = new Api(prefs.getString("url", ""), prefs.getString("key", ""));
        final String base = prefs.getString("url", "");
        final String chat = chatId();
        new Thread(new Runnable() {
            public void run() {
                try {
                    Api.Reply status = api.send("GET", "/api/live/status", null);
                    if (status.status == 404) throw new IOException("Сервер не поддерживает Live: обновите его.");
                    JSONObject s = new JSONObject(status.body);
                    if (status.status != 200) throw new IOException(s.optString("detail", "Live недоступен."));
                    if (!s.optBoolean("available")) throw new IOException(s.optString("reason", "Live недоступен."));
                    Api.Reply ticket = api.send("POST", "/api/live/ticket", null);
                    JSONObject t = new JSONObject(ticket.body);
                    if (ticket.status != 200) throw new IOException(t.optString("detail", "Live недоступен."));
                    LiveSocket ws = new LiveSocket();
                    ws.connect(base, "/api/live/ws?ticket=" + Uri.encode(t.getString("ticket")), listener);
                    if (!running) {
                        ws.close();
                        return;
                    }
                    socket = ws;
                    ws.sendText(new JSONObject().put("type", "start").put("chat_id", chat).toString());
                    startAudio();
                } catch (final Exception e) {
                    runOnUiThread(new Runnable() {
                        public void run() {
                            fail(e instanceof IOException && e.getMessage() != null ? e.getMessage()
                                    : "Нет связи с сервером.");
                        }
                    });
                }
            }
        }, "live-start").start();
    }

    private String chatId() {
        String id = prefs.getString("session", "");
        return id.isEmpty() ? Chats.draft(prefs) : id;
    }

    private final LiveSocket.Listener listener = new LiveSocket.Listener() {
        public void onText(final String text) {
            runOnUiThread(new Runnable() {
                public void run() {
                    event(text);
                }
            });
        }

        public void onBinary(byte[] data) {
            if (running && !playback.offer(data)) {
                // телефон не успевает: старое не копится
            }
        }

        public void onClosed(final String why) {
            runOnUiThread(new Runnable() {
                public void run() {
                    if (running) end(why);
                }
            });
        }
    };

    private void event(String text) {
        try {
            JSONObject m = new JSONObject(text);
            String type = m.optString("type");
            if (type.equals("state")) {
                show(m.optString("state"), null);
            } else if (type.equals("transcript")) {
                (m.optString("role").equals("user") ? said : answer).setText(m.optString("text"));
            } else if (type.equals("interrupted")) {
                silence(); // поздние фрагменты прерванного ответа не играют
                cut = false;
            } else if (type.equals("confirm")) {
                JSONArray items = m.optJSONArray("items");
                for (int i = 0; items != null && i < items.length(); i++) confirms.addView(card(items.getJSONObject(i)));
            } else if (type.equals("usage")) {
                // null — внутреннего предела нет (без ограничения в день или длинная сессия)
                meter.setText(clock(m.optInt("elapsed")) + " · "
                        + (m.isNull("session_left") ? "сессия без ограничения" : "до конца сессии "
                        + clock(m.optInt("session_left"))) + " · "
                        + (m.isNull("daily_left") ? "сегодня " + m.optInt("used_today") / 60 + " мин"
                        : "сегодня осталось " + m.optInt("daily_left") / 60 + " мин"));
            } else if (type.equals("warning") || type.equals("notice")) {
                hint.setText(m.optString("message"));
            } else if (type.equals("task")) {
                hint.setText("Задача запущена. Результат появится в чате.");
            } else if (type.equals("search")) { // те же карточки, что в чате
                results.removeAllViews();
                results.addView(SearchCards.build(this, m.getJSONObject("search"), SearchCards.remote(this,
                        new Api(prefs.getString("url", ""), prefs.getString("key", "")), chatId(), new Runnable() {
                            public void run() {
                                hint.setText("Скажите «покажи ещё».");
                            }
                        })));
            } else if (type.equals("studio")) { // созданный материал — карточкой, как в чате (server/STUDIO.md)
                results.removeAllViews();
                results.addView(saver.studio(new Api(prefs.getString("url", ""), prefs.getString("key", "")),
                        m.optJSONArray("studio"), new Transfers.Done() {
                            public void finished(String report) {
                                hint.setText(report);
                            }
                        }));
            } else if (type.equals("files")) { // карточка файла с ПК, как в чате (server/FILES.md)
                results.removeAllViews();
                results.addView(saver.cards(m.optJSONArray("files")));
            } else if (type.equals("confirmed")) { // кнопку нажали здесь или на другом устройстве; итог скажет модель
                confirms.removeAllViews();
                answer.setText(m.optString("text"));
            } else if (type.equals("open_url")) { // «открой на телефоне» в разговоре
                SearchCards.openHere(this, m.optString("url"));
            } else if (type.equals("video")) {
                screenNote.setText("off".equals(m.optString("source")) ? "" : "● Кадры передаются в Gemini");
            } else if (type.equals("error")) {
                fail(m.optString("message"));
            } else if (type.equals("closed")) {
                end(m.optString("reason"));
            }
        } catch (Exception ignored) {
            // неизвестное сообщение нового сервера пропускается
        }
    }

    private View card(final JSONObject item) {
        final LinearLayout box = Ui.card(this);
        box.addView(Ui.text(this, item.optString("text"), 15, Palette.TEXT, false)); // без разметки
        LinearLayout row = Ui.row(this);
        for (final boolean approve : new boolean[] {false, true}) {
            row.addView(Ui.pill(this, approve ? "Разрешить" : "Отмена", approve, new View.OnClickListener() {
                public void onClick(View v) {
                    confirms.removeView(box);
                    final Api api = new Api(prefs.getString("url", ""), prefs.getString("key", ""));
                    new Thread(new Runnable() {
                        public void run() {
                            String reply;
                            try {
                                Api.Reply r = api.confirm(item.optString("id"), approve);
                                JSONObject body = new JSONObject(r.body);
                                reply = body.optString("reply_text", body.optString("detail", ""));
                            } catch (Exception e) {
                                reply = "Нет связи с сервером.";
                            }
                            final String shown = reply;
                            runOnUiThread(new Runnable() {
                                public void run() {
                                    answer.setText(shown);
                                }
                            });
                        }
                    }).start();
                }
            }));
        }
        box.addView(row);
        return box;
    }

    private void show(String next, String text) {
        state = next;
        emblem.setState(look(next));
        title.setText(titleOf(next));
        if (text != null) hint.setText(text);
        else if (next.equals("listening")) hint.setText(route.echoRisk()
                ? "Говорите. Чтобы перебить, говорите громче ответа." : "Говорите. Можно перебивать.");
        else if (next.equals("waiting_confirmation")) hint.setText("Нажмите кнопку. Голосом подтвердить нельзя.");
        speaking = next.equals("speaking");
        if (!speaking) cut = false; // ход закончен: следующий ответ играет
        TextView label = (TextView) rowButtons.end.getChildAt(rowButtons.end.getChildCount() - 1);
        label.setText(running ? "Завершить" : "Начать снова");
    }

    private void fail(String why) {
        end(null);
        show("error", why == null || why.isEmpty() ? "Live недоступен." : why
                + "\nОбычный голосовой режим работает: кнопка «Standard».");
    }

    private void end(String reason) {
        running = false;
        LiveSocket ws = socket;
        socket = null;
        if (ws != null) {
            try {
                ws.sendText("{\"type\":\"end\"}");
            } catch (IOException ignored) {
                // уже закрыто
            }
            ws.close();
        }
        stopAudio();
        if (reason != null) show("closed", reason.isEmpty() ? "Разговор завершён." : reason);
    }

    private void toggleMute() {
        muted = !muted;
        LiveSocket ws = socket;
        try {
            if (ws != null) ws.sendText("{\"type\":\"" + (muted ? "mute" : "unmute") + "\"}");
        } catch (IOException ignored) {
            // закроется само
        }
        hint.setText(muted ? "Микрофон выключен: Gemini вас не слышит." : "Микрофон включён.");
    }

    // ---------- звук: AudioRecord 16 кГц → сервер, сервер → AudioTrack 24 кГц ----------

    private void startAudio() throws IOException {
        boolean call = route.callWanted() && audio.getMode() == AudioManager.MODE_NORMAL;
        final int stream = call ? AudioManager.STREAM_VOICE_CALL : AudioManager.STREAM_MUSIC;
        if (audio.requestAudioFocus(focus, stream, AudioManager.AUDIOFOCUS_GAIN_TRANSIENT)
                != AudioManager.AUDIOFOCUS_REQUEST_GRANTED) {
            throw new IOException("Звук занят: идёт звонок или другое приложение.");
        }
        int min = AudioRecord.getMinBufferSize(IN_RATE, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT);
        // Источник со встроенным эхо- и шумоподавлением; режим AudioManager он не меняет.
        final AudioRecord rec = new AudioRecord(MediaRecorder.AudioSource.VOICE_COMMUNICATION, IN_RATE,
                AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT, Math.max(min, CHUNK * 4));
        if (rec.getState() != AudioRecord.STATE_INITIALIZED) {
            rec.release();
            throw new IOException("Микрофон занят другим приложением.");
        }
        if (AcousticEchoCanceler.isAvailable()) {
            canceler = AcousticEchoCanceler.create(rec.getAudioSessionId());
            if (canceler != null) canceler.setEnabled(true);
        }
        if (NoiseSuppressor.isAvailable()) {
            suppressor = NoiseSuppressor.create(rec.getAudioSessionId());
            if (suppressor != null) suppressor.setEnabled(true);
        }
        call = route.prepare(); // режим связи — только выбранный пользователем и не во время звонка
        runOnUiThread(new Runnable() {
            public void run() {
                setVolumeControlStream(stream);
            }
        });
        int outMin = AudioTrack.getMinBufferSize(OUT_RATE, AudioFormat.CHANNEL_OUT_MONO, AudioFormat.ENCODING_PCM_16BIT);
        final int outBytes = Math.max(outMin, OUT_RATE);
        final AudioTrack out = new AudioTrack(new AudioAttributes.Builder()
                .setUsage(call ? AudioAttributes.USAGE_VOICE_COMMUNICATION : AudioAttributes.USAGE_MEDIA)
                .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH).build(),
                new AudioFormat.Builder().setSampleRate(OUT_RATE).setChannelMask(AudioFormat.CHANNEL_OUT_MONO)
                        .setEncoding(AudioFormat.ENCODING_PCM_16BIT).build(),
                outBytes, AudioTrack.MODE_STREAM, rec.getAudioSessionId());
        record = rec;
        track = out;
        cut = false;
        playingUntil = 0;
        route.attach(rec, out);
        rec.startRecording();
        out.play();
        new Thread(new Runnable() {
            public void run() {
                byte[] buffer = new byte[CHUNK];
                short[] frame = new short[Vad.FRAME];
                ArrayDeque<byte[]> before = new ArrayDeque<byte[]>();
                Barge barge = null;
                while (running && record == rec) {
                    int n = rec.read(buffer, 0, buffer.length);
                    if (n <= 0) {
                        if (n < 0) break;
                        continue;
                    }
                    float level = loudness(buffer, n);
                    if (!speaking) post(level);
                    LiveSocket ws = socket;
                    if (ws == null || muted || choosing) {
                        barge = null;
                        before.clear();
                        continue;
                    }
                    if (System.currentTimeMillis() < playingUntil && route.echoRisk()) {
                        // Ответ звучит не в наушники: микрофон уходит в Gemini, только когда человек заговорил
                        // громче эха (Barge), — иначе Джарвис услышал бы сам себя. Тогда ответ замолкает здесь же.
                        if (barge == null) barge = new Barge();
                        if (!heard(barge, buffer, n, frame)) {
                            before.addLast(Arrays.copyOf(buffer, n));
                            if (before.size() > BEFORE) before.removeFirst();
                            continue;
                        }
                        silence();
                        cut = true;
                    } else {
                        before.clear(); // эхо без перебивания не отправляется
                    }
                    barge = null;
                    try {
                        while (!before.isEmpty()) {
                            byte[] early = before.removeFirst();
                            ws.sendBinary(early, early.length);
                        }
                        ws.sendBinary(buffer, n);
                    } catch (IOException e) {
                        break;
                    }
                }
            }
        }, "live-mic").start();
        final long outMillis = outBytes * 1000L / (OUT_RATE * 2);
        new Thread(new Runnable() {
            public void run() {
                while (running && track == out) {
                    try {
                        byte[] chunk = playback.poll(200, java.util.concurrent.TimeUnit.MILLISECONDS);
                        if (chunk != null && track == out && !cut) {
                            out.write(chunk, 0, chunk.length);
                            // write ждёт места в буфере: после него звучит не больше буфера
                            if (!cut) playingUntil = System.currentTimeMillis() + outMillis + ECHO_TAIL;
                            post(loudness(chunk, chunk.length));
                        }
                    } catch (Exception e) {
                        break;
                    }
                }
            }
        }, "live-play").start();
    }

    /** Заговорил ли человек поверх ответа: кадры по 20 мс из PCM16. */
    static boolean heard(Barge barge, byte[] pcm, int length, short[] frame) {
        boolean spoke = false;
        for (int at = 0; at + 1 < length; ) {
            int count = 0;
            for (; count < frame.length && at + 1 < length; at += 2) {
                frame[count++] = (short) ((pcm[at] & 0xFF) | (pcm[at + 1] << 8));
            }
            if (barge.add(Vad.level(frame, count))) spoke = true;
        }
        return spoke;
    }

    /** Ответ замолкает сразу: очередь и буфер AudioTrack сбрасываются. */
    private void silence() {
        playback.clear();
        playingUntil = 0;
        AudioTrack t = track;
        if (t != null) {
            try {
                t.pause();
                t.flush();
                t.play();
            } catch (IllegalStateException ignored) {
                // поток уже закрыт
            }
        }
    }

    static float loudness(byte[] pcm, int length) {
        double sum = 0;
        int count = length / 2;
        for (int i = 0; i + 1 < length; i += 2) {
            short v = (short) ((pcm[i] & 0xFF) | (pcm[i + 1] << 8));
            sum += (double) v * v;
        }
        return count == 0 ? 0 : (float) Math.min(1, Math.sqrt(sum / count) / 6000);
    }

    private void post(final float level) {
        emblem.post(new Runnable() {
            public void run() {
                emblem.setLoudness(level); // настоящая громкость микрофона или ответа
            }
        });
    }

    private void stopAudio() {
        playback.clear();
        AudioRecord rec = record;
        record = null;
        if (rec != null) {
            try {
                rec.stop();
            } catch (IllegalStateException ignored) {
                // не успел начать
            }
            rec.release();
        }
        AudioTrack out = track;
        track = null;
        if (out != null) {
            try {
                out.stop();
            } catch (IllegalStateException ignored) {
                // не играл
            }
            out.release();
        }
        if (canceler != null) canceler.release();
        if (suppressor != null) suppressor.release();
        canceler = null;
        suppressor = null;
        route.detach(); // свой запрос маршрутизации сброшен, режим возвращён
        audio.abandonAudioFocus(focus);
        playingUntil = 0;
        cut = false;
        runOnUiThread(new Runnable() {
            public void run() {
                setVolumeControlStream(AudioManager.STREAM_MUSIC);
            }
        });
    }

    // ---------- куда звучит: автоматически, динамики, наушники ----------

    private void chooseOutput() {
        final String[] keys = {LiveAudio.AUTO, LiveAudio.SPEAKER, LiveAudio.HEADSET};
        String[] names = {LiveAudio.title(keys[0]), LiveAudio.title(keys[1]),
                route.hasHeadset() ? LiveAudio.title(keys[2]) : "Наушники (не подключены)"};
        int checked = Arrays.asList(keys).indexOf(route.choice());
        AlertDialog.Builder dialog = new AlertDialog.Builder(this).setTitle("Звук Live")
                .setSingleChoiceItems(names, checked, new DialogInterface.OnClickListener() {
                    public void onClick(DialogInterface d, int which) {
                        route.choose(keys[which]);
                        if (keys[which].equals(LiveAudio.HEADSET) && !route.hasHeadset()) {
                            hint.setText("Наушники не подключены: звук идёт через динамики телефона.");
                        }
                        d.dismiss();
                    }
                })
                .setNegativeButton("Закрыть", null);
        if (LiveAudio.callAvailable()) { // запасной вариант для телефонов, где эхоподавление работает лишь в нём
            final boolean on = route.callWanted();
            dialog.setNeutralButton(on ? "Режим связи: вкл" : "Режим связи: выкл", new DialogInterface.OnClickListener() {
                public void onClick(DialogInterface d, int which) {
                    route.setCallWanted(!on);
                    hint.setText(on ? "Режим связи выключен: громкость мультимедийная."
                            : "Режим связи: эхоподавление сильнее, громкость — как у звонка.");
                    if (running) restartAudio();
                }
            });
        }
        dialog.show();
    }

    private void restartAudio() {
        stopAudio();
        new Thread(new Runnable() {
            public void run() {
                try {
                    if (running) startAudio();
                } catch (final IOException e) {
                    runOnUiThread(new Runnable() {
                        public void run() {
                            fail(e.getMessage());
                        }
                    });
                }
            }
        }, "live-audio").start();
    }

    // ---------- изображения: только кнопкой, отдельными кадрами ----------

    private void pickImage() {
        if (!running) return;
        Intent intent = new Intent(Intent.ACTION_GET_CONTENT).setType("image/*").addCategory(Intent.CATEGORY_OPENABLE);
        startActivityForResult(intent, PICK);
    }

    private void shoot() {
        if (!running) return;
        try {
            startActivityForResult(new Intent(MediaStore.ACTION_IMAGE_CAPTURE), SHOOT); // системная камера
        } catch (Exception e) {
            hint.setText("Камера недоступна.");
        }
    }

    @Override
    protected void onActivityResult(int code, int result, Intent data) {
        super.onActivityResult(code, result, data);
        if (saver.result(code, result, data, new Api(prefs.getString("url", ""), prefs.getString("key", "")),
                new Transfers.Done() {
                    public void finished(String report) {
                        hint.setText(report);
                    }
                })) {
            return;
        }
        if (result != RESULT_OK || data == null || !running) return;
        byte[] bytes = null;
        try {
            if (code == PICK && data.getData() != null) {
                bytes = read(data.getData());
            } else if (code == SHOOT && data.getExtras() != null) {
                Bitmap shot = (Bitmap) data.getExtras().get("data");
                ByteArrayOutputStream out = new ByteArrayOutputStream();
                if (shot != null) shot.compress(Bitmap.CompressFormat.JPEG, 90, out);
                bytes = out.toByteArray();
            }
        } catch (IOException e) {
            hint.setText(e.getMessage());
        }
        if (bytes == null || bytes.length == 0) return;
        final String json;
        try {
            json = new JSONObject().put("type", "image").put("data", Base64.encodeToString(bytes, Base64.NO_WRAP))
                    .toString();
        } catch (Exception e) {
            return;
        }
        final LiveSocket ws = socket;
        if (ws == null) return;
        hint.setText("Изображение отправлено в Gemini. Спросите о нём голосом.");
        new Thread(new Runnable() {
            public void run() {
                try {
                    ws.sendText(json);
                } catch (IOException ignored) {
                    // сессия закроется сама
                }
            }
        }).start();
    }

    private byte[] read(Uri uri) throws IOException {
        InputStream in = getContentResolver().openInputStream(uri);
        if (in == null) throw new IOException("Файл не открылся.");
        try {
            ByteArrayOutputStream out = new ByteArrayOutputStream();
            byte[] buf = new byte[16384];
            for (int n; (n = in.read(buf)) > 0; ) {
                out.write(buf, 0, n);
                if (out.size() > 7 * 1024 * 1024) throw new IOException("Изображение больше 7 МБ.");
            }
            return out.toByteArray();
        } finally {
            in.close();
        }
    }

    @Override
    public void onRequestPermissionsResult(int code, String[] permissions, int[] results) {
        if (code != ASK_MIC) return;
        if (results.length > 0 && results[0] == PackageManager.PERMISSION_GRANTED) begin();
        else show("error", "Без доступа к микрофону Live не работает.");
    }

    @Override
    protected void onStop() {
        super.onStop();
        // Камера (системная) не в счёт: уход в фон закрывает сессию, микрофон не остаётся включённым.
        if (running && !isChangingConfigurations() && !choosing) end("Разговор завершён: приложение ушло в фон.");
    }

    @Override
    public void startActivityForResult(Intent intent, int code) {
        choosing = true;
        super.startActivityForResult(intent, code);
    }

    @Override
    protected void onResume() {
        super.onResume();
        choosing = false;
    }

    @Override
    protected void onDestroy() {
        end(null);
        route.close();
        super.onDestroy();
    }
}
