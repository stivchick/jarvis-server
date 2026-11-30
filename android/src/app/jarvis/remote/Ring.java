package app.jarvis.remote;

import android.content.Context;
import android.graphics.Canvas;
import android.graphics.Paint;
import android.graphics.RectF;
import android.graphics.Typeface;
import android.view.View;

/** Круговой индикатор загрузки: дуга и процент в центре. */
final class Ring extends View {
    private final Paint track = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint arc = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint big = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint small = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final RectF oval = new RectF();
    private final String label;
    private double value = -1;

    Ring(Context context, String label) {
        super(context);
        this.label = label;
        track.setStyle(Paint.Style.STROKE);
        track.setColor(Palette.TRACK);
        arc.setStyle(Paint.Style.STROKE);
        arc.setStrokeCap(Paint.Cap.ROUND);
        arc.setColor(Palette.ACCENT);
        big.setColor(Palette.TEXT);
        big.setTextAlign(Paint.Align.CENTER);
        big.setTypeface(Typeface.DEFAULT_BOLD);
        small.setColor(Palette.MUTED);
        small.setTextAlign(Paint.Align.CENTER);
    }

    /** value < 0 — данных нет. */
    void setValue(double next) {
        if (next != value) {
            value = next;
            invalidate();
        }
    }

    @Override
    protected void onDraw(Canvas c) {
        float size = Math.min(getWidth(), getHeight());
        float width = size * 0.085f;
        float cx = getWidth() / 2f;
        float cy = getHeight() / 2f;
        float r = size / 2f - width;
        oval.set(cx - r, cy - r, cx + r, cy + r);
        track.setStrokeWidth(width);
        arc.setStrokeWidth(width);
        c.drawOval(oval, track);
        if (value >= 0) {
            c.drawArc(oval, -90, (float) (360 * Math.min(100, value) / 100), false, arc);
        }
        big.setTextSize(size * 0.22f);
        small.setTextSize(size * 0.1f);
        c.drawText(value < 0 ? "—" : Math.round(value) + "%", cx, cy + size * 0.04f, big);
        c.drawText(label, cx, cy + size * 0.19f, small);
    }
}
