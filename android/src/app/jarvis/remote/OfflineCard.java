package app.jarvis.remote;

import android.content.Context;
import android.view.Gravity;
import android.view.View;
import android.widget.LinearLayout;
import android.widget.TextView;

/** «Нет связи»: что случилось и кнопка, чтобы повторить. Полная — на вкладках, узкая — в чате. */
final class OfflineCard extends LinearLayout {
    private final TextView title;
    private final TextView body;
    private final TextView button;

    OfflineCard(Context context, boolean compact, View.OnClickListener action) {
        super(context);
        int pad = Ui.dp(context, compact ? 12 : 18);
        setPadding(pad, pad, pad, pad);
        setBackground(Ui.outlined(context, Palette.GLASS, Palette.LINE, 1));
        setOrientation(compact ? HORIZONTAL : VERTICAL);
        setGravity(compact ? Gravity.CENTER_VERTICAL : Gravity.CENTER_HORIZONTAL);
        title = Ui.text(context, "", compact ? 14 : 17, Palette.TEXT, true);
        body = Ui.text(context, "", compact ? 13 : 14, Palette.MUTED, false);
        button = Ui.pill(context, "", true, action);
        if (compact) {
            LinearLayout words = Ui.column(context);
            words.setPadding(0, 0, Ui.dp(context, 10), 0);
            words.addView(title);
            words.addView(body);
            addView(words, new LayoutParams(0, -2, 1));
            addView(button, new LayoutParams(-2, -2));
        } else {
            title.setGravity(Gravity.CENTER);
            body.setGravity(Gravity.CENTER);
            body.setPadding(0, Ui.dp(context, 4), 0, 0);
            addView(title, new LayoutParams(-1, -2));
            addView(body, new LayoutParams(-1, -2));
            addView(button, Ui.spaced(context, -2, 14));
        }
        setVisibility(GONE);
    }

    /** enabled == false — проверка уже идёт. */
    void show(String head, String text, String action, boolean enabled) {
        title.setText(head);
        body.setText(text);
        button.setText(action);
        button.setEnabled(enabled);
        button.setAlpha(enabled ? 1f : 0.55f);
        if (getVisibility() != VISIBLE) {
            setVisibility(VISIBLE);
            Ui.appear(this);
        }
    }

    void hide() {
        setVisibility(GONE);
    }
}
