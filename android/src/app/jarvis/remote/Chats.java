package app.jarvis.remote;

import android.content.SharedPreferences;

import org.json.JSONArray;
import org.json.JSONObject;

import java.util.ArrayList;
import java.util.Collections;
import java.util.Comparator;
import java.util.List;
import java.util.UUID;

/**
 * Какой чат открыт на телефоне. Черновик — новый пустой чат: id придуман здесь, а на компьютере чат появится
 * только с первым сообщением. Пока он черновик, то, что сервер его не знает, не повод переключаться на другой.
 */
final class Chats {
    private Chats() {
    }

    static boolean isDraft(SharedPreferences prefs) {
        return prefs.getBoolean("draft", false);
    }

    /** Открывает новый пустой чат и возвращает его id. */
    static String draft(SharedPreferences prefs) {
        String id = UUID.randomUUID().toString().replace("-", "");
        prefs.edit().putString("session", id).putBoolean("draft", true).apply();
        return id;
    }

    /** Открывает чат, который есть на компьютере. */
    static void open(SharedPreferences prefs, String id) {
        prefs.edit().putString("session", id).putBoolean("draft", false).apply();
    }

    static void saved(SharedPreferences prefs) {
        if (isDraft(prefs)) {
            prefs.edit().putBoolean("draft", false).apply();
        }
    }

    static boolean contains(JSONArray chats, String id) {
        for (int i = 0; chats != null && i < chats.length(); i++) {
            if (chats.optJSONObject(i).optString("id").equals(id)) {
                return true;
            }
        }
        return false;
    }

    /** Все чаты, кроме открытого, свежие сверху. */
    static List<JSONObject> others(JSONArray chats, String current) {
        List<JSONObject> found = new ArrayList<JSONObject>();
        for (int i = 0; chats != null && i < chats.length(); i++) {
            JSONObject chat = chats.optJSONObject(i);
            if (!chat.optString("id").equals(current)) {
                found.add(chat);
            }
        }
        Collections.sort(found, new Comparator<JSONObject>() {
            public int compare(JSONObject a, JSONObject b) {
                return Double.compare(b.optDouble("updated"), a.optDouble("updated"));
            }
        });
        return found;
    }
}
