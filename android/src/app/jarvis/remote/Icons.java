package app.jarvis.remote;

import android.graphics.Canvas;
import android.graphics.ColorFilter;
import android.graphics.Paint;
import android.graphics.Path;
import android.graphics.PixelFormat;
import android.graphics.Rect;
import android.graphics.RectF;
import android.graphics.drawable.Drawable;

/** Иконки интерфейса, нарисованные кодом в сетке 24×24 (без файлов ресурсов). */
final class Icons extends Drawable {
    static final int MONITOR = 0, GEAR = 1, CPU = 2, MEMORY = 3, DISK = 4, DOWNLOAD = 5, CHAT = 6,
            CHECK = 7, BARS = 8, HOME = 9, FOLDER = 10, BACK = 11, ARROW = 12, MORE = 13, SEND = 14,
            MIC = 15, STOP = 16, FILE = 17, ROBOT = 18, PLUS = 19, POWER = 20, SILENCE = 21,
            MIC_OFF = 22, CLOSE = 23, TRASH = 24;

    private final int kind;
    private final Paint paint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final RectF oval = new RectF();
    private int color;

    Icons(int kind, int color) {
        this.kind = kind;
        this.color = color;
        paint.setStrokeCap(Paint.Cap.ROUND);
        paint.setStrokeJoin(Paint.Join.ROUND);
    }

    void setColor(int value) {
        color = value;
        invalidateSelf();
    }

    @Override
    public void draw(Canvas c) {
        Rect b = getBounds();
        float s = Math.min(b.width(), b.height()) / 24f;
        c.save();
        c.translate(b.left + (b.width() - 24 * s) / 2, b.top + (b.height() - 24 * s) / 2);
        c.scale(s, s);
        paint.setColor(color);
        paint.setStrokeWidth(1.9f);
        stroke();
        switch (kind) {
            case MONITOR:
                rect(c, 2, 3, 22, 17, 2.5f);
                line(c, 12, 17, 12, 21);
                line(c, 8, 21, 16, 21);
                poly(c, 5, 10, 8, 10, 10, 6.5f, 13, 13.5f, 15, 10, 19, 10);
                break;
            case GEAR:
                circle(c, 12, 12, 6.3f);
                circle(c, 12, 12, 2.4f);
                fill();
                for (int i = 0; i < 8; i++) {
                    c.save();
                    c.rotate(45 * i, 12, 12);
                    rect(c, 10.4f, 1.8f, 13.6f, 6.2f, 1f);
                    c.restore();
                }
                break;
            case CPU:
                rect(c, 6, 6, 18, 18, 2);
                for (int p = 9; p <= 15; p += 3) {
                    line(c, p, 2.5f, p, 6);
                    line(c, p, 18, p, 21.5f);
                    line(c, 2.5f, p, 6, p);
                    line(c, 18, p, 21.5f, p);
                }
                fill();
                rect(c, 9.5f, 9.5f, 14.5f, 14.5f, 1);
                break;
            case MEMORY:
                arc(c, 4, 2.5f, 20, 8.5f, 0, 360);
                line(c, 4, 5.5f, 4, 18.5f);
                line(c, 20, 5.5f, 20, 18.5f);
                arc(c, 4, 9, 20, 15, 0, 180);
                arc(c, 4, 15.5f, 20, 21.5f, 0, 180);
                break;
            case DISK:
                rect(c, 3, 13, 21, 21, 2);
                poly(c, 5, 13, 7.5f, 4, 16.5f, 4, 19, 13);
                fill();
                circle(c, 17, 17, 1.3f);
                break;
            case DOWNLOAD:
                line(c, 12, 3, 12, 15);
                poly(c, 7, 10, 12, 15, 17, 10);
                poly(c, 4, 15, 4, 20, 20, 20, 20, 15);
                break;
            case CHAT:
                rect(c, 3, 4, 21, 17, 3.5f);
                poly(c, 7.5f, 17, 7.5f, 21, 12, 17);
                fill();
                circle(c, 8, 10.5f, 1.3f);
                circle(c, 12, 10.5f, 1.3f);
                circle(c, 16, 10.5f, 1.3f);
                break;
            case CHECK:
                rect(c, 3, 3, 21, 21, 3.5f);
                poly(c, 7.5f, 12, 10.5f, 15, 16.5f, 9);
                break;
            case BARS:
                fill();
                rect(c, 2.5f, 13, 6, 21, 1);
                rect(c, 7.5f, 8, 11, 21, 1);
                rect(c, 12.5f, 3, 16, 21, 1);
                rect(c, 17.5f, 10, 21, 21, 1);
                break;
            case HOME:
                closed(c, 4, 10.5f, 12, 4, 20, 10.5f, 20, 20, 14.5f, 20, 14.5f, 14.5f, 9.5f, 14.5f,
                        9.5f, 20, 4, 20);
                break;
            case FOLDER:
                closed(c, 3, 5.5f, 9.5f, 5.5f, 11.5f, 8.5f, 21, 8.5f, 21, 19.5f, 3, 19.5f);
                break;
            case BACK:
                line(c, 20, 12, 4, 12);
                poly(c, 10, 6, 4, 12, 10, 18);
                break;
            case ARROW:
                line(c, 4, 12, 20, 12);
                poly(c, 14, 6, 20, 12, 14, 18);
                break;
            case MORE:
                fill();
                circle(c, 12, 5, 1.9f);
                circle(c, 12, 12, 1.9f);
                circle(c, 12, 19, 1.9f);
                break;
            case SEND:
                fill();
                closed(c, 3, 3.5f, 21.5f, 12, 3, 20.5f, 6, 12);
                break;
            case MIC:
                rect(c, 9, 3, 15, 14, 3);
                arc(c, 5.5f, 4.5f, 18.5f, 17.5f, 0, 180);
                line(c, 12, 17.5f, 12, 21);
                line(c, 8.5f, 21, 15.5f, 21);
                break;
            case MIC_OFF:
                rect(c, 9, 3, 15, 14, 3);
                arc(c, 5.5f, 4.5f, 18.5f, 17.5f, 0, 180);
                line(c, 12, 17.5f, 12, 21);
                line(c, 8.5f, 21, 15.5f, 21);
                line(c, 3.5f, 3, 20.5f, 20);
                break;
            case TRASH:
                line(c, 4, 6.5f, 20, 6.5f);
                poly(c, 9, 6.5f, 9.5f, 3.5f, 14.5f, 3.5f, 15, 6.5f);
                poly(c, 6, 6.5f, 7, 20.5f, 17, 20.5f, 18, 6.5f);
                line(c, 10, 10.5f, 10.3f, 16.5f);
                line(c, 14, 10.5f, 13.7f, 16.5f);
                break;
            case CLOSE:
                line(c, 6, 6, 18, 18);
                line(c, 18, 6, 6, 18);
                break;
            case STOP:
                fill();
                rect(c, 6, 6, 18, 18, 2.5f);
                break;
            case FILE:
                closed(c, 6, 2.5f, 14, 2.5f, 19, 7.5f, 19, 21.5f, 6, 21.5f);
                poly(c, 14, 2.5f, 14, 7.5f, 19, 7.5f);
                break;
            case PLUS:
                line(c, 12, 5, 12, 19);
                line(c, 5, 12, 19, 12);
                break;
            case POWER:
                arc(c, 4, 5, 20, 21, -60, 300);
                line(c, 12, 2.5f, 12, 11);
                break;
            case SILENCE: // динамик, перечёркнутый крестиком
                closed(c, 3, 9, 7, 9, 12, 4.5f, 12, 19.5f, 7, 15, 3, 15);
                line(c, 15.5f, 9, 21, 15);
                line(c, 21, 9, 15.5f, 15);
                break;
            case ROBOT:
                robot(c);
                break;
            default:
                break;
        }
        c.restore();
    }

    /** Цветной аватар Джарвиса: светлая голова, тёмный экран и голубые глаза. */
    private void robot(Canvas c) {
        fill();
        paint.setColor(0xFF2F7BFF);
        rect(c, 1.8f, 10, 4.4f, 15.5f, 1.2f);
        rect(c, 19.6f, 10, 22.2f, 15.5f, 1.2f);
        paint.setColor(0xFFDDE6F5);
        line(c, 12, 5, 12, 2.6f);
        circle(c, 12, 2.2f, 1.3f);
        rect(c, 3.8f, 5, 20.2f, 20.5f, 6.5f);
        paint.setColor(0xFF0B1430);
        rect(c, 6.3f, 8.2f, 17.7f, 17, 4.2f);
        paint.setColor(0xFF52C6FF);
        circle(c, 9.6f, 12.6f, 1.7f);
        circle(c, 14.4f, 12.6f, 1.7f);
    }

    private void stroke() {
        paint.setStyle(Paint.Style.STROKE);
    }

    private void fill() {
        paint.setStyle(Paint.Style.FILL);
    }

    private void line(Canvas c, float x1, float y1, float x2, float y2) {
        Paint.Style was = paint.getStyle();
        stroke();
        c.drawLine(x1, y1, x2, y2, paint);
        paint.setStyle(was);
    }

    private void rect(Canvas c, float l, float t, float r, float b, float radius) {
        c.drawRoundRect(l, t, r, b, radius, radius, paint);
    }

    private void circle(Canvas c, float x, float y, float r) {
        c.drawCircle(x, y, r, paint);
    }

    private void arc(Canvas c, float l, float t, float r, float b, float start, float sweep) {
        oval.set(l, t, r, b);
        c.drawArc(oval, start, sweep, false, paint);
    }

    private void poly(Canvas c, float... p) {
        c.drawPath(path(false, p), paint);
    }

    private void closed(Canvas c, float... p) {
        c.drawPath(path(true, p), paint);
    }

    private static Path path(boolean close, float[] p) {
        Path path = new Path();
        path.moveTo(p[0], p[1]);
        for (int i = 2; i + 1 < p.length; i += 2) {
            path.lineTo(p[i], p[i + 1]);
        }
        if (close) {
            path.close();
        }
        return path;
    }

    @Override
    public void setAlpha(int alpha) {
        paint.setAlpha(alpha);
    }

    @Override
    public void setColorFilter(ColorFilter filter) {
        paint.setColorFilter(filter);
    }

    @Override
    public int getOpacity() {
        return PixelFormat.TRANSLUCENT;
    }
}
