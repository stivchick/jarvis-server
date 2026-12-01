package app.jarvis.remote;

import android.content.Context;
import android.graphics.Canvas;
import android.graphics.ColorFilter;
import android.graphics.DashPathEffect;
import android.graphics.Paint;
import android.graphics.Path;
import android.graphics.PixelFormat;
import android.graphics.Rect;
import android.graphics.RectF;
import android.graphics.Typeface;
import android.graphics.drawable.Drawable;

/** Малая эмблема с буквой J: аватар в чате. Сетка 240×240, как в SVG. */
final class Badge extends Drawable {
    private final Paint paint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Path path = new Path();
    private final Typeface face;

    Badge(Context context) {
        face = Fonts.tektur(context, 700);
    }

    @Override
    public void draw(Canvas c) {
        Rect box = getBounds();
        float scale = Math.min(box.width(), box.height()) / 240f;
        c.save();
        c.translate(box.exactCenterX() - 120 * scale, box.exactCenterY() - 120 * scale);
        c.scale(scale, scale);
        disc(c, 120, Palette.INK);
        arc(c, 98, 0, 359.99f, Palette.EMBLEM_LIGHT, 204, 12, new DashPathEffect(new float[] {2, 8}, 0));
        arc(c, 74, 0, 359.99f, Palette.EMBLEM_MID, 255, 26, new DashPathEffect(new float[] {40, 6}, 0));
        paint.setStrokeCap(Paint.Cap.ROUND);
        arc(c, 88, 150, 45.6f, Palette.EMBLEM_AMBER, 255, 7, null);
        paint.setStrokeCap(Paint.Cap.BUTT);
        disc(c, 50, Palette.EMBLEM_CORE);
        arc(c, 50, 0, 359.99f, Palette.EMBLEM, 255, 5, null);
        paint.setStyle(Paint.Style.FILL);
        paint.setColor(0xFFFFFFFF);
        paint.setTypeface(face);
        paint.setTextSize(60);
        paint.setTextAlign(Paint.Align.CENTER);
        c.drawText("J", 120, 142, paint);
        c.restore();
    }

    private void disc(Canvas c, float radius, int color) {
        paint.setStyle(Paint.Style.FILL);
        paint.setColor(color);
        c.drawCircle(120, 120, radius, paint);
    }

    private void arc(Canvas c, float r, float start, float sweep, int color, int alpha, float width,
                     DashPathEffect dash) {
        paint.setStyle(Paint.Style.STROKE);
        paint.setColor(color);
        paint.setAlpha(alpha);
        paint.setStrokeWidth(width);
        paint.setPathEffect(dash);
        path.rewind();
        path.addArc(new RectF(120 - r, 120 - r, 120 + r, 120 + r), start, sweep);
        c.drawPath(path, paint);
        paint.setPathEffect(null);
    }

    @Override
    public void setAlpha(int alpha) {
    }

    @Override
    public void setColorFilter(ColorFilter filter) {
    }

    @Override
    public int getOpacity() {
        return PixelFormat.TRANSLUCENT;
    }
}
