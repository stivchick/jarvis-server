package app.jarvis.remote;

import android.app.Activity;
import android.content.ActivityNotFoundException;
import android.content.Intent;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.net.Uri;
import android.util.LruCache;
import android.view.View;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.TextView;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;

/** Карточки результатов поиска (server/AUTONOMY.md): номер, превью, название, канал, длительность, дата и кнопки
 *  «На ПК» и «На телефоне». Все сведения — из ответа сервера; ссылки сами по себе не показываются. */
final class SearchCards {
    interface Actions {
        void openOnPc(String searchId, int number);
        void more();
    }

    private static final int THUMB_BYTES = 512 * 1024;
    private static final LruCache<String, Bitmap> THUMBS = new LruCache<>(24);

    private SearchCards() {
    }

    static View build(final Activity activity, final JSONObject found, final Actions actions) {
        LinearLayout list = Ui.column(activity);
        JSONArray items = found.optJSONArray("items");
        final String searchId = found.optString("search_id");
        boolean video = "youtube".equals(found.optString("kind"));
        for (int i = 0; items != null && i < items.length(); i++) {
            final JSONObject item = items.optJSONObject(i);
            if (item == null) {
                continue;
            }
            LinearLayout card = Ui.card(activity);
            String thumb = item.optString("thumbnail");
            if (video && thumb.startsWith("https://")) {
                ImageView image = new ImageView(activity);
                image.setScaleType(ImageView.ScaleType.CENTER_CROP);
                image.setBackground(Ui.rounded(activity, Palette.SURFACE, 10));
                image.setClipToOutline(true);
                image.setContentDescription("Превью видео " + item.optInt("n"));
                card.addView(image, new LinearLayout.LayoutParams(-1, Ui.dp(activity, 168)));
                load(activity, image, thumb);
            }
            card.addView(Ui.text(activity, item.optInt("n") + ". " + item.optString("title"), 15, Palette.TEXT, true),
                    Ui.spaced(activity, -1, video ? 8 : 0));
            StringBuilder meta = new StringBuilder();
            for (String key : new String[] {"channel", "duration", "published", "views"}) {
                String value = item.optString(key);
                if (!value.isEmpty()) {
                    meta.append(meta.length() > 0 ? " · " : "").append(value);
                }
            }
            if (meta.length() > 0) {
                card.addView(Ui.text(activity, meta, 13, Palette.MUTED, false), Ui.spaced(activity, -1, 4));
            }
            if (!item.optString("description").isEmpty()) {
                card.addView(Ui.text(activity, item.optString("description"), 13, Palette.FAINT, false),
                        Ui.spaced(activity, -1, 4));
            }
            LinearLayout buttons = Ui.row(activity);
            buttons.addView(Ui.pill(activity, "На ПК", true, new View.OnClickListener() {
                public void onClick(View v) {
                    actions.openOnPc(searchId, item.optInt("n"));
                }
            }));
            View gap = new View(activity);
            buttons.addView(gap, new LinearLayout.LayoutParams(Ui.dp(activity, 8), 1));
            buttons.addView(Ui.pill(activity, "На телефоне", false, new View.OnClickListener() {
                public void onClick(View v) {
                    openHere(activity, item.optString("url"));
                }
            }));
            card.addView(buttons, Ui.spaced(activity, -1, 10));
            list.addView(card, Ui.spaced(activity, -1, i == 0 ? 0 : Ui.GAP));
        }
        TextView source = Ui.text(activity, "Источник: " + found.optString("source"), 12, Palette.FAINT, false);
        list.addView(source, Ui.spaced(activity, -1, 8));
        if (found.optBoolean("more")) {
            list.addView(Ui.pill(activity, "Ещё результаты", false, new View.OnClickListener() {
                public void onClick(View v) {
                    actions.more();
                }
            }), Ui.spaced(activity, -2, 8));
        }
        return list;
    }

    /** Действия карточек в голосовых экранах: «На ПК» — POST /api/search/open фоном, итог всплывающей строкой;
     *  «Ещё» — подсказка сказать это голосом. Чат — тот, в котором искали (результаты чужих чатов сервер не откроет). */
    static Actions remote(final Activity activity, final Api api, final String chat, final Runnable more) {
        return new Actions() {
            public void openOnPc(final String searchId, final int number) {
                new Thread() {
                    public void run() {
                        String text;
                        try {
                            Api.Reply reply = api.send("POST", "/api/search/open", new JSONObject().put("chat_id", chat)
                                    .put("search_id", searchId).put("number", number).toString());
                            JSONObject body = new JSONObject(reply.body);
                            text = body.optString("text", body.optString("detail", "Не удалось открыть."));
                        } catch (Exception e) {
                            text = "Нет связи с компьютером.";
                        }
                        final String shown = text;
                        activity.runOnUiThread(new Runnable() {
                            public void run() {
                                android.widget.Toast.makeText(activity, shown, android.widget.Toast.LENGTH_LONG).show();
                            }
                        });
                    }
                }.start();
            }

            public void more() {
                more.run();
            }
        };
    }

    /** Открыть на телефоне: только https (результаты поиска и ответ сервера), обычным Intent без особых прав. */
    static void openHere(Activity activity, String url) {
        if (url == null || !url.startsWith("https://")) {
            return;
        }
        try {
            activity.startActivity(new Intent(Intent.ACTION_VIEW, Uri.parse(url)));
        } catch (ActivityNotFoundException e) {
            android.widget.Toast.makeText(activity, "Нет приложения, чтобы открыть ссылку.",
                    android.widget.Toast.LENGTH_LONG).show();
        }
    }

    private static void load(final Activity activity, final ImageView image, final String url) {
        Bitmap cached = THUMBS.get(url);
        if (cached != null) {
            image.setImageBitmap(cached);
            return;
        }
        new Thread() {
            public void run() {
                HttpURLConnection connection = null;
                try {
                    connection = (HttpURLConnection) new URL(url).openConnection();
                    connection.setConnectTimeout(8000);
                    connection.setReadTimeout(8000);
                    if (connection.getResponseCode() != 200 || connection.getContentLength() > THUMB_BYTES) {
                        return;
                    }
                    InputStream in = connection.getInputStream();
                    final Bitmap bitmap = BitmapFactory.decodeStream(in);
                    in.close();
                    if (bitmap == null) {
                        return;
                    }
                    THUMBS.put(url, bitmap);
                    activity.runOnUiThread(new Runnable() {
                        public void run() {
                            image.setImageBitmap(bitmap);
                        }
                    });
                } catch (Exception ignored) {
                    // без превью карточка остаётся рабочей
                } finally {
                    if (connection != null) {
                        connection.disconnect();
                    }
                }
            }
        }.start();
    }
}
