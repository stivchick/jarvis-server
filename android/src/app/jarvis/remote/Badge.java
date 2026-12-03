package app.jarvis.remote;

import android.content.Context;
import android.graphics.Canvas;
import android.graphics.ColorFilter;
import android.graphics.Paint;
import android.graphics.PixelFormat;
import android.graphics.RadialGradient;
import android.graphics.Rect;
import android.graphics.RectF;
import android.graphics.Shader;
import android.graphics.drawable.Drawable;

/** Малая сфера без движения: аватар в чате. Сетка 48×48, как знак в окне на ПК (emblem.js, mark). */
final class Badge extends Drawable {
    private final Paint paint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final RectF oval = new RectF(3, 17.5f, 45, 30.5f);
    private final RadialGradient core = new RadialGradient(18.6f, 17.4f, 19.6f,
            new int[] {0xFFC9F4FF, Palette.ACCENT, 0xFF071533}, new float[] {0, 0.4f, 1}, Shader.TileMode.CLAMP);

    Badge(Context context) {
    }

    @Override
    public void draw(Canvas c) {
        Rect box = getBounds();
        float scale = Math.min(box.width(), box.height()) / 48f;
        c.save();
        c.translate(box.exactCenterX() - 24 * scale, box.exactCenterY() - 24 * scale);
        c.scale(scale, scale);
        paint.setShader(null);
        paint.setStyle(Paint.Style.FILL);
        paint.setColor(Palette.ACCENT);
        paint.setAlpha(41);
        c.drawCircle(24, 24, 22, paint);
        paint.setAlpha(255);
        paint.setShader(core);
        c.drawCircle(24, 24, 14, paint);
        paint.setShader(null);
        paint.setStyle(Paint.Style.STROKE);
        paint.setStrokeWidth(1.4f);
        paint.setColor(Palette.CYAN);
        paint.setAlpha(191);
        c.rotate(-24, 24, 24);
        c.drawOval(oval, paint);
        c.restore();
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
