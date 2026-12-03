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
            MIC = 15, STOP = 16, FILE = 17, TASKS = 18, PLUS = 19, POWER = 20, SILENCE = 21,
            MIC_OFF = 22, CLOSE = 23, TRASH = 24, SEARCH = 25, REFRESH = 26, BOOKMARK = 27, IMAGE = 28,
            CAMERA = 29;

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
                rect(c, 3, 4, 21, 16, 1);
                line(c, 9, 20, 15, 20);
                line(c, 12, 16, 12, 20);
                break;
            case GEAR:
                line(c, 4, 7, 14, 7);
                line(c, 18, 7, 20, 7);
                circle(c, 16, 7, 2);
                line(c, 4, 17, 8, 17);
                line(c, 12, 17, 20, 17);
                circle(c, 10, 17, 2);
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
                // круглое облачко с хвостиком слева внизу
                oval.set(4, 4, 20, 20);
                Path cloud = new Path();
                cloud.moveTo(4, 20);
                cloud.lineTo(5, 15.4f);
                cloud.arcTo(oval, 154, 323);
                cloud.close();
                c.drawPath(cloud, paint);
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
                circle(c, 12, 12, 8);
                circle(c, 12, 12, 3);
                break;
            case FOLDER:
                Path folder = new Path();
                folder.moveTo(3, 7);
                folder.quadTo(3, 5, 5, 5);
                folder.lineTo(9, 5);
                folder.lineTo(11, 7);
                folder.lineTo(19, 7);
                folder.quadTo(21, 7, 21, 9);
                folder.lineTo(21, 18);
                folder.quadTo(21, 20, 19, 20);
                folder.lineTo(5, 20);
                folder.quadTo(3, 20, 3, 18);
                folder.close();
                c.drawPath(folder, paint);
                break;
            case BACK:
                poly(c, 15, 18, 9, 12, 15, 6);
                break;
            case ARROW:
                poly(c, 9, 6, 15, 12, 9, 18);
                break;
            case MORE:
                fill();
                circle(c, 12, 5, 1.9f);
                circle(c, 12, 12, 1.9f);
                circle(c, 12, 19, 1.9f);
                break;
            case SEND:
                paint.setStrokeWidth(2.4f);
                line(c, 12, 19, 12, 5);
                poly(c, 6, 11, 12, 5, 18, 11);
                break;
            case MIC:
                rect(c, 9, 3, 15, 14, 3);
                arc(c, 5, 4, 19, 18, 0, 180);
                line(c, 12, 18, 12, 21);
                break;
            case MIC_OFF:
                rect(c, 9, 3, 15, 14, 3);
                arc(c, 5, 4, 19, 18, 0, 180);
                line(c, 12, 18, 12, 21);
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
                line(c, 12, 3, 12, 12);
                arc(c, 4, 4.3f, 20, 20.3f, -41, 262);
                break;
            case SILENCE:
                // перечёркнутый динамик
                closed(c, 11, 5, 6, 9, 2, 9, 2, 15, 6, 15, 11, 19);
                line(c, 22, 9, 16, 15);
                line(c, 16, 9, 22, 15);
                break;
            case TASKS:
                for (int y = 6; y <= 18; y += 6) {
                    line(c, 9, y, 20, y);
                }
                poly(c, 3, 6, 4.5f, 7.5f, 7, 5);
                poly(c, 3, 12, 4.5f, 13.5f, 7, 11);
                break;
            case SEARCH:
                circle(c, 11, 11, 7);
                line(c, 20, 20, 16.5f, 16.5f);
                break;
            case REFRESH:
                arc(c, 4, 4, 20, 20, 0, 315);
                poly(c, 20, 4, 20, 9, 15, 9);
                break;
            case BOOKMARK: // вкладка «Память», как bookmark в icons.js
                closed(c, 6.5f, 3.5f, 17.5f, 3.5f, 17.5f, 20.5f, 12, 16.5f, 6.5f, 20.5f);
                break;
            case IMAGE: // как image в icons.js
                rect(c, 3, 4, 21, 20, 2.5f);
                circle(c, 9, 9.5f, 1.8f);
                poly(c, 3.5f, 18, 9, 12.5f, 13, 16.5f, 15.5f, 14, 20.5f, 19);
                break;
            case CAMERA: // как camera в icons.js
                rect(c, 3, 8, 21, 19.5f, 1);
                poly(c, 7, 8, 8.5f, 5.5f, 15.5f, 5.5f, 17, 8);
                circle(c, 12, 13.5f, 3.5f);
                break;
            default:
                break;
        }
        c.restore();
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
