package app.jarvis.remote;

import android.Manifest;
import android.app.Activity;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.media.AudioManager;
import android.os.Bundle;
import android.os.Handler;
import android.os.SystemClock;
import android.speech.tts.TextToSpeech;
import android.speech.tts.UtteranceProgressListener;
import android.view.Gravity;
import android.view.View;
import android.view.WindowManager;
import android.view.animation.AlphaAnimation;
import android.view.animation.Animation;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

import org.json.JSONArray;
import org.json.JSONObject;

import java.util.ArrayList;
import java.util.List;
import java.util.Locale;

/**
 * Разговор голосом без текстового поля: слушает одну фразу, отправляет её в /api/voice, озвучивает ответ и снова
 * слушает. Пока идёт запрос или ждут кнопки, микрофон выключен, подтверждения даются только касанием. Пока звучит
 * ответ, микрофон лишь замечает, что пользователь заговорил (настройка «Прерывание»): этот звук не хранится и не
 * отправляется. После ответа ждёт продолжения недолго. Сам микрофон не включается: после ухода с экрана, долгой тишины или
 * ошибки нужно нажать.
 */
public class VoiceActivity extends Activity {
    /** Пока экран открыт, телефон сам ничего не произносит: микрофон принял бы это за слова пользователя. */
    static volatile boolean open;

    private static final int ASK_MIC = 1;
    private static final int SAVE = 2;
    private final Transfers.Saver saver = new Transfers.Saver(this, SAVE);
    private static final int FIRST_SECONDS = 30;   // сколько ждать первой фразы
    private static final int FOLLOW_SECONDS = 8;   // после ответа, если компьютер числа не сообщил
    private static final int MAX_UNHEARD = 3;
    private static final int ECHO_PAUSE_MS = 350; // хвост своего же голоса в микрофон не попадает
    private static final int SPEECH_CHUNK = 3000; // синтезатор не принимает слишком длинный текст

    private final Handler handler = new Handler();
    private SharedPreferences prefs;
    private AudioManager audio;
    private VoiceCapture capture;
    private BargeIn barge;
    private boolean follow;        // только что был ответ: окно продолжения короткое
    private TextToSpeech tts;
    private boolean ttsChecked;
    private boolean ttsReady;
    private String unspoken;       // ответ пришёл раньше, чем запустился синтезатор
    private boolean visible;
    private boolean micOn = true;  // хочет ли пользователь, чтобы Джарвис слушал
    private boolean failed;        // микрофон выключен из-за ошибки
    private boolean busy;          // идёт запрос
    private boolean speaking;
    private boolean muted;         // касание во время «думаю»: этот ответ не озвучивать
    private boolean askingMic;
    private int unheard;
    private int speech;            // номер озвучки: события от прежней не считаются
    private int quietTicks;
    private long speechStarted;
    private volatile long seenStop = -1; // «стоп озвучка» с другого устройства
    private String offReason = "Микрофон выключен.";

    private Emblem emblem;
    private View titleDot;
    private LinearLayout badge;
    private TextView title;
    private TextView hint;
    private TextView youSaid;
    private TextView answer;
    private LinearLayout confirms;
    private LinearLayout results; // карточки поиска: до нового поиска, следующая реплика их не стирает
    private ImageView micButton;
    private TextView doneButton;

    private final Runnable startListening = new Runnable() {
        public void run() {
            listen();
        }
    };

    private final Runnable speechWatch = new Runnable() { // на случай, если синтезатор не сообщит о конце
        public void run() {
            if (!speaking) {
                return;
            }
            quietTicks = tts.isSpeaking() ? 0 : quietTicks + 1;
            if (quietTicks >= 3 && SystemClock.elapsedRealtime() - speechStarted > 2500) {
                spoken();
            } else {
                handler.postDelayed(this, 500);
            }
        }
    };

    private final AudioManager.OnAudioFocusChangeListener focus = new AudioManager.OnAudioFocusChangeListener() {
        public void onAudioFocusChange(int change) {
            boolean lost = change == AudioManager.AUDIOFOCUS_LOSS
                    || change == AudioManager.AUDIOFOCUS_LOSS_TRANSIENT;
            if (lost && capture != null) { // звонок или другое приложение со звуком
                turnOff("Микрофон выключен: звук занял другое приложение.");
                next();
            }
        }
    };

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        prefs = getSharedPreferences("settings", MODE_PRIVATE);
        audio = (AudioManager) getSystemService(Context.AUDIO_SERVICE);
        setVolumeControlStream(AudioManager.STREAM_MUSIC);
        Backdrop.apply(this);
        setContentView(build());
        tts = new TextToSpeech(this, new TextToSpeech.OnInitListener() {
            public void onInit(int result) {
                ttsChecked = true;
                if (result == TextToSpeech.SUCCESS) {
                    tts.setLanguage(new Locale("ru", "RU"));
                    listenToSpeech();
                    ttsReady = true;
                }
                if (unspoken != null) {
                    String words = unspoken;
                    unspoken = null;
                    speaking = false;
                    say(words);
                    next();
                }
            }
        });
        askStopBaseline();
    }

    private View build() {
        LinearLayout root = Ui.column(this);
        root.setPadding(dp(Ui.SIDE), 0, dp(Ui.SIDE), dp(24));
        View.OnClickListener touch = new View.OnClickListener() {
            public void onClick(View v) {
                tap();
            }
        };
        root.setOnClickListener(touch);
        root.setSoundEffectsEnabled(false); // щелчок касания попал бы в микрофон

        LinearLayout head = Ui.row(this);
        head.setPadding(0, dp(Ui.TOP), 0, dp(12));
        head.addView(Ui.title(this, "J.a.r.v.i.s.", 22), new LinearLayout.LayoutParams(0, -2, 1));
        micButton = Ui.iconButton(this, Icons.MIC, Palette.TEXT, "", new View.OnClickListener() {
            public void onClick(View v) {
                toggleMic();
            }
        });
        LinearLayout.LayoutParams small = new LinearLayout.LayoutParams(dp(Ui.ICON), dp(Ui.ICON));
        small.rightMargin = dp(8);
        // Режим Live выбирает только пользователь: сам он не включается (server/LIVE.md).
        head.addView(Ui.pill(this, "Live", false, new View.OnClickListener() {
            public void onClick(View v) {
                prefs.edit().putString("voiceMode", "live").apply();
                startActivity(new Intent(VoiceActivity.this, LiveActivity.class));
                finish();
            }
        }), new LinearLayout.LayoutParams(-2, -2));
        head.addView(micButton, small);
        badge = Ui.row(this);
        badge.setMinimumHeight(dp(32));
        badge.setPadding(dp(12), 0, dp(12), 0);
        titleDot = new View(this);
        titleDot.setBackground(Ui.oval(Palette.ACCENT));
        badge.addView(titleDot, new LinearLayout.LayoutParams(dp(8), dp(8)));
        title = Ui.text(this, "", 14, Palette.TEXT, true);
        title.setTypeface(Fonts.plex(this, 700));
        title.setPadding(dp(8), 0, 0, 0);
        title.setSingleLine(true);
        title.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
        badge.addView(title);
        head.addView(badge, new LinearLayout.LayoutParams(-2, -2));
        root.addView(head);
        root.addView(Ui.line(this, Palette.LINE), new LinearLayout.LayoutParams(-1, Math.max(1, dp(1))));

        LinearLayout words = Ui.column(this);
        words.setOnClickListener(touch);
        words.setSoundEffectsEnabled(false);
        emblem = new Emblem(this);
        emblem.setContentDescription("Эмблема Jarvis");
        emblem.setOnClickListener(touch);
        emblem.setSoundEffectsEnabled(false);
        words.addView(emblem, new LinearLayout.LayoutParams(-1, dp(309))); // сама эмблема выходит 264
        hint = Ui.text(this, "", 14, Palette.MUTED, false);
        hint.setTypeface(Fonts.plex(this, 500));
        hint.setMinLines(2);
        words.addView(hint, Ui.spaced(this, -1, 12));
        youSaid = Ui.heading(this, "", 26, 500);
        youSaid.setPadding(0, dp(6), 0, 0);
        words.addView(youSaid, new LinearLayout.LayoutParams(-1, -2));
        answer = Ui.text(this, "", 16, Palette.TEXT, false);
        answer.setLineSpacing(dp(3), 1f);
        answer.setPadding(0, dp(12), 0, 0);
        words.addView(answer, new LinearLayout.LayoutParams(-1, -2));
        confirms = Ui.column(this);
        words.addView(confirms, new LinearLayout.LayoutParams(-1, -2));
        results = Ui.column(this);
        words.addView(results, Ui.spaced(this, -1, 12));
        ScrollView scroll = new ScrollView(this);
        scroll.setFillViewport(true);
        scroll.addView(words);
        LinearLayout.LayoutParams middle = new LinearLayout.LayoutParams(-1, 0, 1);
        middle.topMargin = dp(10);
        root.addView(scroll, middle);

        LinearLayout buttons = Ui.row(this);
        buttons.setPadding(0, dp(16), 0, 0);
        buttons.addView(Ui.button(this, -1, "Отменить", false, Palette.TEXT, Palette.LINE,
                new View.OnClickListener() {
                    public void onClick(View v) {
                        finish();
                    }
                }), new LinearLayout.LayoutParams(0, -2, 1));
        LinearLayout done = Ui.button(this, -1, "Готово", true, Palette.ON_ACCENT, 0, new View.OnClickListener() {
            public void onClick(View v) {
                done();
            }
        });
        done.setContentDescription(null); // читается сама надпись: она меняется
        doneButton = (TextView) done.getChildAt(0);
        LinearLayout.LayoutParams right = new LinearLayout.LayoutParams(0, -2, 1);
        right.leftMargin = dp(10);
        buttons.addView(done, right);
        root.addView(buttons);
        return root;
    }

    /** Надпись правой кнопки; пусто — нажимать нечего. */
    static String doneLabel(int state) {
        return state == Emblem.LISTENING ? "Готово" : state == Emblem.SPEAKING ? "Перебить"
                : state == Emblem.THINKING ? "Не озвучивать"
                : state == Emblem.OFF || state == Emblem.ERROR ? "Включить" : "";
    }

    /** «Готово»: отправляет сказанное, не дожидаясь паузы; в остальных состояниях — то же, что касание. */
    private void done() {
        if (emblem.state() != Emblem.LISTENING) {
            tap();
        } else if (capture != null) {
            capture.finish();
        }
    }

    // ---------- состояние ----------

    /** Единственное место, решающее, что происходит дальше. Вызывается после любой перемены. */
    private void next() {
        if (!visible) {
            return;
        }
        if (!speaking || !micOn || failed) {
            stopBarge();
        }
        if (busy) {
            stopCapture();
            display(Emblem.THINKING, "Думаю…", muted
                    ? "Ответ не буду озвучивать: он появится на экране." : "Коснитесь, чтобы не озвучивать ответ.");
        } else if (speaking) {
            stopCapture();
            display(Emblem.SPEAKING, "Говорю", micOn && !failed && interrupts()
                    ? "Заговорите, чтобы перебить, или коснитесь." : "Коснитесь, чтобы перебить.");
        } else if (failed) {
            stopCapture();
            display(Emblem.ERROR, "Ошибка", "Микрофон выключен. Коснитесь, чтобы продолжить.");
        } else if (confirms.getChildCount() > 0) {
            stopCapture();
            display(Emblem.CONFIRM, "Жду кнопку", "Нажмите кнопку. Голосом подтвердить нельзя.");
        } else if (!micOn) {
            stopCapture();
            display(Emblem.OFF, "Выключен", offReason + " Коснитесь, чтобы включить.");
        } else if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
            if (!askingMic) {
                askingMic = true;
                requestPermissions(new String[] {Manifest.permission.RECORD_AUDIO}, ASK_MIC);
            }
        } else if (capture == null) {
            display(Emblem.LISTENING, "Слушаю", "Говорите. Паузу я замечу сам.");
            handler.removeCallbacks(startListening);
            handler.postDelayed(startListening, ECHO_PAUSE_MS);
        } else {
            display(Emblem.LISTENING, "Слушаю", "Говорите. Паузу я замечу сам.");
        }
        boolean wanted = micOn && !failed;
        micButton.setImageDrawable(new Icons(wanted ? Icons.MIC : Icons.MIC_OFF, Palette.TEXT));
        micButton.setContentDescription(wanted ? "Выключить микрофон" : "Включить микрофон");
    }

    private void display(int state, String head, String note) {
        emblem.setState(state);
        if (!title.getText().toString().equals(head)) {
            title.setText(head);
        }
        hint.setText(note);
        int tone = state == Emblem.LISTENING ? Palette.CYAN : state == Emblem.ERROR ? Palette.DANGER
                : state == Emblem.CONFIRM ? Palette.WARNING : state == Emblem.THINKING ? Palette.ORB_THINKING_2
                : state == Emblem.OFF ? Palette.OFFLINE : Palette.ACCENT;
        titleDot.setBackground(Ui.oval(tone));
        badge.setBackground(Ui.outlined(this, state == Emblem.ERROR ? Palette.ERROR_BUBBLE
                : state == Emblem.CONFIRM ? Palette.CONFIRM_BUBBLE : Palette.GLASS, state == Emblem.IDLE ? Palette.LINE
                : (tone & 0xFFFFFF) | 0x80000000, 1));
        blink(Emblem.moving(state, Ui.animated(this)) && state == Emblem.LISTENING);
        String label = doneLabel(state);
        doneButton.setText(label.isEmpty() ? "Готово" : label);
        View box = (View) doneButton.getParent();
        box.setEnabled(!label.isEmpty());
        box.setAlpha(label.isEmpty() ? 0.45f : 1f);
        if (state == Emblem.LISTENING || state == Emblem.THINKING || state == Emblem.SPEAKING) {
            getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        } else {
            getWindow().clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        }
    }

    /** Точка значка «Слушаю» мигает с периодом 1,2 с. */
    private void blink(boolean on) {
        if (on == (titleDot.getAnimation() != null)) {
            return;
        }
        titleDot.clearAnimation();
        if (on) {
            AlphaAnimation fade = new AlphaAnimation(0.45f, 1f);
            fade.setDuration(600);
            fade.setRepeatMode(Animation.REVERSE);
            fade.setRepeatCount(Animation.INFINITE);
            titleDot.startAnimation(fade);
        }
    }

    private void tap() {
        if (speaking) {
            stopSpeaking();
        } else if (busy) {
            muted = true; // запрос уже на компьютере и выполнится; отменяется только озвучка
        } else if (failed || (!micOn && confirms.getChildCount() == 0)) {
            turnOn();
        } else {
            return;
        }
        next();
    }

    private void toggleMic() {
        if (micOn && !failed) {
            turnOff("Микрофон выключен.");
        } else {
            turnOn();
        }
        next();
    }

    private void turnOn() {
        micOn = true;
        failed = false;
        unheard = 0;
        follow = false;
    }

    private void turnOff(String why) {
        micOn = false;
        offReason = why;
        stopCapture();
    }

    private void fail(String why) {
        turnOff("Микрофон выключен после ошибки.");
        failed = true;
        answer.setText(why);
    }

    // ---------- микрофон ----------

    private void listen() {
        if (!visible || busy || speaking || failed || !micOn || capture != null || confirms.getChildCount() > 0) {
            return;
        }
        audio.requestAudioFocus(focus, AudioManager.STREAM_MUSIC, AudioManager.AUDIOFOCUS_GAIN_TRANSIENT);
        final Api api = api();
        final VoiceCapture[] mine = new VoiceCapture[1];
        mine[0] = new VoiceCapture(new VoiceCapture.Listener() {
            public void level(float loudness, boolean talking) {
                emblem.setLoudness(loudness);
            }

            public String paused(byte[] wav) throws Exception {
                Api.Reply reply = api.voicePause(wav);
                return reply.status == 200 ? new JSONObject(reply.body).optString("state") : "";
            }

            public void phrase(byte[] wav) {
                capture = null;
                send(wav);
            }

            public void nothing() {
                hint.setText("Пока ничего не слышно. Скажите и нажмите «Готово».");
            }

            public void silence() {
                capture = null;
                turnOff("Долго было тихо.");
                next();
            }

            public void failed(String why) {
                capture = null;
                fail(why);
                next();
            }
        }, follow ? Math.max(3, prefs.getInt("followUp", FOLLOW_SECONDS)) : FIRST_SECONDS);
        capture = mine[0];
        capture.start();
    }

    private void stopCapture() {
        handler.removeCallbacks(startListening);
        if (capture != null) {
            capture.stop();
            capture = null;
        }
    }

    // ---------- прерывание ----------

    private boolean interrupts() {
        return prefs.getBoolean("bargeIn", true);
    }

    /** Начинается, когда ответ уже звучит: сначала измеряется эхо. */
    private void startBarge() {
        if (barge != null || !visible || busy || !speaking || !micOn || failed || !interrupts()
                || checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
            return;
        }
        barge = new BargeIn(new BargeIn.Listener() {
            public void spoke() {
                barge = null;
                if (speaking) {
                    stopSpeaking();
                    tellStop();
                    next();
                }
            }
        });
        barge.start();
    }

    private void stopBarge() {
        if (barge != null) {
            barge.stop();
            barge = null;
        }
    }

    /** Тем же путём, что «Стоп озвучка»: замолчит и компьютер, и остальные устройства. */
    private void tellStop() {
        final Api api = api();
        new Thread() {
            public void run() {
                try {
                    Api.Reply reply = api.send("POST", "/api/tts/stop", null);
                    if (reply.status == 200) {
                        seenStop = Math.max(seenStop, new JSONObject(reply.body).optLong("stop_id"));
                    }
                } catch (Exception ignored) {
                    // телефон уже замолчал; до компьютера команда не дошла
                }
            }
        }.start();
    }

    // ---------- запросы ----------

    /** Те же карточки, что в чате (SearchCards): «На ПК», «На телефоне», «Ещё». */
    private void results(JSONObject found) {
        if (found == null || found.optJSONArray("items") == null) {
            return;
        }
        results.removeAllViews();
        results.addView(SearchCards.build(this, found, SearchCards.remote(this, api(), chatId(), new Runnable() {
            public void run() {
                hint.setText("Скажите «покажи ещё».");
            }
        })));
    }

    /** Карточки файлов с ПК («Скачать»); в чате они остаются тоже. */
    /** Созданный материал (server/STUDIO.md) — карточкой под ответом, как в чате. */
    private void studio(JSONArray items) {
        if (items != null && items.length() > 0) {
            results.addView(saver.studio(api(), items, new Transfers.Done() {
                public void finished(String report) {
                    hint.setText(report);
                }
            }));
        }
    }

    private void files(JSONArray files) {
        if (files != null && files.length() > 0) {
            results.removeAllViews();
            results.addView(saver.cards(files));
        }
    }

    @Override
    protected void onActivityResult(int code, int result, Intent data) {
        super.onActivityResult(code, result, data);
        saver.result(code, result, data, api(), new Transfers.Done() {
            public void finished(String report) {
                hint.setText(report);
            }
        });
    }

    private Api api() {
        return new Api(prefs.getString("url", ""), prefs.getString("key", ""));
    }

    private String chatId() {
        String id = prefs.getString("session", "");
        return id.isEmpty() ? Chats.draft(prefs) : id;
    }

    private interface Job {
        Api.Reply call(Api api) throws Exception;
    }

    private interface Done {
        void ok(JSONObject data);
    }

    /** Один запрос за раз. Любая неудача, включая 429, выключает микрофон: повторы тратили бы квоту. */
    private void request(final Job job, final Done done) {
        busy = true;
        muted = false;
        next();
        final Api api = api();
        new Thread() {
            public void run() {
                JSONObject data = null;
                String problem = "";
                try {
                    Api.Reply reply = job.call(api);
                    JSONObject body = reply.body.startsWith("{") ? new JSONObject(reply.body) : new JSONObject();
                    if (reply.status == 200) {
                        data = body;
                    } else if (reply.status == 401) {
                        problem = "Неверный API Key. Проверьте настройки.";
                    } else {
                        problem = body.optString("detail", "Ошибка сервера " + reply.status + ".");
                    }
                } catch (Exception e) {
                    problem = "Нет связи с компьютером. Если запрос успел дойти, он мог выполниться.";
                    Address.refresh(prefs, true);
                }
                final JSONObject result = data;
                final String text = problem;
                runOnUiThread(new Runnable() {
                    public void run() {
                        if (isDestroyed()) {
                            return;
                        }
                        busy = false;
                        follow = result != null; // окно продолжения — только после ответа
                        if (result == null) {
                            fail(text);
                        } else {
                            done.ok(result);
                        }
                        next();
                    }
                });
            }
        }.start();
    }

    private void send(final byte[] wav) {
        final String session = chatId();
        request(new Job() {
            public Api.Reply call(Api api) throws Exception {
                return api.voiceWav(wav, session);
            }
        }, new Done() {
            public void ok(JSONObject data) {
                String heard = data.optString("transcript");
                if (heard.isEmpty()) { // шум: не озвучиваем, а после нескольких подряд замолкаем
                    youSaid.setText("");
                    answer.setText(data.optString("reply_text"));
                    if (++unheard >= MAX_UNHEARD) {
                        turnOff("Несколько раз подряд не расслышал.");
                    }
                    return;
                }
                unheard = 0;
                youSaid.setText(heard);
                confirms.removeAllViews();
                results(data.optJSONObject("search"));
                files(data.optJSONArray("files"));
                studio(data.optJSONArray("studio"));
                show(data.optString("reply_text"));
                if (!data.optString("open_on_phone").isEmpty()) { // «открой на телефоне»: обычный Intent
                    SearchCards.openHere(VoiceActivity.this, data.optString("open_on_phone"));
                }
                JSONArray waiting = data.optJSONArray("confirm");
                for (int i = 0; waiting != null && i < waiting.length(); i++) {
                    ask(waiting.optJSONObject(i));
                }
            }
        });
    }

    private void show(String reply) {
        answer.setText(Markup.render(reply, dp(14)));
        if (visible && !muted) {
            say(reply);
        }
    }

    private void ask(final JSONObject item) {
        final LinearLayout box = Ui.column(this);
        box.setPadding(dp(16), dp(14), dp(16), dp(14));
        box.setBackground(Ui.outlined(this, Palette.CONFIRM_BUBBLE, Palette.LINE, 1));
        box.addView(Ui.text(this, item.optString("text"), 15, Palette.TEXT, false)); // без разметки
        LinearLayout buttons = Ui.row(this);
        buttons.setPadding(0, dp(12), 0, 0);
        buttons.addView(Ui.pill(this, "Разрешить", true, decide(box, item.optString("id"), true)));
        View gap = new View(this);
        buttons.addView(gap, new LinearLayout.LayoutParams(dp(10), 1));
        buttons.addView(Ui.pill(this, "Отмена", false, decide(box, item.optString("id"), false)));
        box.addView(buttons);
        LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(-1, -2);
        params.topMargin = dp(12);
        confirms.addView(box, params);
    }

    private View.OnClickListener decide(final View box, final String id, final boolean approve) {
        return new View.OnClickListener() {
            public void onClick(View v) {
                if (busy) {
                    return;
                }
                if (speaking) {
                    stopSpeaking();
                }
                confirms.removeView(box);
                failed = false;
                request(new Job() {
                    public Api.Reply call(Api api) throws Exception {
                        return api.confirm(id, approve);
                    }
                }, new Done() {
                    public void ok(JSONObject data) {
                        String reply = data.optString("reply_text");
                        JSONArray files = data.optJSONArray("files");
                        results(data.optJSONObject("search"));
                        files(files);
                        studio(data.optJSONArray("studio"));
                        show(reply);
                    }
                });
            }
        };
    }

    // ---------- озвучка ----------

    private void listenToSpeech() {
        tts.setOnUtteranceProgressListener(new UtteranceProgressListener() {
            public void onStart(final String utterance) {
                handler.post(new Runnable() {
                    public void run() {
                        if (speaking && utterance.endsWith("-" + speech)) {
                            startBarge();
                        }
                    }
                });
            }

            public void onDone(String utterance) {
                ended(utterance);
            }

            public void onError(String utterance) {
                ended(utterance);
            }

            private void ended(final String utterance) {
                handler.post(new Runnable() {
                    public void run() {
                        if (speaking && utterance.equals("last-" + speech)) {
                            spoken();
                        }
                    }
                });
            }
        });
    }

    private void say(String reply) {
        String words = Markup.plain(reply);
        if (words.isEmpty()) {
            return;
        }
        if (!ttsChecked) {
            unspoken = reply;
            speaking = true;
            return;
        }
        if (!ttsReady) {
            return; // голоса на телефоне нет: ответ остаётся на экране
        }
        speech++;
        speaking = true;
        quietTicks = 0;
        speechStarted = SystemClock.elapsedRealtime();
        tts.setSpeechRate(Reminders.rate(this));
        List<String> parts = split(words);
        for (int i = 0; i < parts.size(); i++) {
            String name = (i == parts.size() - 1 ? "last-" : "part" + i + "-") + speech;
            int queue = i == 0 ? TextToSpeech.QUEUE_FLUSH : TextToSpeech.QUEUE_ADD;
            if (tts.speak(parts.get(i), queue, null, name) != TextToSpeech.SUCCESS) {
                speaking = false;
                tts.stop();
                return;
            }
        }
        handler.removeCallbacks(speechWatch);
        handler.postDelayed(speechWatch, 500);
        watchStop(speech);
    }

    private static List<String> split(String words) {
        List<String> parts = new ArrayList<String>();
        while (words.length() > SPEECH_CHUNK) {
            int cut = Math.max(words.lastIndexOf('\n', SPEECH_CHUNK), words.lastIndexOf(". ", SPEECH_CHUNK) + 1);
            if (cut <= 0) {
                cut = SPEECH_CHUNK;
            }
            parts.add(words.substring(0, cut));
            words = words.substring(cut);
        }
        parts.add(words);
        return parts;
    }

    private void spoken() {
        speaking = false;
        stopBarge();
        handler.removeCallbacks(speechWatch);
        next();
    }

    private void stopSpeaking() {
        speech++;
        speaking = false;
        stopBarge();
        unspoken = null;
        handler.removeCallbacks(speechWatch);
        tts.stop();
    }

    /** Номер последней команды «стоп», чтобы потом замечать только новые. */
    private void askStopBaseline() {
        final Api api = api();
        new Thread() {
            public void run() {
                try {
                    Api.Reply reply = api.send("GET", "/api/tts/wait?seen=0", null);
                    if (reply.status == 200) {
                        seenStop = new JSONObject(reply.body).optLong("stop_id");
                    }
                } catch (Exception ignored) {
                    // старый сервер или нет связи: остаётся касание
                }
            }
        }.start();
    }

    /** Пока телефон говорит, ждём «стоп», нажатый на другом устройстве. */
    private void watchStop(final int mine) {
        if (seenStop < 0) {
            return;
        }
        final Api api = api();
        new Thread() {
            public void run() {
                try {
                    while (!isDestroyed() && speaking && speech == mine) {
                        Api.Reply reply = api.send("GET", "/api/tts/wait?seen=" + seenStop, null);
                        if (reply.status != 200) {
                            return;
                        }
                        long id = new JSONObject(reply.body).optLong("stop_id");
                        if (id > seenStop) {
                            seenStop = id;
                            runOnUiThread(new Runnable() {
                                public void run() {
                                    if (speaking && speech == mine) {
                                        stopSpeaking();
                                        next();
                                    }
                                }
                            });
                            return;
                        }
                        Thread.sleep(200);
                    }
                } catch (Exception ignored) {
                    // нет связи: остаётся касание
                }
            }
        }.start();
    }

    // ---------- жизнь экрана ----------

    @Override
    public void finish() {
        super.finish();
        overridePendingTransition(android.R.anim.fade_in, android.R.anim.fade_out);
    }

    @Override
    protected void onStart() {
        super.onStart();
        open = true;
        Reminders.silence(); // напоминание, звучащее прямо сейчас, не должно попасть в микрофон
    }

    @Override
    protected void onResume() {
        super.onResume();
        visible = true;
        next();
    }

    @Override
    protected void onPause() {
        if (!askingMic) { // окно с вопросом о микрофоне — не уход с экрана
            if (micOn) {
                turnOff("Вы уходили с экрана.");
            }
            stopSpeaking();
        }
        visible = false;
        stopBarge();
        stopCapture();
        audio.abandonAudioFocus(focus);
        super.onPause();
    }

    @Override
    protected void onStop() {
        open = false;
        super.onStop();
    }

    @Override
    protected void onDestroy() {
        stopBarge();
        stopCapture();
        tts.shutdown();
        super.onDestroy();
    }

    @Override
    public void onRequestPermissionsResult(int code, String[] permissions, int[] results) {
        if (code != ASK_MIC) {
            return;
        }
        askingMic = false;
        if (results.length == 0 || results[0] != PackageManager.PERMISSION_GRANTED) {
            fail("Без доступа к микрофону поговорить не получится. Разрешите его в настройках приложения.");
        }
        next();
    }

    private int dp(int value) {
        return Ui.dp(this, value);
    }
}
