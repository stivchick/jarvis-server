package app.jarvis.remote;

import android.app.job.JobParameters;
import android.app.job.JobService;
import android.content.Context;

/**
 * Фоновая проверка уведомлений автоматизаций (Inbox.schedule). Без постоянного сервиса и частого опроса: Android
 * запускает её сам, примерно раз в 15 минут при наличии сети, а в режиме Doze и после принудительной остановки
 * приложения — реже или до следующего открытия. Мгновенной доставки она не обещает.
 */
public class SyncJob extends JobService {
    @Override
    public boolean onStartJob(final JobParameters params) {
        new Thread() {
            public void run() {
                try {
                    Inbox.fetch(getApplicationContext(), getSharedPreferences("settings", Context.MODE_PRIVATE));
                } finally {
                    jobFinished(params, false);
                }
            }
        }.start();
        return true;
    }

    @Override
    public boolean onStopJob(JobParameters params) {
        return false; // следующая проверка придёт по расписанию
    }
}
