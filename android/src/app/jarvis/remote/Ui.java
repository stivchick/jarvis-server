package app.jarvis.remote;

import android.content.Context;
import android.content.res.ColorStateList;
import android.graphics.Typeface;
import android.graphics.drawable.Drawable;
import android.graphics.drawable.GradientDrawable;
import android.graphics.drawable.RippleDrawable;
import android.view.Gravity;
import android.view.View;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.TextView;

/** Общий стиль всех экранов: отступы, карточки, шрифты, кнопки и переходы. */
final class Ui {
    static final int SIDE = 20;        // поля экрана
    static final int GAP = 12;         // между карточками
    static final int CARD_RADIUS = 18;
    static final int APPEAR_MS = 200;

    private Ui() {
    }

    static GradientDrawable stroked(Context context, int color, int radius) {
        GradientDrawable shape = rounded(context, color, radius);
        shape.setStroke(dp(context, 1), Palette.STROKE);
        return shape;
    }

    static LinearLayout card(Context context) {
        LinearLayout card = column(context);
        int pad = dp(context, 16);
        card.setPadding(pad, pad, pad, pad);
        card.setBackground(stroked(context, Palette.CARD, CARD_RADIUS));
        return card;
    }

    /** Заголовок экрана с пояснением; одинаков на всех вкладках. */
    static LinearLayout pageTitle(Context context, String title, String note) {
        LinearLayout box = column(context);
        box.addView(text(context, title, 24, Palette.TEXT, true));
        if (!note.isEmpty()) {
            TextView small = text(context, note, 14, Palette.MUTED, false);
            small.setPadding(0, dp(context, 2), 0, 0);
            box.addView(small);
        }
        return box;
    }

    /** Поле ввода в виде карточки. */
    static void field(EditText input) {
        Context context = input.getContext();
        input.setTextSize(15);
        input.setTextColor(Palette.TEXT);
        input.setHintTextColor(Palette.MUTED);
        input.setBackground(stroked(context, Palette.CARD_HI, 14));
        input.setPadding(dp(context, 14), dp(context, 12), dp(context, 14), dp(context, 12));
    }

    /** Параметры с отступом сверху; width -1 — на всю ширину, -2 — по содержимому. */
    static LinearLayout.LayoutParams spaced(Context context, int width, int top) {
        LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(width, -2);
        params.topMargin = dp(context, top);
        return params;
    }

    /** Плавное появление с лёгким подъёмом. */
    static void appear(View view) {
        view.animate().cancel();
        view.setAlpha(0f);
        view.setTranslationY(dp(view.getContext(), 10));
        view.animate().alpha(1f).translationY(0f).setDuration(APPEAR_MS).start();
    }

    static int dp(Context context, int value) {
        return Math.round(value * context.getResources().getDisplayMetrics().density);
    }

    static GradientDrawable rounded(Context context, int color, int radius) {
        GradientDrawable shape = new GradientDrawable();
        shape.setColor(color);
        shape.setCornerRadius(dp(context, radius));
        return shape;
    }

    static GradientDrawable oval(int color) {
        GradientDrawable shape = new GradientDrawable();
        shape.setShape(GradientDrawable.OVAL);
        shape.setColor(color);
        return shape;
    }

    static void pressable(View view, Drawable shape) {
        view.setBackground(new RippleDrawable(ColorStateList.valueOf(0x33FFFFFF), shape, null));
        view.setClickable(true);
    }

    static TextView text(Context context, CharSequence value, float sp, int color, boolean bold) {
        TextView view = new TextView(context);
        view.setText(value);
        view.setTextSize(sp);
        view.setTextColor(color);
        if (bold) {
            view.setTypeface(Typeface.create("sans-serif-medium", Typeface.NORMAL));
        }
        return view;
    }

    static TextView pill(Context context, String label, boolean primary, View.OnClickListener listener) {
        TextView view = text(context, label, 15, Palette.TEXT, true);
        view.setGravity(Gravity.CENTER);
        view.setPadding(dp(context, 20), dp(context, 11), dp(context, 20), dp(context, 11));
        GradientDrawable shape = rounded(context, primary ? Palette.ACCENT : Palette.CARD_HI, 22);
        if (!primary) {
            shape.setStroke(dp(context, 1), Palette.STROKE);
        }
        pressable(view, shape);
        view.setOnClickListener(listener);
        return view;
    }

    static LinearLayout row(Context context) {
        LinearLayout layout = new LinearLayout(context);
        layout.setGravity(Gravity.CENTER_VERTICAL);
        return layout;
    }

    static LinearLayout column(Context context) {
        LinearLayout layout = new LinearLayout(context);
        layout.setOrientation(LinearLayout.VERTICAL);
        return layout;
    }
}
