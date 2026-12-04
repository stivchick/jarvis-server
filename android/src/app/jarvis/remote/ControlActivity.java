package app.jarvis.remote;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.Context;
import android.content.DialogInterface;
import android.content.SharedPreferences;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.graphics.Canvas;
import android.graphics.Paint;
import android.graphics.RectF;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.text.InputType;
import android.view.GestureDetector;
import android.view.Gravity;
import android.view.MotionEvent;
import android.view.ScaleGestureDetector;
import android.view.View;
import android.view.WindowManager;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.HorizontalScrollView;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.TextView;
import android.widget.Toast;

import org.json.JSONArray;
import org.json.JSONObject;

import java.text.SimpleDateFormat;
import java.util.Date;
import java.util.Locale;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/**
 * «Управление ПК» (server/COMPUTER.md): экран компьютера, ручное управление и наблюдение за Jarvis.
 *
 * - Кадры — только пока экран открыт (в onStop опрос прекращается), в память: на диск и в Gemini не попадают.
 * - Два режима: «Смотреть» (жесты лишь двигают и увеличивают картинку) и «Управлять» (перехват: Jarvis на паузе,
 *   нажатия уходят на ПК). Сервер принимает ввод только в режиме перехвата и только с правом remote_control.
 * - Пауза, продолжение, остановка и перехват — кнопки пользователя.
 */
public class ControlActivity extends Activity {
    private final Handler handler = new Handler(Looper.getMainLooper());
    private final ExecutorService input = Executors.newSingleThreadExecutor(); // нажатия по порядку
    private final Object wake = new Object();
    private SharedPreferences prefs;
    private ScreenView screen;
    private TextView status, modeButton, monitorButton, cursorButton;
    private LinearLayout header, tools, manualTools, agent, page;
    private ImageView leaveFull;
    private volatile boolean running;
    private volatile int monitor = 1;
    private volatile boolean manual, stateNow;
    private boolean cursorMode, full;
    private JSONArray monitors = new JSONArray();
    private int delay = Remote.FAST_MS;

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        prefs = getSharedPreferences("settings", MODE_PRIVATE);
        monitor = prefs.getInt("control_monitor", 1);
        Backdrop.apply(this);
        page = Ui.column(this);
        page.setPadding(dp(Ui.SIDE), 0, dp(Ui.SIDE), dp(12));
        header = Ui.header(this, "Управление ПК", "Экран компьютера и работа Jarvis в окнах",
                Ui.iconButton(this, Icons.REFRESH, Palette.TEXT, "Обновить", new View.OnClickListener() {
                    public void onClick(View v) {
                        refresh();
                    }
                }),
                Ui.iconButton(this, Icons.BACK, Palette.TEXT, "Назад", new View.OnClickListener() {
                    public void onClick(View v) {
                        finish();
                    }
                }));
        page.addView(header);
        status = Ui.text(this, "Подключаюсь…", 13, Palette.MUTED, false);
        page.addView(status, Ui.spaced(this, -1, 8));

        FrameLayout stage = new FrameLayout(this);
        screen = new ScreenView(this);
        screen.setBackground(Ui.outlined(this, Palette.SURFACE, Palette.LINE, 1));
        screen.setContentDescription("Экран компьютера");
        stage.addView(screen, new FrameLayout.LayoutParams(-1, -1));
        leaveFull = Ui.iconButton(this, Icons.CLOSE, Palette.TEXT, "Выйти из полноэкранного режима",
                new View.OnClickListener() {
                    public void onClick(View v) {
                        setFull(false);
                    }
                });
        FrameLayout.LayoutParams corner = new FrameLayout.LayoutParams(dp(Ui.ICON), dp(Ui.ICON),
                Gravity.TOP | Gravity.END);
        corner.setMargins(0, dp(8), dp(8), 0);
        leaveFull.setVisibility(View.GONE);
        stage.addView(leaveFull, corner);
        LinearLayout.LayoutParams stageParams = new LinearLayout.LayoutParams(-1, 0, 1);
        stageParams.topMargin = dp(8);
        page.addView(stage, stageParams);

        tools = Ui.row(this);
        monitorButton = pill("Монитор " + monitor, new View.OnClickListener() {
            public void onClick(View v) {
                chooseMonitor();
            }
        });
        modeButton = pill("Управлять", new View.OnClickListener() {
            public void onClick(View v) {
                action(manual ? "release" : "takeover");
            }
        });
        tools.addView(modeButton, gap());
        tools.addView(monitorButton, gap());
        tools.addView(pill("Во весь экран", new View.OnClickListener() {
            public void onClick(View v) {
                setFull(true);
            }
        }), gap());
        page.addView(scrolled(tools), Ui.spaced(this, -1, 10));

        manualTools = Ui.row(this);
        cursorButton = pill("Курсор: выкл", new View.OnClickListener() {
            public void onClick(View v) {
                cursorMode = !cursorMode;
                cursorButton.setText(cursorMode ? "Курсор: вкл" : "Курсор: выкл");
                screen.invalidate();
                say(cursorMode ? "Ведите пальцем — курсор двигается, касание — нажатие." : "Касание — нажатие в этой точке.");
            }
        });
        manualTools.addView(cursorButton, gap());
        manualTools.addView(pill("Текст", new View.OnClickListener() {
            public void onClick(View v) {
                askText();
            }
        }), gap());
        manualTools.addView(pill("Клавиши", new View.OnClickListener() {
            public void onClick(View v) {
                chooseKey();
            }
        }), gap());
        manualTools.addView(pill("Программы", new View.OnClickListener() {
            public void onClick(View v) {
                key("alt+tab");
            }
        }), gap());
        View manualRow = scrolled(manualTools);
        manualRow.setVisibility(View.GONE);
        manualTools.setTag(manualRow);
        page.addView(manualRow, Ui.spaced(this, -1, 8));

        agent = Ui.card(this);
        agent.setVisibility(View.GONE);
        page.addView(agent, Ui.spaced(this, -1, 10));
        setContentView(page);
    }

    @Override
    protected void onStart() {
        super.onStart();
        if (prefs.getString("url", "").isEmpty() || prefs.getString("key", "").isEmpty()) {
            status.setText("Сначала укажите адрес и ключ в настройках.");
            return;
        }
        running = true;
        new Thread("control-frames") {
            public void run() {
                loop();
            }
        }.start();
    }

    @Override
    protected void onStop() {
        running = false; // экран в фоне не смотрим
        poke();
        super.onStop();
    }

    @Override
    protected void onDestroy() {
        input.shutdownNow();
        super.onDestroy();
    }

    @Override
    public void onBackPressed() {
        if (full) {
            setFull(false);
        } else {
            super.onBackPressed();
        }
    }

    private Api api() {
        return new Api(prefs.getString("url", ""), prefs.getString("key", ""));
    }

    // ---------- кадры и состояние ----------

    private void loop() {
        String tag = "";
        int round = 0;
        while (running) {
            boolean changed = false;
            try {
                if (round++ % Remote.STATE_EVERY == 0 || stateNow) {
                    stateNow = false;
                    Api.Reply reply = api().send("GET", "/api/control", null);
                    final JSONObject view = reply.status == 200 ? new JSONObject(reply.body) : null;
                    final String problem = reply.status == 200 ? "" : detail(reply.body, reply.status);
                    handler.post(new Runnable() {
                        public void run() {
                            if (view != null) {
                                showState(view);
                            } else {
                                connection(false, problem);
                            }
                        }
                    });
                    if (view != null && !view.optBoolean("screen")) {
                        tag = "";
                        sleep(Remote.SLOW_MS);
                        continue;
                    }
                }
                Api.Frame frame = api().controlFrame(monitor, Remote.frameWidth(
                        getResources().getDisplayMetrics().widthPixels, screen.zoom), tag);
                if (frame.status == 200 && frame.bytes != null) {
                    final Bitmap picture = BitmapFactory.decodeByteArray(frame.bytes, 0, frame.bytes.length);
                    tag = frame.tag;
                    changed = true;
                    handler.post(new Runnable() {
                        public void run() {
                            if (picture != null) {
                                screen.show(picture);
                            }
                            connection(true, "");
                        }
                    });
                } else if (frame.status == 304) {
                    handler.post(new Runnable() {
                        public void run() {
                            connection(true, "");
                        }
                    });
                } else {
                    tag = "";
                    final String problem = detail(frame.error, frame.status);
                    handler.post(new Runnable() {
                        public void run() {
                            connection(false, problem);
                        }
                    });
                }
            } catch (final Exception e) {
                tag = "";
                handler.post(new Runnable() {
                    public void run() {
                        connection(false, "Нет связи с компьютером, повторяю…");
                    }
                });
                changed = false;
            }
            delay = Remote.nextDelay(changed, delay);
            sleep(delay);
        }
    }

    private void sleep(int ms) {
        synchronized (wake) {
            try {
                wake.wait(ms);
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
            }
        }
    }

    /** Следующий кадр — сразу (после нажатия или смены монитора). */
    private void poke() {
        delay = Remote.FAST_MS;
        synchronized (wake) {
            wake.notifyAll();
        }
    }

    private void refresh() {
        poke();
        say("Обновляю.");
    }

    private void connection(boolean ok, String problem) {
        if (isDestroyed()) {
            return;
        }
        String time = new SimpleDateFormat("HH:mm:ss", Locale.getDefault()).format(new Date());
        status.setTextColor(ok ? Palette.ONLINE_TEXT : Palette.WARNING);
        status.setText(ok ? "● Связь есть · " + (manual ? "вы управляете" : "только просмотр") + " · " + time
                : "● " + problem);
    }

    private void showState(JSONObject view) {
        if (isDestroyed()) {
            return;
        }
        applyMode(view.optBoolean("manual"));
        JSONArray found = view.optJSONArray("monitors");
        if (found != null) {
            monitors = found;
        }
        if (!view.optBoolean("screen")) {
            connection(false, "Показ экрана выключен в разрешениях (включается в окне на самом ПК).");
        }
        drawAgent(view);
    }

    private void applyMode(boolean on) {
        manual = on;
        modeButton.setText(on ? "Только смотреть" : "Управлять");
        ((View) manualTools.getTag()).setVisibility(on && !full ? View.VISIBLE : View.GONE);
        screen.invalidate();
    }

    private void drawAgent(JSONObject view) {
        JSONObject task = view.optJSONObject("task");
        boolean busy = view.optBoolean("active") || view.optBoolean("halted") || task != null;
        agent.setVisibility(busy && !full ? View.VISIBLE : View.GONE);
        agent.removeAllViews();
        if (!busy) {
            return;
        }
        String state = view.optBoolean("manual") ? "вы управляете"
                : view.optBoolean("halted") ? "остановлено"
                : task != null ? task.optString("status_title", "идёт") : "действует";
        agent.addView(Ui.heading(this, "Jarvis · " + state, 15, 600));
        line("Цель", task != null ? task.optString("title") : view.optString("goal"));
        line("Программа", view.optString("app"));
        if (task != null && task.optJSONArray("steps") != null && task.optJSONArray("steps").length() > 0) {
            int total = task.optJSONArray("steps").length();
            line("Шаг", Math.min(task.optInt("done") + 1, total) + " из " + total);
        }
        line("Последнее", view.optString("last"));
        line("На экране", view.optString("observed"));
        LinearLayout buttons = Ui.row(this);
        boolean paused = view.optBoolean("halted") || (task != null && "paused".equals(task.optString("status")));
        if (!view.optBoolean("manual")) {
            buttons.addView(pill(paused ? "Продолжить" : "Пауза", new View.OnClickListener() {
                public void onClick(View v) {
                    action(((TextView) v).getText().toString().equals("Пауза") ? "pause" : "resume");
                }
            }), gap());
            buttons.addView(pill("Перехватить", new View.OnClickListener() {
                public void onClick(View v) {
                    action("takeover");
                }
            }), gap());
        } else {
            buttons.addView(pill("Вернуть Jarvis", new View.OnClickListener() {
                public void onClick(View v) {
                    action("release");
                }
            }), gap());
        }
        TextView stop = pill("Остановить", new View.OnClickListener() {
            public void onClick(View v) {
                action("stop");
            }
        });
        stop.setTextColor(Palette.DANGER_TEXT);
        buttons.addView(stop, gap());
        agent.addView(scrolled(buttons), Ui.spaced(this, -1, 10));
    }

    private void line(String name, String value) {
        if (value == null || value.isEmpty() || value.equals("null")) {
            return;
        }
        TextView text = Ui.text(this, name + ": " + value, 14, Palette.MUTED, false);
        text.setMaxLines(3);
        agent.addView(text, Ui.spaced(this, -1, 4));
    }

    // ---------- кнопки и ввод ----------

    private void action(final String name) {
        input.execute(new Runnable() {
            public void run() {
                String told;
                JSONObject view = null;
                try {
                    Api.Reply reply = api().control(name);
                    if (reply.status == 200) {
                        view = new JSONObject(reply.body);
                        told = name.equals("takeover") ? "Вы управляете. Jarvis на паузе."
                                : name.equals("release") ? "Управление возвращено Jarvis."
                                : name.equals("stop") ? "Остановлено." : name.equals("pause") ? "Пауза." : "Продолжаю.";
                    } else {
                        told = detail(reply.body, reply.status);
                    }
                } catch (Exception e) {
                    told = "Нет связи с компьютером.";
                }
                final JSONObject result = view;
                final String text = told;
                handler.post(new Runnable() {
                    public void run() {
                        if (isDestroyed()) {
                            return;
                        }
                        say(text);
                        if (result != null) {
                            applyMode(result.optBoolean("manual"));
                            drawAgent(result);
                        }
                        stateNow = true;
                        poke();
                    }
                });
            }
        });
    }

    private void send(final JSONObject event) {
        if (!manual) {
            return; // в режиме просмотра на ПК ничего не уходит
        }
        input.execute(new Runnable() {
            public void run() {
                String problem = "";
                try {
                    event.put("monitor", monitor);
                    Api.Reply reply = api().send("POST", "/api/control/input", event.toString());
                    if (reply.status != 200) {
                        problem = detail(reply.body, reply.status);
                    }
                } catch (Exception e) {
                    problem = "Нет связи с компьютером.";
                }
                final String text = problem;
                handler.post(new Runnable() {
                    public void run() {
                        if (!text.isEmpty() && !isDestroyed()) {
                            say(text);
                        }
                        poke();
                    }
                });
            }
        });
    }

    private void pointer(String action, float[] at) {
        if (at == null) {
            return;
        }
        try {
            send(new JSONObject().put("action", action).put("x", at[0]).put("y", at[1]));
        } catch (Exception ignored) {
            // JSONObject.put с числами не падает
        }
    }

    private void scroll(float[] at, int amount) {
        if (at == null || amount == 0) {
            return;
        }
        try {
            send(new JSONObject().put("action", "scroll").put("x", at[0]).put("y", at[1]).put("amount", amount));
        } catch (Exception ignored) {
            // см. pointer
        }
    }

    private void key(String name) {
        if (!manual) {
            say("Сначала нажмите «Управлять».");
            return;
        }
        if (!Remote.knownKey(name)) {
            return;
        }
        try {
            send(new JSONObject().put("action", "key").put("keys", name));
        } catch (Exception ignored) {
            // см. pointer
        }
    }

    private void chooseKey() {
        String[] labels = new String[Remote.KEYS.length];
        for (int i = 0; i < labels.length; i++) {
            labels[i] = Remote.KEYS[i][0];
        }
        new AlertDialog.Builder(this).setTitle("Нажать на ПК").setItems(labels, new DialogInterface.OnClickListener() {
            public void onClick(DialogInterface dialog, int which) {
                key(Remote.KEYS[which][1]);
            }
        }).show();
    }

    private void askText() {
        if (!manual) {
            say("Сначала нажмите «Управлять».");
            return;
        }
        final EditText field = new EditText(this);
        field.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_MULTI_LINE);
        field.setHint("Текст набирается там, где сейчас курсор ввода на ПК");
        Ui.field(field);
        new AlertDialog.Builder(this).setTitle("Набрать на ПК").setView(field)
                .setPositiveButton("Набрать", new DialogInterface.OnClickListener() {
                    public void onClick(DialogInterface dialog, int which) {
                        String text = Remote.typable(field.getText().toString());
                        if (text.isEmpty()) {
                            return;
                        }
                        try {
                            send(new JSONObject().put("action", "text").put("text", text));
                        } catch (Exception ignored) {
                            // см. pointer
                        }
                    }
                })
                .setNegativeButton("Отмена", null).show();
        field.requestFocus();
        getWindow().setSoftInputMode(WindowManager.LayoutParams.SOFT_INPUT_STATE_VISIBLE);
    }

    private void chooseMonitor() {
        if (monitors.length() < 2) {
            say(monitors.length() == 1 ? "У компьютера один монитор." : "Список мониторов ещё не получен.");
            return;
        }
        String[] labels = new String[monitors.length()];
        for (int i = 0; i < labels.length; i++) {
            JSONObject item = monitors.optJSONObject(i);
            labels[i] = "Монитор " + item.optInt("id") + " — " + item.optInt("width") + "×" + item.optInt("height")
                    + (item.optBoolean("primary") ? " (основной)" : "");
        }
        new AlertDialog.Builder(this).setTitle("Какой экран показать?")
                .setItems(labels, new DialogInterface.OnClickListener() {
                    public void onClick(DialogInterface dialog, int which) {
                        monitor = monitors.optJSONObject(which).optInt("id", 1);
                        prefs.edit().putInt("control_monitor", monitor).apply();
                        monitorButton.setText("Монитор " + monitor);
                        screen.reset();
                        poke();
                    }
                }).show();
    }

    private void setFull(boolean on) {
        full = on;
        int hide = on ? View.GONE : View.VISIBLE;
        header.setVisibility(hide);
        status.setVisibility(hide);
        ((View) tools.getParent()).setVisibility(hide);
        ((View) manualTools.getTag()).setVisibility(!on && manual ? View.VISIBLE : View.GONE);
        if (on) {
            agent.setVisibility(View.GONE);
        }
        leaveFull.setVisibility(on ? View.VISIBLE : View.GONE);
        page.setPadding(on ? 0 : dp(Ui.SIDE), 0, on ? 0 : dp(Ui.SIDE), on ? 0 : dp(12));
        getWindow().getDecorView().setSystemUiVisibility(on ? View.SYSTEM_UI_FLAG_FULLSCREEN
                | View.SYSTEM_UI_FLAG_HIDE_NAVIGATION | View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY : 0);
        screen.reset();
        poke();
    }

    // ---------- мелочи ----------

    private static String detail(String body, int status) {
        try {
            String text = new JSONObject(body).optString("detail");
            if (!text.isEmpty()) {
                return text;
            }
        } catch (Exception ignored) {
            // не JSON
        }
        return status == 401 ? "Неверный ключ." : "Компьютер ответил ошибкой " + status + ".";
    }

    private void say(String text) {
        Toast.makeText(this, text, Toast.LENGTH_SHORT).show();
    }

    private TextView pill(String label, View.OnClickListener listener) {
        return Ui.pill(this, label, false, listener);
    }

    private View scrolled(LinearLayout row) {
        HorizontalScrollView scroll = new HorizontalScrollView(this);
        scroll.setHorizontalScrollBarEnabled(false);
        scroll.addView(row);
        return scroll;
    }

    private LinearLayout.LayoutParams gap() {
        LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(-2, -2);
        params.rightMargin = dp(8);
        return params;
    }

    private int dp(int value) {
        return Ui.dp(this, value);
    }

    /**
     * Картинка экрана: «вписать» по умолчанию, щипок — масштаб, два пальца — сдвиг. В режиме «Управлять»:
     * касание — нажатие, двойное — двойное нажатие, долгое — правая кнопка, ведение пальцем — прокрутка (или курсор,
     * если включён «Курсор»). В режиме «Смотреть» на ПК не уходит ничего.
     */
    final class ScreenView extends View {
        final Paint paint = new Paint(Paint.FILTER_BITMAP_FLAG | Paint.ANTI_ALIAS_FLAG);
        final RectF place = new RectF();
        Bitmap picture;
        float zoom = 1f, left, top;
        float[] cursor = {0.5f, 0.5f};
        float scrolled;
        float[] scrollAt;
        long movedAt;
        final ScaleGestureDetector scale;
        final GestureDetector gestures;

        ScreenView(Context context) {
            super(context);
            scale = new ScaleGestureDetector(context, new ScaleGestureDetector.SimpleOnScaleGestureListener() {
                float focusX, focusY;

                public boolean onScaleBegin(ScaleGestureDetector d) {
                    focusX = d.getFocusX();
                    focusY = d.getFocusY();
                    return picture != null;
                }

                public boolean onScale(ScaleGestureDetector d) {
                    float before = shownWidth();
                    zoom = Remote.zoom(zoom * d.getScaleFactor());
                    float ratio = shownWidth() / before;
                    left = d.getFocusX() - (focusX - left) * ratio;
                    top = d.getFocusY() - (focusY - top) * ratio;
                    focusX = d.getFocusX();
                    focusY = d.getFocusY();
                    clamp();
                    invalidate();
                    return true;
                }
            });
            gestures = new GestureDetector(context, new GestureDetector.SimpleOnGestureListener() {
                public boolean onDown(MotionEvent e) {
                    scrolled = 0;
                    scrollAt = at(e.getX(), e.getY());
                    return true;
                }

                public boolean onSingleTapConfirmed(MotionEvent e) {
                    pointer("click", cursorMode ? cursor : at(e.getX(), e.getY()));
                    return true;
                }

                public boolean onDoubleTap(MotionEvent e) {
                    if (manual) {
                        pointer("double", cursorMode ? cursor : at(e.getX(), e.getY()));
                    } else {
                        zoom = zoom > 1.5f ? 1f : 2.5f;
                        left = e.getX() - (e.getX() - left) * (zoom > 1.5f ? 2.5f : 0.4f);
                        top = e.getY() - (e.getY() - top) * (zoom > 1.5f ? 2.5f : 0.4f);
                        clamp();
                        invalidate();
                    }
                    return true;
                }

                public void onLongPress(MotionEvent e) {
                    if (manual) {
                        performHapticFeedback(android.view.HapticFeedbackConstants.LONG_PRESS);
                        pointer("right", cursorMode ? cursor : at(e.getX(), e.getY()));
                    }
                }

                public boolean onScroll(MotionEvent first, MotionEvent e, float dx, float dy) {
                    if (scale.isInProgress() || e.getPointerCount() > 1 || !manual) {
                        left -= dx; // просмотр или два пальца: двигаем картинку
                        top -= dy;
                        clamp();
                        invalidate();
                        return true;
                    }
                    if (cursorMode) { // как тачпад: курсор идёт за пальцем
                        cursor[0] = Math.max(0, Math.min(1, cursor[0] - dx / shownWidth()));
                        cursor[1] = Math.max(0, Math.min(1, cursor[1] - dy / shownHeight()));
                        invalidate();
                        long now = SystemClock.uptimeMillis();
                        if (now - movedAt > 120) {
                            movedAt = now;
                            pointer("move", cursor.clone());
                        }
                        return true;
                    }
                    scrolled += dy; // палец вверх — страница вниз, как на телефоне
                    int step = Math.round(scrolled / dp(40));
                    if (step != 0) {
                        scrolled -= step * dp(40);
                        scroll(scrollAt, step);
                    }
                    return true;
                }
            });
            gestures.setIsLongpressEnabled(true);
        }

        void show(Bitmap next) {
            boolean first = picture == null || picture.getWidth() != next.getWidth()
                    || picture.getHeight() != next.getHeight();
            picture = next;
            if (first) {
                reset();
            }
            invalidate();
        }

        void reset() {
            zoom = 1f;
            left = 0;
            top = 0;
            post(new Runnable() {
                public void run() {
                    clamp();
                    invalidate();
                }
            });
        }

        float base() {
            return picture == null ? 1f : Remote.fit(getWidth(), getHeight(), picture.getWidth(), picture.getHeight());
        }

        float shownWidth() {
            return picture == null ? 0 : picture.getWidth() * base() * zoom;
        }

        float shownHeight() {
            return picture == null ? 0 : picture.getHeight() * base() * zoom;
        }

        void clamp() {
            left = Remote.pan(left, shownWidth(), getWidth());
            top = Remote.pan(top, shownHeight(), getHeight());
        }

        float[] at(float x, float y) {
            return Remote.fraction(x, y, left, top, shownWidth(), shownHeight());
        }

        @Override
        protected void onSizeChanged(int w, int h, int oldW, int oldH) {
            clamp();
        }

        @Override
        public boolean onTouchEvent(MotionEvent event) {
            scale.onTouchEvent(event);
            gestures.onTouchEvent(event);
            if (event.getActionMasked() == MotionEvent.ACTION_UP && cursorMode && manual) {
                pointer("move", cursor.clone()); // последняя точка — всегда
            }
            return true;
        }

        @Override
        protected void onDraw(Canvas canvas) {
            super.onDraw(canvas);
            if (picture == null) {
                paint.setColor(Palette.MUTED);
                paint.setTextSize(dp(14));
                paint.setTextAlign(Paint.Align.CENTER);
                canvas.drawText("Жду кадр экрана…", getWidth() / 2f, getHeight() / 2f, paint);
                return;
            }
            place.set(left, top, left + shownWidth(), top + shownHeight());
            canvas.drawBitmap(picture, null, place, paint);
            if (manual && cursorMode) {
                float x = left + cursor[0] * shownWidth(), y = top + cursor[1] * shownHeight();
                paint.setStyle(Paint.Style.STROKE);
                paint.setStrokeWidth(dp(2));
                paint.setColor(Palette.CYAN);
                canvas.drawCircle(x, y, dp(10), paint);
                paint.setStyle(Paint.Style.FILL);
            }
        }
    }
}
