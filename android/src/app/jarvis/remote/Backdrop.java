package app.jarvis.remote;

import android.app.Activity;
import android.graphics.Canvas;
import android.graphics.ColorFilter;
import android.graphics.LinearGradient;
import android.graphics.Paint;
import android.graphics.PixelFormat;
import android.graphics.RadialGradient;
import android.graphics.Rect;
import android.graphics.Shader;
import android.graphics.drawable.Drawable;
import android.view.View;
import android.view.Window;

/** Фон всех экранов: почти чёрный синий и мягкое синее свечение сверху. Рисуется кодом, картинок нет. */
final class Backdrop extends Drawable {
    private final Paint paint = new Paint(Paint.DITHER_FLAG);
    private int shadedW;
    private int shadedH;
    private Shader fade;
    private Shader glow;

    /** Фон окна вместе со строкой состояния; значки системы светлые. */
    static void apply(Activity activity) {
        Window window = activity.getWindow();
        window.setBackgroundDrawable(new Backdrop());
        window.setStatusBarColor(0);
        window.setNavigationBarColor(Palette.NAV_BAR);
        window.getDecorView().setSystemUiVisibility(0); // тёмный фон: светлые значки строки состояния и навигации
    }

    /** Где центр свечения и его радиус в окне w×h: {x, y, радиус}. Свечение сверху, по ширине экрана. */
    static int[] glow(int w, int h) {
        return new int[] {Math.round(w * 0.62f), Math.round(-h * 0.06f), Math.round(Math.max(w, h * 0.55f) * 0.95f)};
    }

    @Override
    public void draw(Canvas canvas) {
        Rect box = getBounds();
        if (box.width() <= 0 || box.height() <= 0) {
            return;
        }
        if (fade == null || shadedW != box.width() || shadedH != box.height()) {
            shadedW = box.width();
            shadedH = box.height();
            fade = new LinearGradient(0, box.top, 0, box.top + shadedH * 0.55f, Palette.BG_2, Palette.BG, Shader.TileMode.CLAMP);
            int[] g = glow(shadedW, shadedH);
            glow = new RadialGradient(box.left + g[0], box.top + g[1], g[2], new int[] {0x38348BFF, 0x14348BFF, 0x00348BFF},
                    new float[] {0, 0.5f, 1}, Shader.TileMode.CLAMP);
        }
        paint.setShader(fade);
        canvas.drawRect(box, paint);
        paint.setShader(glow);
        canvas.drawRect(box, paint);
    }

    @Override
    public void setAlpha(int alpha) {
    }

    @Override
    public void setColorFilter(ColorFilter filter) {
    }

    @Override
    public int getOpacity() {
        return PixelFormat.OPAQUE;
    }
}
