package app.jarvis.remote;

import android.app.AlarmManager;
import android.app.Notification;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.os.Handler;
import android.os.Looper;
import android.speech.tts.TextToSpeech;
import android.speech.tts.UtteranceProgressListener;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.util.Locale;

/** Напоминания на телефоне: будильники на будущее, уведомление и голос при срабатывании. */
public class Reminders extends BroadcastReceiver {
    private static final int IMMUTABLE = 0x04000000; // PendingIntent.FLAG_IMMUTABLE
    private static final String CHANNEL = "reminders";
    private static boolean armed; // после остановки или обновления приложения будильники надо ставить заново
    private static Runnable speaking; // обрывает напоминание, которое звучит прямо сейчас

    /** Заменяет прежние будильники на список с сервера. */
    static void schedule(Context context, JSONArray upcoming) {
        SharedPreferences prefs = prefs(context);
        String next = upcoming == null ? "[]" : upcoming.toString();
        if (armed && next.equals(prefs.getString("alarms", "[]"))) {
            return;
        }
        AlarmManager alarms = (AlarmManager) context.getSystemService(Context.ALARM_SERVICE);
        try {
            JSONArray old = new JSONArray(prefs.getString("alarms", "[]"));
            for (int i = 0; i < old.length(); i++) {
                alarms.cancel(pending(context, old.getJSONObject(i)));
            }
        } catch (JSONException ignored) {
            // повреждённый список просто перезаписываем
        }
        prefs.edit().putString("alarms", next).apply();
        set(context, next);
        armed = true;
    }

    private static void set(Context context, String list) {
        AlarmManager alarms = (AlarmManager) context.getSystemService(Context.ALARM_SERVICE);
        try {
            JSONArray items = new JSONArray(list);
            for (int i = 0; i < items.length(); i++) {
                JSONObject item = items.getJSONObject(i);
                long at = (long) (item.getDouble("at") * 1000);
                try {
                    alarms.setExactAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, at, pending(context, item));
                } catch (SecurityException e) {
                    alarms.setAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, at, pending(context, item));
                }
            }
        } catch (JSONException ignored) {
            // нечего ставить
        }
    }

    private static PendingIntent pending(Context context, JSONObject item) {
        Intent intent = new Intent(context, Reminders.class);
        intent.putExtra("id", item.optInt("id"));
        intent.putExtra("at", (long) item.optDouble("at"));
        intent.putExtra("text", item.optString("text"));
        return PendingIntent.getBroadcast(context, item.optInt("id"), intent,
                PendingIntent.FLAG_UPDATE_CURRENT | IMMUTABLE);
    }

    /** true только в первый раз: приложение и будильник не должны озвучить одно и то же дважды. */
    static synchronized boolean claim(Context context, int id, long at) {
        SharedPreferences prefs = prefs(context);
        String mark = "," + id + "@" + at + ",";
        String seen = prefs.getString("spoken", ",");
        if (seen.contains(mark)) {
            return false;
        }
        seen = seen + mark.substring(1);
        if (seen.length() > 1000) {
            seen = seen.substring(seen.indexOf(',', seen.length() - 800));
        }
        prefs.edit().putString("spoken", seen).apply();
        return true;
    }

    /** Уведомления о сработавших триггерах: каждое один раз. Голосом их говорит компьютер. Возвращает новые тексты. */
    static String alerts(Context context, JSONArray list) {
        if (list == null) { // сервер прежней версии
            return "";
        }
        SharedPreferences prefs = prefs(context);
        long seen = prefs.getLong("alertSeen", -1);
        long newest = Math.max(seen, 0);
        StringBuilder fresh = new StringBuilder();
        for (int i = 0; i < list.length(); i++) {
            JSONObject item = list.optJSONObject(i);
            long id = item == null ? 0 : item.optLong("id");
            if (seen >= 0 && id > seen) { // при первом запуске прежнее не показываем
                // Номера триггеров отрицательные: с номерами напоминаний не совпадут.
                notify(context, -1 - (int) (id % 1000000), "Триггер", item.optString("text"));
                fresh.append(fresh.length() == 0 ? "" : "\n").append(item.optString("text"));
            }
            newest = Math.max(newest, id);
        }
        if (newest != seen) {
            prefs.edit().putLong("alertSeen", newest).apply();
        }
        return fresh.toString();
    }

    static void notify(Context context, int id, String text) {
        notify(context, id, "Напоминание", text);
    }

    private static void notify(Context context, int id, String title, String text) {
        NotificationManager manager = (NotificationManager) context.getSystemService(Context.NOTIFICATION_SERVICE);
        Notification.Builder builder = new Notification.Builder(context)
                .setSmallIcon(android.R.drawable.ic_popup_reminder)
                .setContentTitle(title)
                .setContentText(text)
                .setStyle(new Notification.BigTextStyle().bigText(text))
                .setAutoCancel(true)
                .setContentIntent(PendingIntent.getActivity(context, 0,
                        new Intent(context, MainActivity.class), IMMUTABLE));
        try { // каналы появились в Android 8, а сборка идёт со старым android.jar
            Class<?> type = Class.forName("android.app.NotificationChannel");
            Object channel = type.getConstructor(String.class, CharSequence.class, int.class)
                    .newInstance(CHANNEL, "Напоминания", 4);
            NotificationManager.class.getMethod("createNotificationChannel", type).invoke(manager, channel);
            Notification.Builder.class.getMethod("setChannelId", String.class).invoke(builder, CHANNEL);
        } catch (Exception ignored) {
            // без канала уведомление не покажется, но голос всё равно прозвучит
        }
        manager.notify(id, builder.build());
    }

    private static SharedPreferences prefs(Context context) {
        return context.getSharedPreferences("settings", Context.MODE_PRIVATE);
    }

    /** Скорость речи задаётся на ПК (TTS_RATE) и запоминается на случай, когда связи нет. */
    static float rate(Context context) {
        return prefs(context).getFloat("ttsRate", 1.4f);
    }

    /** «Стоп озвучка» для напоминания, которое говорит будильник. Вызывается из главного потока. */
    static void silence() {
        if (speaking != null) {
            speaking.run();
        }
    }

    @Override
    public void onReceive(Context context, Intent intent) {
        if (Intent.ACTION_BOOT_COMPLETED.equals(intent.getAction())
                || Intent.ACTION_MY_PACKAGE_REPLACED.equals(intent.getAction())) {
            set(context, prefs(context).getString("alarms", "[]")); // перезагрузка и обновление стирают будильники
            return;
        }
        int id = intent.getIntExtra("id", 0);
        String text = intent.getStringExtra("text");
        if (text == null || !claim(context, id, intent.getLongExtra("at", 0))) {
            return;
        }
        notify(context, id, text);
        if (VoiceActivity.open) { // идёт разговор: микрофон принял бы напоминание за слова пользователя
            return;
        }
        speak(context.getApplicationContext(), "Напоминание. " + text, goAsync());
    }

    private static void speak(final Context app, final String words, final PendingResult result) {
        final TextToSpeech[] tts = new TextToSpeech[1];
        final boolean[] done = new boolean[1];
        final Handler main = new Handler(Looper.getMainLooper());
        final Runnable finish = new Runnable() {
            public void run() {
                if (!done[0]) {
                    done[0] = true;
                    if (speaking == this) {
                        speaking = null;
                    }
                    tts[0].stop();
                    tts[0].shutdown();
                    result.finish();
                }
            }
        };
        speaking = finish;
        tts[0] = new TextToSpeech(app, new TextToSpeech.OnInitListener() {
            public void onInit(int status) {
                if (status != TextToSpeech.SUCCESS || done[0]) { // «стоп» мог прийти раньше голоса
                    main.post(finish);
                    return;
                }
                tts[0].setLanguage(new Locale("ru", "RU"));
                tts[0].setSpeechRate(rate(app));
                tts[0].setOnUtteranceProgressListener(new UtteranceProgressListener() {
                    public void onStart(String utterance) {
                    }

                    public void onDone(String utterance) {
                        main.post(finish);
                    }

                    public void onError(String utterance) {
                        main.post(finish);
                    }
                });
                tts[0].speak(words, TextToSpeech.QUEUE_ADD, null, "reminder");
            }
        });
        main.postDelayed(finish, 9500); // системе нужно, чтобы приёмник завершился вовремя
    }
}
