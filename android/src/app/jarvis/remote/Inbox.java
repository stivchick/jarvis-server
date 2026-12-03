package app.jarvis.remote;

import android.app.Notification;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.job.JobInfo;
import android.app.job.JobScheduler;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;

import org.json.JSONArray;
import org.json.JSONObject;

/**
 * Уведомления автоматизаций на телефоне. Источник — устойчивый журнал сервера (/api/notifications): курсор «до какого
 * номера показано» хранится здесь, поэтому пропущенное (телефон был без сети, сменился адрес туннеля) догоняется при
 * следующей связи, а одно и то же не показывается дважды. Забирают их обычный опрос открытого приложения и редкая фоновая
 * проверка (SyncJob, JobScheduler: не чаще раза в 15 минут, Android может откладывать её дольше). Push (FCM) не подключён.
 *
 * По умолчанию текст нейтральный («Джарвис завершил задачу»): подробности — в приложении. На заблокированном экране —
 * всегда нейтральный вид. Ключ доступа в уведомления и переходы не попадает: переход — явный, на свой экран.
 */
final class Inbox {
    static final String OPEN = "open";            // extra перехода: «inbox»
    private static final int IMMUTABLE = 0x04000000; // PendingIntent.FLAG_IMMUTABLE
    private static final String CHANNEL = "automations";
    private static final String QUIET = "automations_quiet";
    private static final int JOB = 41;
    private static final long PERIOD_MS = 15 * 60 * 1000L;
    private static final Object LOCK = new Object();

    private Inbox() {
    }

    static boolean enabled(SharedPreferences prefs) {
        return prefs.getBoolean("autoNotify", true);
    }

    static boolean details(SharedPreferences prefs) {
        return prefs.getBoolean("autoDetails", false);
    }

    static boolean background(SharedPreferences prefs) {
        return prefs.getBoolean("autoBackground", true);
    }

    /** Новое на сервере (latest больше показанного) — забрать и показать. Из любого потока, кроме главного. */
    static void fetch(Context context, SharedPreferences prefs) {
        String key = prefs.getString("key", "");
        if (key.isEmpty()) {
            return;
        }
        synchronized (LOCK) { // приложение и фоновая проверка не покажут одно и то же дважды
            long seen = prefs.getLong("notifSeen", -1);
            Api api = new Api(prefs.getString("url", ""), key);
            try {
                Api.Reply reply = api.send("GET", "/api/notifications?limit=20" + (seen > 0 ? "&after=" + seen : ""),
                        null);
                if (reply.status != 200) {
                    if (reply.status != 401) {
                        Address.refresh(prefs, false); // адрес туннеля мог смениться
                    }
                    return;
                }
                JSONObject data = new JSONObject(reply.body);
                long latest = data.optLong("latest");
                if (seen < 0) { // первый запуск: прежнее не показываем
                    prefs.edit().putLong("notifSeen", latest).apply();
                    return;
                }
                JSONArray items = data.optJSONArray("items");
                long newest = seen;
                boolean quiet = data.optBoolean("quiet");
                for (int i = 0; items != null && i < items.length(); i++) {
                    JSONObject item = items.optJSONObject(i);
                    long id = item.optLong("id");
                    if (id <= seen) {
                        continue;
                    }
                    // Подтверждение, пришедшее на телефон поздно, уже не действует: системное уведомление не зовёт
                    // «подтвердить» то, что подтвердить нельзя (в разделе «Уведомления» оно видно с пометкой).
                    if (enabled(prefs) && !item.optBoolean("stale")) {
                        post(context, item, details(prefs), quiet);
                    }
                    newest = Math.max(newest, id);
                }
                if (newest != seen) {
                    prefs.edit().putLong("notifSeen", newest).commit();
                }
            } catch (Exception e) {
                Address.refresh(prefs, false);
            }
        }
    }

    /** Нейтральные слова по категории: без названия и итога. */
    static String neutral(String category) {
        switch (category) {
            case "result":
                return "Джарвис завершил задачу";
            case "change":
                return "Джарвис заметил изменение";
            case "confirm":
                return "Джарвису нужно ваше подтверждение";
            case "input":
                return "Джарвис ждёт ответа";
            case "error":
                return "Автоматизация не смогла выполниться";
            case "missed":
                return "Запуск автоматизации пропущен";
            case "suggestion":
                return "У Джарвиса есть предложение";
            default:
                return "Новое уведомление Джарвиса";
        }
    }

    static void post(Context context, JSONObject item, boolean details, boolean quiet) {
        NotificationManager manager = (NotificationManager) context.getSystemService(Context.NOTIFICATION_SERVICE);
        if (manager == null) {
            return;
        }
        String channel = quiet ? QUIET : CHANNEL;
        String title = "J.a.r.v.i.s.";
        String safe = neutral(item.optString("category"));
        String text = details && !item.optString("title").isEmpty() ? item.optString("title") : safe;
        Intent open = new Intent(context, MainActivity.class).putExtra(OPEN, "inbox")
                .addFlags(Intent.FLAG_ACTIVITY_CLEAR_TOP | Intent.FLAG_ACTIVITY_SINGLE_TOP);
        PendingIntent tap = PendingIntent.getActivity(context, 1, open, PendingIntent.FLAG_UPDATE_CURRENT | IMMUTABLE);
        Notification.Builder lock = builder(context, channel).setContentTitle(title).setContentText(safe)
                .setContentIntent(tap);
        Notification.Builder builder = builder(context, channel).setContentTitle(title).setContentText(text)
                .setContentIntent(tap).setAutoCancel(true).setVisibility(Notification.VISIBILITY_PRIVATE)
                .setPublicVersion(lock.build());
        if (details && !item.optString("text").isEmpty()) {
            builder.setStyle(new Notification.BigTextStyle().bigText(text + "\n" + item.optString("text")));
        }
        if (quiet) {
            builder.setPriority(Notification.PRIORITY_LOW);
        }
        manager.notify(300000 + (int) (item.optLong("id") % 100000), builder.build()); // повтор того же — замена
    }

    private static Notification.Builder builder(Context context, String channel) {
        Notification.Builder builder = new Notification.Builder(context).setSmallIcon(android.R.drawable.ic_popup_reminder)
                .setOnlyAlertOnce(true);
        NotificationManager manager = (NotificationManager) context.getSystemService(Context.NOTIFICATION_SERVICE);
        try { // каналы появились в Android 8, а сборка идёт со старым android.jar
            Class<?> type = Class.forName("android.app.NotificationChannel");
            boolean quiet = QUIET.equals(channel);
            Object made = type.getConstructor(String.class, CharSequence.class, int.class)
                    .newInstance(channel, quiet ? "Автоматизации (тихие часы)" : "Автоматизации", quiet ? 2 : 3);
            NotificationManager.class.getMethod("createNotificationChannel", type).invoke(manager, made);
            Notification.Builder.class.getMethod("setChannelId", String.class).invoke(builder, channel);
        } catch (Exception ignored) {
            // без канала уведомление на новых Android не покажется, а в приложении оно всё равно есть
        }
        return builder;
    }

    /** Редкая фоновая проверка: только при сети, не чаще раза в 15 минут, переживает перезагрузку. */
    static void schedule(Context context, SharedPreferences prefs) {
        JobScheduler jobs = (JobScheduler) context.getSystemService(Context.JOB_SCHEDULER_SERVICE);
        if (jobs == null) {
            return;
        }
        // Вызывается из onCreate: отказ системы (права, лимит заданий) не должен ронять запуск приложения —
        // без фоновой проверки уведомления всё равно приходят, пока приложение открыто.
        try {
            if (!background(prefs) || !enabled(prefs) || prefs.getString("key", "").isEmpty()) {
                jobs.cancel(JOB);
                return;
            }
            for (JobInfo job : jobs.getAllPendingJobs()) {
                if (job.getId() == JOB) {
                    return; // уже стоит
                }
            }
            jobs.schedule(new JobInfo.Builder(JOB, new ComponentName(context, SyncJob.class))
                    .setPeriodic(PERIOD_MS).setRequiredNetworkType(JobInfo.NETWORK_TYPE_ANY).setPersisted(true)
                    .build());
        } catch (RuntimeException e) {
            android.util.Log.w("Inbox", "фоновая проверка не поставлена", e);
        }
    }
}
