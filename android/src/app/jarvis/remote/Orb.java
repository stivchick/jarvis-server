package app.jarvis.remote;

import android.content.Context;
import android.graphics.Canvas;
import android.graphics.Paint;
import android.graphics.RectF;
import android.os.SystemClock;
import android.view.View;

/** Круг Джарвиса: большая кнопка на главной и индикатор состояния разговора. */
final class Orb extends View {
    static final int IDLE = 0;      // кнопка на главной
    static final int LISTENING = 1; // кольца растут вместе с голосом
    static final int THINKING = 2;  // вращающиеся дуги
    static final int SPEAKING = 3;  // расходящиеся волны
    static final int CONFIRM = 4;   // ждёт кнопку
    static final int OFF = 5;       // микрофон выключен
    static final int ERROR = 6;

    private static final long FADE_MS = 300;

    private final Paint paint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final RectF oval = new RectF();
    private final Icons icon = new Icons(Icons.MIC, Palette.TEXT);
    private final Icons off = new Icons(Icons.MIC_OFF, Palette.TEXT);
    private final Icons face = new Icons(Icons.ROBOT, 0);
    private final Icons check = new Icons(Icons.CHECK, Palette.TEXT);
    private int state = IDLE;
    private int from = Palette.ACCENT;
    private int color = Palette.ACCENT;
    private long since;
    private float target;
    private float loudness;

    Orb(Context context) {
        super(context);
    }

    void setState(int next) {
        if (next == state) {
            return;
        }
        from = current(SystemClock.uptimeMillis());
        state = next;
        color = next == SPEAKING ? Palette.GREEN : next == THINKING ? Palette.VIOLET
                : next == CONFIRM ? Palette.AMBER : next == ERROR ? Palette.RED
                : next == OFF ? Palette.OFF : Palette.ACCENT;
        since = SystemClock.uptimeMillis();
        target = 0;
        invalidate();
    }

    /** Громкость микрофона от 0 до 1. */
    void setLoudness(float value) {
        target = value;
    }

    private int current(long now) {
        float part = Math.min(1f, (now - since) / (float) FADE_MS);
        int mixed = 0xFF000000;
        for (int shift = 0; shift <= 16; shift += 8) {
            int a = (from >> shift) & 0xFF;
            int b = (color >> shift) & 0xFF;
            mixed |= Math.round(a + (b - a) * part) << shift;
        }
        return mixed;
    }

    @Override
    protected void onDraw(Canvas c) {
        long now = SystemClock.uptimeMillis();
        float size = Math.min(getWidth(), getHeight());
        float cx = getWidth() / 2f;
        float cy = getHeight() / 2f;
        if (state == ERROR && now - since < 600) { // короткая встряска, затем покой
            cx += (float) Math.sin((now - since) / 25.0) * size * 0.03f * (1 - (now - since) / 600f);
        }
        loudness += (target - loudness) * 0.25f;
        int tint = current(now);
        float core = size * 0.30f;
        paint.setStyle(Paint.Style.FILL);
        if (state == SPEAKING) {
            for (int i = 0; i < 3; i++) {
                float phase = ((now + i * 500) % 1500) / 1500f;
                ring(c, cx, cy, core + (size / 2 - core) * phase, tint, (int) (80 * (1 - phase)));
            }
        } else {
            float breath = state == LISTENING || state == CONFIRM || state == IDLE
                    ? (float) (Math.sin(now / 600.0) + 1) / 2 : 0;
            float grow = state == LISTENING ? loudness : 0;
            ring(c, cx, cy, core * (1.30f + 0.04f * breath + 0.30f * grow), tint, 30);
            ring(c, cx, cy, core * (1.15f + 0.03f * breath + 0.16f * grow), tint, 60);
        }
        paint.setColor(tint);
        c.drawCircle(cx, cy, core, paint);
        if (state == THINKING) {
            paint.setStyle(Paint.Style.STROKE);
            paint.setStrokeCap(Paint.Cap.ROUND);
            paint.setStrokeWidth(size * 0.025f);
            float r = core * 1.22f;
            oval.set(cx - r, cy - r, cx + r, cy + r);
            float angle = (now % 1200) * 0.3f;
            c.drawArc(oval, angle, 90, false, paint);
            c.drawArc(oval, angle + 180, 90, false, paint);
        }
        Icons inside = state == SPEAKING || state == THINKING ? face : state == CONFIRM ? check
                : state == OFF || state == ERROR ? off : icon;
        int half = Math.round(core * (inside == face ? 0.68f : 0.48f));
        inside.setBounds(Math.round(cx) - half, Math.round(cy) - half, Math.round(cx) + half, Math.round(cy) + half);
        inside.draw(c);
        boolean still = state == OFF || (state == ERROR && now - since >= 600);
        if (!still || now - since < FADE_MS) {
            postInvalidateOnAnimation(); // система сама не рисует невидимое окно
        }
    }

    private void ring(Canvas c, float x, float y, float r, int tint, int alpha) {
        paint.setColor((tint & 0x00FFFFFF) | (alpha << 24));
        c.drawCircle(x, y, r, paint);
    }
}
