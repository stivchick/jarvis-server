package app.jarvis.remote;

import android.content.Context;
import android.graphics.Canvas;
import android.graphics.DashPathEffect;
import android.graphics.Paint;
import android.graphics.Path;
import android.graphics.RectF;
import android.os.SystemClock;
import android.view.View;

/** Эмблема Jarvis: кнопка «Говорить» на главной и состояние разговора. Рисуется кодом по SVG, сетка 240×240. */
final class Emblem extends View {
    static final int IDLE = 0;      // кнопка на главной: стоит на месте, вокруг пунктир и выноска
    static final int LISTENING = 1; // кольца вращаются, столбики и свечение растут вместе с голосом
    static final int THINKING = 2;
    static final int SPEAKING = 3;
    static final int CONFIRM = 4;   // ждёт кнопку
    static final int OFF = 5;       // микрофон выключен
    static final int ERROR = 6;

    private static final float SCENE_W = 350;  // сцена главной из макета
    private static final float SCENE_H = 290;
    private static final float REACH = 140.5f; // радиус вместе с белым кольцом и свечением, в сетке эмблемы
    private static final float[] BARS = {16, 32, 48, 64, 40, 56, 28, 12};

    private final Paint paint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final RectF oval = new RectF();
    private final Path path = new Path();
    private final DashPathEffect outer = new DashPathEffect(new float[] {48, 14, 8, 14}, 0);
    private final DashPathEffect ticks = new DashPathEffect(new float[] {1, 4.34f}, 0);
    private final DashPathEffect segments = new DashPathEffect(new float[] {20, 2.5f}, 0);
    private final DashPathEffect inner = new DashPathEffect(new float[] {3, 4}, 0);
    private final DashPathEffect around = new DashPathEffect(new float[] {4, 4}, 0);
    private final boolean motion;
    private int state = IDLE;
    private float target;
    private float loudness;

    Emblem(Context context) {
        super(context);
        motion = Ui.animated(context);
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
            invalidate(); // без анимации меняется только свечение
        }
    }

    /** Движется ли эмблема. Анимация, выключенная в настройках телефона, не показывается. */
    static boolean moving(int state, boolean motion) {
        return motion && (state == LISTENING || state == THINKING || state == SPEAKING);
    }

    @Override
    protected void onDraw(Canvas c) {
        c.save();
        if (state == IDLE) {
            float scale = Math.min(getWidth() / SCENE_W, getHeight() / SCENE_H);
            c.translate((getWidth() - SCENE_W * scale) / 2, (getHeight() - SCENE_H * scale) / 2);
            c.scale(scale, scale);
            scene(c);
            c.translate(65, 38);
            c.scale(220 / 240f, 220 / 240f);
        } else {
            float scale = Math.min(getWidth(), getHeight()) / 2f / REACH;
            c.translate(getWidth() / 2f, getHeight() / 2f);
            c.scale(scale, scale);
            c.translate(-120, -120);
        }
        emblem(c);
        c.restore();
        if (moving(state, motion)) {
            postInvalidateOnAnimation(); // система сама не рисует невидимое окно
        }
    }

    private void scene(Canvas c) {
        stroke(Palette.INK, 255, 1);
        paint.setPathEffect(around);
        c.drawCircle(175, 148, 124, paint);
        paint.setPathEffect(null);
        c.drawLine(175, 18, 175, 8, paint);
        c.drawLine(175, 278, 175, 288, paint);
        c.drawLine(45, 148, 37, 148, paint);
        c.drawLine(305, 148, 313, 148, paint);
        paint.setStrokeWidth(1.5f);
        c.drawLine(263, 74, 287, 50, paint);
        c.drawLine(287, 50, 350, 50, paint);
        fill(Palette.EMBLEM);
        c.drawCircle(263, 74, 4, paint);
        stroke(Palette.INK, 255, 1.5f);
        c.drawCircle(263, 74, 4, paint);
        fill(Palette.INK);
        paint.setTypeface(Fonts.plex(getContext(), 600));
        paint.setTextSize(13);
        paint.setTextAlign(Paint.Align.RIGHT);
        c.drawText("Нажмите,", 350, 24, paint);
        c.drawText("чтобы говорить", 350, 41, paint);
    }

    private void emblem(Canvas c) {
        long now = SystemClock.uptimeMillis();
        boolean moving = moving(state, motion);
        boolean live = state == LISTENING || state == SPEAKING;
        loudness += (target - loudness) * 0.25f;
        float blink = moving ? (float) (0.725 - 0.275 * Math.cos(now % 1200 / 1200.0 * 2 * Math.PI)) : 1;
        int glow = state == LISTENING ? Palette.LIME : state == SPEAKING ? Palette.EMBLEM
                : state == CONFIRM ? Palette.EMBLEM_AMBER : state == ERROR ? Palette.DANGER : 0;
        if (glow != 0) {
            fill(glow);
            paint.setAlpha(115);
            c.drawCircle(120, 120, 137 + (state == LISTENING ? 3.5f * Math.min(1, loudness) : 0), paint);
        }
        fill(0xFFFFFFFF);
        c.drawCircle(120, 120, 127, paint);
        fill(Palette.INK);
        c.drawCircle(120, 120, 120, paint);
        c.save();
        if (moving) {
            c.rotate(now % 6000 / 6000f * 360, 120, 120);
        }
        ring(c, 112, Palette.EMBLEM, live ? 153 : 102, 2, outer);
        c.restore();
        ring(c, 102, Palette.EMBLEM_LIGHT, live ? 255 : 191, 7, ticks);
        c.save();
        if (moving) {
            c.rotate(-(now % 4000) / 4000f * 360, 120, 120);
        }
        ring(c, 86, live ? Palette.EMBLEM_LIGHT : Palette.EMBLEM_MID, live ? 255 : 217, 16, segments);
        stroke(Palette.INK, 255, 18); // пустая часть сегментного кольца: 200 из 540 единиц длины
        arc(c, 86, 226.6f, 133.2f);
        c.restore();
        stroke(Palette.EMBLEM_AMBER, Math.round(255 * blink), live ? 4 : 3);
        paint.setStrokeCap(Paint.Cap.ROUND);
        arc(c, 97, live ? 130 : 150, live ? 70.9f : 37.8f);
        if (!live) {
            fill(Palette.EMBLEM_AMBER);
            c.drawCircle(104, 24, 2.6f, paint);
            c.drawCircle(120, 22.5f, 2.6f, paint);
            c.drawCircle(136, 24, 2.6f, paint);
        }
        fill(Palette.EMBLEM_CORE);
        c.drawCircle(120, 120, 70, paint);
        ring(c, 70, Palette.EMBLEM, 255, 2, null);
        if (live) {
            bars(c, now, moving);
        } else {
            ring(c, 62, Palette.EMBLEM, 102, 1, inner);
            title(c);
        }
    }

    private void bars(Canvas c, long now, boolean moving) {
        fill(Palette.EMBLEM_LIGHT);
        for (int i = 0; i < BARS.length; i++) {
            float part = 1;
            if (moving) {
                float wave = (float) (Math.sin(now / 160.0 + i * 0.9) + 1) / 2;
                float power = state == SPEAKING ? 0.7f : Math.min(1, 0.15f + loudness);
                part = 0.35f + 0.65f * power * (0.5f + 0.5f * wave);
            }
            float half = BARS[i] * part / 2;
            float left = 86 + i * 10;
            c.drawRoundRect(left, 120 - half, left + 5, 120 + half, 2.5f, 2.5f, paint);
        }
    }

    private void title(Canvas c) {
        fill(0xFFFFFFFF);
        paint.setTypeface(Fonts.tektur(getContext(), 700));
        paint.setTextSize(23);
        paint.setTextAlign(Paint.Align.CENTER);
        paint.setLetterSpacing(3 / 23f);
        c.drawText("J.A.R.V.I.S.", 120, 128, paint);
        paint.setLetterSpacing(0);
    }

    private void ring(Canvas c, float radius, int color, int alpha, float width, DashPathEffect dash) {
        stroke(color, alpha, width);
        paint.setPathEffect(dash);
        arc(c, radius, 0, 359.99f);
        paint.setPathEffect(null);
    }

    private void arc(Canvas c, float radius, float start, float sweep) {
        oval.set(120 - radius, 120 - radius, 120 + radius, 120 + radius);
        path.rewind();
        path.addArc(oval, start, sweep);
        c.drawPath(path, paint);
    }

    private void stroke(int color, int alpha, float width) {
        paint.setStyle(Paint.Style.STROKE);
        paint.setStrokeCap(Paint.Cap.BUTT);
        paint.setStrokeWidth(width);
        paint.setColor(color);
        paint.setAlpha(alpha);
    }

    private void fill(int color) {
        paint.setStyle(Paint.Style.FILL);
        paint.setColor(color);
    }
}
