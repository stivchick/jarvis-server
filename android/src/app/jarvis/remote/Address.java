package app.jarvis.remote;

import android.content.SharedPreferences;

import org.json.JSONObject;

/** Автообновление адреса туннеля из секретного gist, который заполняет сервер на ПК. */
final class Address {
    private static long lastTry;

    private Address() {
    }

    /** Вызывать не из главного потока. Возвращает пустую строку или текст проблемы. */
    static synchronized String refresh(SharedPreferences prefs, boolean force) {
        String id = prefs.getString("gist", "");
        String key = prefs.getString("key", "");
        long now = System.currentTimeMillis();
        // Без входа GitHub разрешает около 60 запросов в час.
        if (id.isEmpty() || key.isEmpty() || now - lastTry < (force ? 5000 : 90000)) {
            return "";
        }
        lastTry = now;
        try {
            Api.Reply reply = Api.gist(id);
            if (reply.status != 200) {
                return "GitHub не отдал адрес (" + reply.status + "). Проверьте ID gist.";
            }
            JSONObject record = new JSONObject(new JSONObject(reply.body)
                    .getJSONObject("files").getJSONObject("jarvis-server.json").getString("content"));
            String url = record.getString("url");
            long updated = record.getLong("updated");
            if (!url.startsWith("https://") || !Api.signed(key, url, updated, record.getString("signature"))) {
                return "Адрес в gist не прошёл проверку. API Key на телефоне должен совпадать с ПК.";
            }
            if (updated >= prefs.getLong("stamp", 0)) { // старую запись повторно не принимаем
                prefs.edit().putString("url", url).putLong("stamp", updated).apply();
            }
            return "";
        } catch (Exception e) {
            return "Не удалось получить адрес из gist: " + e.getMessage();
        }
    }
}
