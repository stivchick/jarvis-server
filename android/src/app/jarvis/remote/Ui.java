package app.jarvis.remote;

import android.content.Context;
import android.content.res.ColorStateList;
import android.graphics.drawable.Drawable;
import android.graphics.drawable.GradientDrawable;
import android.graphics.drawable.RippleDrawable;
import android.provider.Settings;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.View;
import android.widget.EditText;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.TextView;

/** Общий стиль всех экранов (DESIGN.md): отступы, стеклянные карточки, шрифты, кнопки и переходы. */
final class Ui {
    static final int SIDE = 20;        // поля экрана
    static final int TOP = 28;         // отступ шапки
    static final int GAP = 12;         // между карточками
    static final int RADIUS = 16;      // кнопки, поля, карточки, пузыри
    static final int ICON = 44;        // кнопка-иконка и наименьшая зона нажатия
    static final int BUTTON = 56;      // основная кнопка
    static final int APPEAR_MS = 200;

    private Ui() {
    }

    /** Заливка с рамкой; width — толщина рамки в dp. */
    static GradientDrawable outlined(Context context, int color, int line, float width) {
        GradientDrawable shape = rounded(context, color, RADIUS);
        shape.setStroke(Math.max(1, Math.round(width * context.getResources().getDisplayMetrics().density)), line);
        return shape;
    }

    static GradientDrawable glass(Context context) {
        return outlined(context, Palette.GLASS, Palette.LINE, 1);
    }

    static LinearLayout card(Context context) {
        LinearLayout card = column(context);
        int pad = dp(context, 14);
        card.setPadding(pad, pad, pad, pad);
        card.setBackground(outlined(context, Palette.GLASS, Palette.LINE, 1));
        return card;
    }

    /** Шапка экрана: заголовок с пояснением, кнопки справа, линия снизу. */
    static LinearLayout header(Context context, String title, String note, View... buttons) {
        LinearLayout words = column(context);
        words.addView(title(context, title, 34), titleParams(context));
        if (!note.isEmpty()) {
            TextView small = text(context, note, 13, Palette.MUTED, false);
            small.setTypeface(Fonts.plex(context, 500));
            words.addView(small, spaced(context, -1, 4));
        }
        return header(context, words, buttons);
    }

    static LinearLayout header(Context context, View words, View... buttons) {
        LinearLayout box = column(context);
        LinearLayout row = row(context);
        row.setGravity(Gravity.BOTTOM);
        row.setPadding(0, dp(context, TOP), 0, dp(context, 12));
        row.addView(words, new LinearLayout.LayoutParams(0, -2, 1));
        for (View button : buttons) {
            LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(dp(context, ICON), dp(context, ICON));
            params.leftMargin = dp(context, 8);
            row.addView(button, params);
        }
        box.addView(row);
        box.addView(line(context, Palette.LINE), new LinearLayout.LayoutParams(-1, Math.max(1, dp(context, 1))));
        return box;
    }

    /** Заголовок в одну строку: крупный шрифт телефона его не увеличивает, он и так большой. */
    static TextView title(Context context, String value, float size) {
        TextView view = heading(context, value, size, 700);
        view.setTextSize(TypedValue.COMPLEX_UNIT_DIP, size);
        view.setSingleLine(true);
        return view;
    }

    /** У Tektur строка выше букв: лишнее убирается, чтобы шапка была как в макете. */
    static LinearLayout.LayoutParams titleParams(Context context) {
        LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(-1, -2);
        params.topMargin = -dp(context, 6);
        params.bottomMargin = -dp(context, 6);
        return params;
    }

    static float fontScale(Context context) {
        return context.getResources().getConfiguration().fontScale;
    }

    static View line(Context context, int color) {
        View line = new View(context);
        line.setBackgroundColor(color);
        return line;
    }

    /** Разделитель строк списка. */
    static void divide(LinearLayout list, boolean strong) {
        Context context = list.getContext();
        list.addView(line(context, strong ? Palette.LINE : Palette.LINE_SOFT),
                new LinearLayout.LayoutParams(-1, Math.max(1, dp(context, 1))));
    }

    /** Надпись шрифтом Tektur. */
    static TextView heading(Context context, CharSequence value, float sp, int weight) {
        TextView view = text(context, value, sp, Palette.TEXT, false);
        view.setTypeface(Fonts.tektur(context, weight));
        view.setIncludeFontPadding(false);
        return view;
    }

    /** Кнопка-иконка 44×44: стекло с рамкой. */
    static ImageView iconButton(Context context, int kind, int color, String label, View.OnClickListener listener) {
        ImageView image = new ImageView(context);
        image.setImageDrawable(new Icons(kind, color));
        int pad = dp(context, 12);
        image.setPadding(pad, pad, pad, pad);
        pressable(image, glass(context));
        image.setContentDescription(label);
        image.setOnClickListener(listener);
        return image;
    }

    /** Основная кнопка: голубая или стекло с рамкой цвета line. kind < 0 — без значка. */
    static LinearLayout button(Context context, int kind, String label, boolean primary, int color, int line,
                               View.OnClickListener listener) {
        LinearLayout box = row(context);
        box.setGravity(Gravity.CENTER);
        box.setMinimumHeight(dp(context, BUTTON));
        pressable(box, primary ? accent(context) : outlined(context, Palette.GLASS, line, 1));
        if (kind >= 0) {
            ImageView image = new ImageView(context);
            image.setImageDrawable(new Icons(kind, primary ? Palette.ON_ACCENT : line));
            LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(dp(context, 18), dp(context, 18));
            params.rightMargin = dp(context, 10);
            box.addView(image, params);
        }
        TextView words = text(context, label, 15, color, true);
        words.setGravity(Gravity.CENTER);
        box.addView(words);
        box.setContentDescription(label);
        box.setOnClickListener(listener);
        return box;
    }

    /** Поле ввода. */
    static void field(EditText input) {
        Context context = input.getContext();
        plain(input);
        input.setBackground(glass(context));
        input.setMinHeight(dp(context, 50));
        input.setPadding(dp(context, 14), dp(context, 10), dp(context, 14), dp(context, 10));
    }

    /** Текст поля ввода без рамки. */
    static void plain(EditText input) {
        input.setTextSize(16);
        input.setTextColor(Palette.TEXT);
        input.setHintTextColor(Palette.MUTED);
        input.setTypeface(Fonts.plex(input.getContext(), 400));
        input.setBackground(null);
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

    /** Анимация не выключена в настройках телефона. */
    static boolean animated(Context context) {
        return Settings.Global.getFloat(context.getContentResolver(),
                Settings.Global.ANIMATOR_DURATION_SCALE, 1f) > 0;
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
        view.setBackground(new RippleDrawable(ColorStateList.valueOf(Palette.RIPPLE), shape, null));
        view.setClickable(true);
    }

    static TextView text(Context context, CharSequence value, float sp, int color, boolean bold) {
        TextView view = new TextView(context);
        view.setText(value);
        view.setTextSize(sp);
        view.setTextColor(color);
        view.setTypeface(Fonts.plex(context, bold ? 600 : 400));
        return view;
    }

    static TextView pill(Context context, String label, boolean primary, View.OnClickListener listener) {
        TextView view = text(context, label, 15, primary ? Palette.ON_ACCENT : Palette.TEXT, true);
        view.setGravity(Gravity.CENTER);
        view.setMinHeight(dp(context, ICON));
        view.setPadding(dp(context, 16), dp(context, 9), dp(context, 16), dp(context, 9));
        pressable(view, primary ? accent(context) : glass(context));
        view.setOnClickListener(listener);
        return view;
    }

    /** Заливка основной кнопки: синий сверху светлее. */
    static GradientDrawable accent(Context context) {
        GradientDrawable shape = new GradientDrawable(GradientDrawable.Orientation.TOP_BOTTOM,
                new int[] {0xFF3D8FFF, Palette.ACCENT_FILL});
        shape.setCornerRadius(dp(context, RADIUS));
        return shape;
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
