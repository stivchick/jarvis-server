package app.jarvis.remote;

import android.content.Context;
import android.graphics.Canvas;
import android.graphics.Paint;
import android.graphics.Path;
import android.graphics.RectF;
import android.view.View;

/** Полоса нагрузки: рамка, деления через 10% и заливка на ширину, равную проценту. */
final class Gauge extends View {
    private final Paint paint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final RectF box = new RectF();
    private final Path clip = new Path();
    private final int color;
    private float part;

    Gauge(Context context, int color) {
        super(context);
        this.color = color;
        setImportantForAccessibility(IMPORTANT_FOR_ACCESSIBILITY_NO); // рядом стоит цифра
    }

    /** Меньше нуля — данных нет, полоса пустая. */
    void set(double percent) {
        part = part(percent);
        invalidate();
    }

    static float part(double percent) {
        return (float) (Double.isNaN(percent) ? 0 : Math.max(0, Math.min(100, percent)) / 100);
    }

    @Override
    protected void onDraw(Canvas c) {
        float line = Math.max(1, getResources().getDisplayMetrics().density);
        float r = getHeight() / 2f;
        box.set(line / 2, line / 2, getWidth() - line / 2, getHeight() - line / 2);
        clip.rewind();
        clip.addRoundRect(box, r, r, Path.Direction.CW);
        c.save();
        c.clipPath(clip);
        paint.setStyle(Paint.Style.FILL);
        paint.setColor(Palette.TICK);
        for (int i = 1; i < 10; i++) {
            float x = getWidth() * i / 10f;
            c.drawRect(x, 0, x + line, getHeight(), paint);
        }
        paint.setColor(color);
        c.drawRect(0, 0, getWidth() * part, getHeight(), paint);
        c.restore();
        paint.setStyle(Paint.Style.STROKE);
        paint.setStrokeWidth(line);
        paint.setColor(Palette.LINE);
        c.drawRoundRect(box, r, r, paint);
    }
}
