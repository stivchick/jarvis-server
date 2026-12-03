package app.jarvis.remote;

import android.app.Activity;
import android.graphics.Bitmap;
import android.graphics.drawable.InsetDrawable;
import android.view.Gravity;
import android.view.View;
import android.widget.FrameLayout;
import android.widget.HorizontalScrollView;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.TextView;

import org.json.JSONObject;

import java.util.ArrayList;
import java.util.List;

/**
 * Вложения поля ввода чата (JARVIS Vision): миниатюры над полем, загрузка черновиком на ПК, «убрать» и «повторить».
 * Изображение уходит в Gemini только вместе с сообщением, которое отправил сам пользователь; черновик живёт на ПК
 * 30 минут. Байты держатся в памяти лишь до загрузки (для «Повторить»), на диск телефона не пишутся.
 */
final class Attachments {
    static final int MAX = 4;
    static final int UPLOADING = 0, READY = 1, FAILED = 2;

    interface Host {
        Api api();

        String session();

        void problem(String text);
    }

    static final class Item {
        String id = "";
        byte[] data;
        String mime;
        final String source;
        Bitmap thumb;
        int state = UPLOADING;
        String error = "";

        Item(byte[] data, String mime, String source, Bitmap thumb) {
            this.data = data;
            this.mime = mime;
            this.source = source;
            this.thumb = thumb;
        }
    }

    private final Activity activity;
    private final Host host;
    private final List<Item> items = new ArrayList<Item>();
    private final LinearLayout strip;
    private final HorizontalScrollView view;
    private int generation; // смена чата: поздние ответы загрузки относятся к прежнему чату

    Attachments(Activity activity, Host host) {
        this.activity = activity;
        this.host = host;
        strip = Ui.row(activity);
        strip.setPadding(dp(16), dp(10), dp(16), 0);
        view = new HorizontalScrollView(activity);
        view.setHorizontalScrollBarEnabled(false);
        view.addView(strip);
        view.setVisibility(View.GONE);
    }

    View view() {
        return view;
    }

    int left() {
        return MAX - items.size();
    }

    boolean isEmpty() {
        return items.isEmpty();
    }

    /** Готовое к отправке; пока что-то грузится или с ошибкой — причина вместо списка. */
    String problem() {
        for (Item item : items) {
            if (item.state == UPLOADING) {
                return "Дождитесь загрузки изображения.";
            }
            if (item.state == FAILED) {
                return "Одно из изображений не загрузилось: повторите или уберите его.";
            }
        }
        return "";
    }

    List<String> ids() {
        List<String> ids = new ArrayList<String>();
        for (Item item : items) {
            ids.add(item.id);
        }
        return ids;
    }

    /** Ушли с сообщением: на ПК их держит чат, поле ввода пустеет. */
    void sent() {
        items.clear();
        draw();
    }

    /** Другой чат: черновики прежнего удаляются с ПК. */
    void clear() {
        generation++;
        final List<String> ids = ids();
        final String session = host.session();
        items.clear();
        draw();
        if (ids.isEmpty()) {
            return;
        }
        final Api api = host.api();
        new Thread() {
            public void run() {
                for (String id : ids) {
                    try {
                        if (!id.isEmpty()) {
                            api.deleteImage(id, session);
                        }
                    } catch (Exception ignored) {
                        // черновик всё равно удалится по сроку
                    }
                }
            }
        }.start();
    }

    /** Байты изображения (уже прочитанные не в главном потоке): подготовка и загрузка — в фоне. */
    void add(final byte[] raw, final String source) {
        if (items.size() >= MAX) {
            host.problem("К одному сообщению — не больше " + MAX + " изображений.");
            return;
        }
        final int turn = generation;
        new Thread() {
            public void run() {
                try {
                    final Pictures.Prepared prepared = Pictures.prepare(raw);
                    final Bitmap thumb = Pictures.thumb(prepared.data, dp(160));
                    activity.runOnUiThread(new Runnable() {
                        public void run() {
                            if (turn != generation || activity.isDestroyed()) {
                                return;
                            }
                            if (items.size() >= MAX) {
                                host.problem("К одному сообщению — не больше " + MAX + " изображений.");
                                return;
                            }
                            Item item = new Item(prepared.data, prepared.mime, source, thumb);
                            items.add(item);
                            upload(item);
                        }
                    });
                } catch (final Exception e) {
                    activity.runOnUiThread(new Runnable() {
                        public void run() {
                            host.problem(e.getMessage());
                        }
                    });
                }
            }
        }.start();
    }

    private void upload(final Item item) {
        item.state = UPLOADING;
        item.error = "";
        draw();
        final Api api = host.api();
        final String session = host.session();
        final int turn = generation;
        new Thread() {
            public void run() {
                String id = "";
                String problem = "";
                try {
                    Api.Reply reply = api.uploadImage(item.data, item.mime, session, item.source);
                    JSONObject data = reply.body.startsWith("{") ? new JSONObject(reply.body) : new JSONObject();
                    if (reply.status == 200) {
                        id = data.optString("id");
                    } else if (reply.status == 404 || reply.status == 405) {
                        problem = "Ассистент на компьютере старой версии: изображения он не принимает.";
                    } else {
                        problem = data.optString("detail", "Ошибка сервера " + reply.status + ".");
                    }
                } catch (Exception e) {
                    problem = "Нет связи с компьютером: изображение не загрузилось.";
                }
                final String done = id;
                final String failed = problem;
                activity.runOnUiThread(new Runnable() {
                    public void run() {
                        if (turn != generation || !items.contains(item)) {
                            if (!done.isEmpty()) { // убрали, пока грузилось
                                forget(api, done, session);
                            }
                            return;
                        }
                        if (failed.isEmpty()) {
                            item.id = done;
                            item.state = READY;
                            item.data = null; // загружено: держать байты больше незачем
                        } else {
                            item.state = FAILED;
                            item.error = failed;
                            host.problem(failed);
                        }
                        draw();
                    }
                });
            }
        }.start();
    }

    private void remove(Item item) {
        items.remove(item);
        if (!item.id.isEmpty()) {
            forget(host.api(), item.id, host.session());
        }
        draw();
    }

    private static void forget(final Api api, final String id, final String session) {
        new Thread() {
            public void run() {
                try {
                    api.deleteImage(id, session);
                } catch (Exception ignored) {
                    // удалится по сроку черновика
                }
            }
        }.start();
    }

    private void draw() {
        strip.removeAllViews();
        view.setVisibility(items.isEmpty() ? View.GONE : View.VISIBLE);
        for (int i = 0; i < items.size(); i++) {
            strip.addView(card(items.get(i), i + 1), new LinearLayout.LayoutParams(dp(104), -2));
        }
    }

    private View card(final Item item, int number) {
        LinearLayout box = Ui.column(activity);
        box.setPadding(0, 0, dp(8), 0);
        FrameLayout frame = new FrameLayout(activity);
        ImageView picture = new ImageView(activity);
        picture.setScaleType(ImageView.ScaleType.CENTER_CROP);
        picture.setImageBitmap(item.thumb);
        picture.setBackground(Ui.outlined(activity, Palette.SURFACE,
                item.state == FAILED ? Palette.DANGER : Palette.LINE, 1));
        picture.setClipToOutline(true);
        picture.setAlpha(item.state == READY ? 1f : 0.5f);
        picture.setContentDescription("Вложение " + number);
        FrameLayout.LayoutParams place = new FrameLayout.LayoutParams(dp(84), dp(68));
        place.gravity = Gravity.BOTTOM | Gravity.START;
        frame.addView(picture, place);
        // Кружок 22 dp на углу картинки, зона нажатия — полные 44 dp.
        ImageView remove = new ImageView(activity);
        remove.setImageDrawable(new Icons(Icons.CLOSE, Palette.TEXT));
        remove.setBackground(new InsetDrawable(Ui.oval(Palette.SURFACE_2), dp(11)));
        remove.setPadding(dp(16), dp(16), dp(16), dp(16));
        remove.setContentDescription("Убрать вложение " + number);
        remove.setOnClickListener(new View.OnClickListener() {
            public void onClick(View v) {
                remove(item);
            }
        });
        FrameLayout.LayoutParams corner = new FrameLayout.LayoutParams(dp(Ui.ICON), dp(Ui.ICON));
        corner.gravity = Gravity.TOP | Gravity.END;
        frame.addView(remove, corner);
        box.addView(frame, new LinearLayout.LayoutParams(dp(102), dp(84)));
        String note = item.state == UPLOADING ? "Загрузка…" : item.state == FAILED ? "Ошибка" : "Готово";
        TextView label = Ui.text(activity, note, 12, item.state == FAILED ? Palette.DANGER_TEXT : Palette.FAINT, false);
        label.setSingleLine(true);
        box.addView(label);
        if (item.state == FAILED && item.data != null) {
            TextView again = Ui.text(activity, "Повторить", 12, Palette.ACCENT, true);
            again.setMinHeight(dp(Ui.ICON));
            again.setGravity(Gravity.CENTER_VERTICAL);
            again.setOnClickListener(new View.OnClickListener() {
                public void onClick(View v) {
                    upload(item);
                }
            });
            box.addView(again);
        }
        return box;
    }

    private int dp(int value) {
        return Ui.dp(activity, value);
    }
}
