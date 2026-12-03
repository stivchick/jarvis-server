package app.jarvis.remote;

import android.content.Context;
import android.graphics.Canvas;
import android.graphics.Paint;
import android.graphics.Path;
import android.graphics.RadialGradient;
import android.graphics.RectF;
import android.graphics.Shader;
import android.os.SystemClock;
import android.view.View;

/**
 * Сфера Jarvis: кнопка «Говорить» на главной и состояние разговора. Те же формы и цвета, что fronted/emblem.js
 * (DESIGN.md, «Сфера»). Рисуется кодом в сетке 240×240: свечение, ядро, световые потоки, две орбиты.
 * Движется, только пока окно видно: невидимое окно система не рисует, и цикл перерисовки останавливается сам.
 */
final class Emblem extends View {
    static final int IDLE = 0;      // ожидание: медленное дыхание
    static final int LISTENING = 1; // бирюза, растёт вместе с голосом
    static final int THINKING = 2;
    static final int SPEAKING = 3;
    static final int CONFIRM = 4;   // ждёт кнопку: янтарь
    static final int OFF = 5;       // микрофон выключен или нет связи: приглушена и стоит
    static final int ERROR = 6;

    // {основной, второй} цвет и скорость движения каждого состояния — как LOOKS в emblem.js.
    private static final int[][] COLORS = {
        {Palette.ORB_IDLE, Palette.ORB_IDLE_2}, {Palette.ORB_LISTENING, Palette.ORB_LISTENING_2},
        {Palette.ORB_THINKING, Palette.ORB_THINKING_2}, {Palette.ORB_SPEAKING, Palette.ORB_SPEAKING_2},
        {Palette.ORB_CONFIRM, Palette.ORB_CONFIRM_2}, {Palette.ORB_OFF, Palette.ORB_OFF_2},
        {Palette.ORB_ERROR, Palette.ORB_ERROR_2},
    };
    private static final float[] SPEED = {0.22f, 0.8f, 1.5f, 1.0f, 0.45f, 0f, 0.6f};
    private static final float C = 120;    // центр сетки
    private static final float R = 72;     // радиус ядра
    private static final long CALM_FRAME_MS = 66; // ожидание — ~15 кадров в секунду: экран открыт подолгу

    private final Paint paint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Path wave = new Path();
    private final Path sphere = new Path();
    private final RectF oval = new RectF();
    private final boolean motion;
    private int state = IDLE;
    private float target;
    private float loudness;
    private float phase = 1.7f;
    private long last;
    private int colorA = Palette.ORB_IDLE;
    private int colorB = Palette.ORB_IDLE_2;
    private float speed = SPEED[IDLE];
    // Шейдеры зависят только от цветов: пересоздаются лишь во время смены состояния.
    private int shadedA;
    private int shadedB;
    private RadialGradient glow;
    private RadialGradient core;
    private RadialGradient shine;

    Emblem(Context context) {
        super(context);
        motion = Ui.animated(context);
        sphere.addCircle(C, C, R * 0.985f, Path.Direction.CW);
    }

    int state() {
        return state;
    }

    void setState(int next) {
        if (next != state) {
            state = next;
            target = 0;
            invalidate();
        }
    }

    /** Громкость микрофона от 0 до 1. */
    void setLoudness(float value) {
        target = value;
        if (!motion) {
            invalidate(); // без анимации меняется только размер свечения
        }
    }

    /** Движется ли сфера. Анимация, выключенная в настройках телефона, не показывается; без связи сфера стоит. */
    static boolean moving(int state, boolean motion) {
        return motion && SPEED[state] > 0;
    }

    @Override
    protected void onDraw(Canvas c) {
        long now = SystemClock.uptimeMillis();
        boolean moving = moving(state, motion);
        float dt = !moving || last == 0 ? 0 : Math.min(100, now - last);
        last = moving ? now : 0;
        float ease = dt == 0 ? 1 : Math.min(1, dt / 220f);
        colorA = mix(colorA, COLORS[state][0], ease);
        colorB = mix(colorB, COLORS[state][1], ease);
        speed += (SPEED[state] - speed) * ease;
        phase += dt / 1000f * speed;
        float wanted = state == LISTENING ? Math.min(1, target) : 0;
        loudness += (wanted - loudness) * (dt == 0 ? 1 : Math.min(1, dt / 90f));
        float dim = state == OFF ? 0.45f : 1;
        float breathe = 1 + 0.018f * (float) Math.sin(phase * 2.4) + 0.07f * loudness;

        c.save();
        float scale = Math.min(getWidth(), getHeight()) / 240f;
        c.translate(getWidth() / 2f, getHeight() / 2f);
        c.scale(scale, scale);
        c.translate(-C, -C);
        shaders();
        paint.setStyle(Paint.Style.FILL);
        paint.setColor(0xFFFFFFFF);

        // Свечение вокруг.
        paint.setShader(glow);
        paint.setAlpha(Math.round(255 * dim * (0.85f + 0.15f * loudness)));
        c.drawCircle(C, C, R * 1.65f, paint);
        paint.setAlpha(255);

        c.save();
        c.scale(breathe, breathe, C, C);
        orbits(c, dim, true);
        paint.setStyle(Paint.Style.FILL);
        paint.setColor(0xFFFFFFFF); // ядро непрозрачно: прозрачность орбит здесь не нужна
        paint.setShader(core);
        c.drawCircle(C, C, R, paint);
        paint.setShader(null);

        // Световые потоки внутри ядра.
        c.save();
        c.clipPath(sphere);
        paint.setStyle(Paint.Style.STROKE);
        paint.setStrokeCap(Paint.Cap.ROUND);
        for (int k = 0; k < 3; k++) {
            float turn = phase * (0.5f + 0.22f * k) + k * 2.1f;
            float amp = R * (0.06f + 0.03f * k + 0.12f * loudness);
            wave.rewind();
            for (int i = 0; i <= 48; i++) {
                double a = i / 48.0 * Math.PI * 2;
                double r = R * (0.42 + 0.14 * k) + amp * Math.sin(a * (2 + k) + turn * 1.7);
                float x = (float) (C + Math.cos(a + turn) * r);
                float y = (float) (C + Math.sin(a + turn) * r * (0.62 + 0.1 * k));
                if (i == 0) {
                    wave.moveTo(x, y);
                } else {
                    wave.lineTo(x, y);
                }
            }
            int color = k == 1 ? colorA : colorB;
            paint.setStrokeWidth(R * 0.11f);
            paint.setColor(color);
            paint.setAlpha(Math.round(18 * dim));
            c.drawPath(wave, paint);
            paint.setStrokeWidth(R * 0.022f);
            paint.setColor(mix(color, 0xFFFFFFFF, 0.35f));
            paint.setAlpha(Math.round(87 * dim));
            c.drawPath(wave, paint);
        }
        c.restore();

        // Блик и ободок.
        paint.setStyle(Paint.Style.FILL);
        paint.setColor(0xFFFFFFFF);
        paint.setShader(shine);
        c.drawCircle(C, C, R, paint);
        paint.setShader(null);
        paint.setStyle(Paint.Style.STROKE);
        paint.setStrokeWidth(R * 0.018f);
        paint.setColor(mix(colorB, 0xFFFFFFFF, 0.3f));
        paint.setAlpha(Math.round(140 * dim));
        c.drawCircle(C, C, R, paint);
        orbits(c, dim, false);
        c.restore();
        c.restore();

        if (moving) {
            if (state == IDLE || state == CONFIRM) {
                postInvalidateDelayed(CALM_FRAME_MS);
            } else {
                postInvalidateOnAnimation();
            }
        }
    }

    /** Две наклонные орбиты: back — задняя половина (за ядром), иначе передняя с бегущей точкой. */
    private void orbits(Canvas c, float dim, boolean back) {
        for (int k = 0; k < 2; k++) {
            float tilt = (float) Math.toDegrees((k == 1 ? -0.5 : 0.38) + Math.sin(phase * 0.3 + k) * 0.06);
            float rx = R * (1.28f + 0.1f * k);
            float ry = R * (0.36f + 0.06f * k);
            c.save();
            c.rotate(tilt, C, C);
            oval.set(C - rx, C - ry, C + rx, C + ry);
            paint.setStyle(Paint.Style.STROKE);
            paint.setStrokeWidth(Math.max(1, R * 0.012f));
            paint.setColor(k == 1 ? colorA : colorB);
            paint.setAlpha(Math.round((back ? 56 : 128) * dim));
            c.drawArc(oval, back ? 180 : 0, 180, false, paint);
            if (!back) {
                double a = (phase * (0.9 + 0.4 * k) + k * 3) % (Math.PI * 2);
                if (Math.sin(a) > 0) { // точка видна только спереди
                    paint.setStyle(Paint.Style.FILL);
                    paint.setColor(mix(colorB, 0xFFFFFFFF, 0.5f));
                    paint.setAlpha(Math.round(230 * dim));
                    c.drawCircle((float) (C + Math.cos(a) * rx), (float) (C + Math.sin(a) * ry), R * 0.03f, paint);
                }
            }
            c.restore();
        }
    }

    private void shaders() {
        if (glow != null && shadedA == colorA && shadedB == colorB) {
            return;
        }
        shadedA = colorA;
        shadedB = colorB;
        glow = new RadialGradient(C, C, R * 1.65f, new int[] {alpha(colorA, 0.42f), alpha(colorA, 0.42f),
                alpha(colorB, 0.1f), alpha(colorB, 0)}, new float[] {0, 0.3f, 0.7f, 1}, Shader.TileMode.CLAMP);
        core = new RadialGradient(C - R * 0.35f, C - R * 0.4f, R * 1.3f, new int[] {mix(colorB, 0xFFFFFFFF, 0.55f),
                colorA, mix(colorA, 0xFF081634, 0.72f), Palette.ORB_DEEP}, new float[] {0, 0.3f, 0.66f, 0.85f},
                Shader.TileMode.CLAMP);
        shine = new RadialGradient(C - R * 0.42f, C - R * 0.5f, R * 0.55f, 0x52FFFFFF, 0x00FFFFFF, Shader.TileMode.CLAMP);
    }

    private static int alpha(int color, float part) {
        return (Math.round(255 * part) << 24) | (color & 0xFFFFFF);
    }

    /** Цвет между a и b, непрозрачный. */
    static int mix(int a, int b, float t) {
        int r = Math.round(((a >> 16) & 0xFF) + (((b >> 16) & 0xFF) - ((a >> 16) & 0xFF)) * t);
        int g = Math.round(((a >> 8) & 0xFF) + (((b >> 8) & 0xFF) - ((a >> 8) & 0xFF)) * t);
        int bl = Math.round((a & 0xFF) + ((b & 0xFF) - (a & 0xFF)) * t);
        return 0xFF000000 | (r << 16) | (g << 8) | bl;
    }
}
