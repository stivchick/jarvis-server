package app.jarvis.remote;

import android.app.Activity;
import android.content.Context;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.graphics.Canvas;
import android.graphics.ColorFilter;
import android.graphics.Paint;
import android.graphics.PixelFormat;
import android.graphics.Rect;
import android.graphics.drawable.Drawable;
import android.view.View;
import android.view.Window;

import java.io.IOException;
import java.io.InputStream;

/** Фон всех экранов: картинка заполняет окно без искажения, лишнее обрезается поровну с двух сторон. */
final class Backdrop extends Drawable {
    private static final int LIGHT_NAVIGATION_BAR = 0x10; // View.SYSTEM_UI_FLAG_LIGHT_NAVIGATION_BAR, Android 8
    private static Bitmap picture;

    private final Paint paint = new Paint(Paint.FILTER_BITMAP_FLAG | Paint.DITHER_FLAG);
    private final Rect source = new Rect();

    /** Фон окна вместе со строкой состояния; значки системы тёмные. */
    static void apply(Activity activity) {
        if (picture == null) {
            picture = load(activity);
        }
        Window window = activity.getWindow();
        window.setBackgroundDrawable(new Backdrop());
        window.setStatusBarColor(0);
        window.setNavigationBarColor(Palette.NAV_BAR);
        window.getDecorView().setSystemUiVisibility(View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR | LIGHT_NAVIGATION_BAR);
    }

    private static Bitmap load(Context context) {
        try (InputStream in = context.getAssets().open("bg-pastel.png")) {
            return BitmapFactory.decodeStream(in);
        } catch (IOException e) {
            return null; // останется ровный цвет
        }
    }

    /** Какая часть картинки w×h видна в окне с такими сторонами: {left, top, right, bottom}. */
    static int[] cover(int w, int h, int boxW, int boxH) {
        float scale = Math.max(boxW / (float) w, boxH / (float) h);
        int partW = Math.min(w, Math.round(boxW / scale));
        int partH = Math.min(h, Math.round(boxH / scale));
        int left = (w - partW) / 2;
        int top = (h - partH) / 2;
        return new int[] {left, top, left + partW, top + partH};
    }

    @Override
    public void draw(Canvas canvas) {
        Rect box = getBounds();
        canvas.drawColor(Palette.BG);
        if (picture != null && box.width() > 0 && box.height() > 0) {
            int[] part = cover(picture.getWidth(), picture.getHeight(), box.width(), box.height());
            source.set(part[0], part[1], part[2], part[3]);
            canvas.drawBitmap(picture, source, box, paint);
        }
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
