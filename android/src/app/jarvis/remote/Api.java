package app.jarvis.remote;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.security.MessageDigest;
import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;

/** Запросы к серверу на ПК по API_CONTRACT.md. Без зависимостей от Android. */
public final class Api {
    public static final class Reply {
        public final int status;
        public final String body;

        Reply(int status, String body) {
            this.status = status;
            this.body = body;
        }
    }

    private final String base;
    private final String key;

    public Api(String base, String key) {
        this.base = base.replaceAll("/+$", "");
        this.key = key;
    }

    /** Запись кнопкой в чате (AAC в MP4). */
    public Reply voice(byte[] audio, String sessionId) throws IOException {
        return voice(audio, "voice.m4a", "audio/mp4", sessionId);
    }

    /** Фраза из голосового разговора. */
    public Reply voiceWav(byte[] audio, String sessionId) throws IOException {
        return voice(audio, "voice.wav", "audio/wav", sessionId);
    }

    /** Отрывок перед паузой: закончена ли мысль. Ответ меняет только длину паузы. */
    public Reply voicePause(byte[] wav) throws IOException {
        HttpURLConnection c = open("/api/voice/pause");
        try {
            c.setConnectTimeout(2000);
            c.setReadTimeout(2000);
            c.setRequestMethod("POST");
            c.setDoOutput(true);
            c.setRequestProperty("Content-Type", "audio/wav");
            c.setFixedLengthStreamingMode(wav.length);
            try (OutputStream out = c.getOutputStream()) {
                out.write(wav);
            }
            int status = c.getResponseCode();
            return new Reply(status, text(status < 400 ? c.getInputStream() : c.getErrorStream()));
        } finally {
            c.disconnect();
        }
    }

    private Reply voice(byte[] audio, String name, String type, String sessionId) throws IOException {
        String boundary = "jarvis" + System.nanoTime();
        ByteArrayOutputStream body = new ByteArrayOutputStream();
        body.write(("--" + boundary + "\r\nContent-Disposition: form-data; name=\"session_id\"\r\n\r\n"
                + sessionId + "\r\n--" + boundary
                + "\r\nContent-Disposition: form-data; name=\"audio\"; filename=\"" + name + "\"\r\n"
                + "Content-Type: " + type + "\r\n\r\n").getBytes("UTF-8"));
        body.write(audio);
        body.write(("\r\n--" + boundary + "--\r\n").getBytes("UTF-8"));
        return post("/api/voice", "multipart/form-data; boundary=" + boundary, body.toByteArray());
    }

    /** Запрос с JSON; json == null означает запрос без тела. */
    public Reply send(String method, String path, String json) throws IOException {
        return request(method, path, "application/json", json == null ? null : json.getBytes("UTF-8"));
    }

    /** id выдан сервером и состоит из букв, цифр, - и _. */
    public Reply confirm(String id, boolean approve) throws IOException {
        return send("POST", "/api/confirm", "{\"id\":\"" + safe(id) + "\",\"approve\":" + approve + "}");
    }

    /** Задача: pause, resume или cancel. Решает сервер; при отказе он отвечает 409 с объяснением. */
    public Reply task(String id, String action) throws IOException {
        if (!action.equals("pause") && !action.equals("resume") && !action.equals("cancel")) {
            throw new IOException("Неизвестное действие");
        }
        return send("POST", "/api/tasks/" + safe(id) + "/" + action, null);
    }

    /** Ответ пользователя на вопрос задачи; question — номер вопроса из карточки (0 — прежний сервер, без номера). */
    public Reply taskAnswer(String id, int question, String text) throws IOException {
        try {
            org.json.JSONObject body = new org.json.JSONObject().put("text", text);
            if (question > 0) {
                body.put("question", question); // ответ на прежний вопрос к новому не применится
            }
            return send("POST", "/api/tasks/" + safe(id) + "/input", body.toString());
        } catch (org.json.JSONException e) {
            throw new IOException(e.getMessage());
        }
    }

    /** Подпись записи об адресе: HMAC-SHA256 ключом доступа от "url\nupdated". */
    public static boolean signed(String key, String url, long updated, String signature) {
        try {
            Mac mac = Mac.getInstance("HmacSHA256");
            mac.init(new SecretKeySpec(key.getBytes("UTF-8"), "HmacSHA256"));
            StringBuilder hex = new StringBuilder();
            for (byte b : mac.doFinal((url + "\n" + updated).getBytes("UTF-8"))) {
                hex.append(String.format("%02x", b & 0xff));
            }
            return MessageDigest.isEqual(hex.toString().getBytes("UTF-8"), signature.getBytes("UTF-8"));
        } catch (Exception e) {
            return false;
        }
    }

    /** Читает секретный gist по id. Ключ доступа на GitHub не передаётся. */
    public static Reply gist(String id) throws IOException {
        if (!id.matches("[0-9a-fA-F]{16,64}")) {
            throw new IOException("Некорректный ID gist");
        }
        HttpURLConnection c = (HttpURLConnection) new URL("https://api.github.com/gists/" + id).openConnection();
        try {
            c.setRequestProperty("User-Agent", "jarvis-remote");
            c.setRequestProperty("Accept", "application/vnd.github+json");
            c.setConnectTimeout(15000);
            c.setReadTimeout(20000);
            int status = c.getResponseCode();
            return new Reply(status, text(status < 400 ? c.getInputStream() : c.getErrorStream()));
        } finally {
            c.disconnect();
        }
    }

    /** Пишет файл в out и возвращает null; при ошибке возвращает ответ сервера. */
    public Reply download(String id, OutputStream out) throws IOException {
        HttpURLConnection c = open("/api/files/" + safe(id));
        try {
            int status = c.getResponseCode();
            if (status != 200) {
                return new Reply(status, text(c.getErrorStream()));
            }
            try (InputStream in = c.getInputStream()) {
                copy(in, out);
            }
            return null;
        } finally {
            c.disconnect();
        }
    }

    /** Снимок монитора ПК. Картинка пишется в out, и возвращается null; при ошибке — ответ сервера. */
    public Reply screenshot(int monitor, OutputStream out) throws IOException {
        HttpURLConnection c = open("/api/screen");
        try {
            byte[] body = ("{\"monitor\":" + monitor + "}").getBytes("UTF-8");
            c.setRequestMethod("POST");
            c.setReadTimeout(30000);
            c.setDoOutput(true);
            c.setRequestProperty("Content-Type", "application/json");
            c.setFixedLengthStreamingMode(body.length);
            try (OutputStream request = c.getOutputStream()) {
                request.write(body);
            }
            int status = c.getResponseCode();
            if (status != 200) {
                return new Reply(status, text(status < 400 ? c.getInputStream() : c.getErrorStream()));
            }
            try (InputStream in = c.getInputStream()) {
                copy(in, out);
            }
            return null;
        } finally {
            c.disconnect();
        }
    }

    private static String safe(String id) throws IOException {
        if (!id.matches("[A-Za-z0-9_-]+")) {
            throw new IOException("Некорректный идентификатор");
        }
        return id;
    }

    private HttpURLConnection open(String path) throws IOException {
        HttpURLConnection c = (HttpURLConnection) new URL(base + path).openConnection();
        c.setRequestProperty("X-API-Key", key);
        c.setInstanceFollowRedirects(false); // ключ не должен уйти на чужой адрес
        c.setConnectTimeout(15000);
        c.setReadTimeout(180000);
        return c;
    }

    private Reply post(String path, String type, byte[] body) throws IOException {
        return request("POST", path, type, body);
    }

    private Reply request(String method, String path, String type, byte[] body) throws IOException {
        HttpURLConnection c = open(path);
        try {
            c.setRequestMethod(method);
            if (body != null) {
                c.setDoOutput(true);
                c.setRequestProperty("Content-Type", type);
                c.setFixedLengthStreamingMode(body.length);
                try (OutputStream out = c.getOutputStream()) {
                    out.write(body);
                }
            } else if (method.equals("POST")) {
                c.setDoOutput(true);
                c.setFixedLengthStreamingMode(0);
                c.getOutputStream().close();
            }
            int status = c.getResponseCode();
            return new Reply(status, text(status < 400 ? c.getInputStream() : c.getErrorStream()));
        } finally {
            c.disconnect();
        }
    }

    private static String text(InputStream in) throws IOException {
        if (in == null) {
            return "";
        }
        try (InputStream stream = in) {
            ByteArrayOutputStream out = new ByteArrayOutputStream();
            copy(stream, out);
            return out.toString("UTF-8");
        }
    }

    private static void copy(InputStream in, OutputStream out) throws IOException {
        byte[] buffer = new byte[16384];
        for (int n = in.read(buffer); n >= 0; n = in.read(buffer)) {
            out.write(buffer, 0, n);
        }
    }
}
