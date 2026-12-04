package app.jarvis.remote;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.net.URLEncoder;
import java.util.List;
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
        return voice("/api/voice", audio, name, type, sessionId, "");
    }

    private Reply voice(String path, byte[] audio, String name, String type, String sessionId, String attachments)
            throws IOException {
        String boundary = "jarvis" + System.nanoTime();
        ByteArrayOutputStream body = new ByteArrayOutputStream();
        if (!attachments.isEmpty()) {
            body.write(("--" + boundary + "\r\nContent-Disposition: form-data; name=\"attachments\"\r\n\r\n"
                    + attachments + "\r\n").getBytes("UTF-8"));
        }
        body.write(("--" + boundary + "\r\nContent-Disposition: form-data; name=\"session_id\"\r\n\r\n"
                + sessionId + "\r\n--" + boundary
                + "\r\nContent-Disposition: form-data; name=\"audio\"; filename=\"" + name + "\"\r\n"
                + "Content-Type: " + type + "\r\n\r\n").getBytes("UTF-8"));
        body.write(audio);
        body.write(("\r\n--" + boundary + "--\r\n").getBytes("UTF-8"));
        return post(path, "multipart/form-data; boundary=" + boundary, body.toByteArray());
    }

    // ---------- JARVIS Vision (server/VISION.md) ----------

    /** Изображение черновиком в чат: в Gemini оно уйдёт только вместе с сообщением пользователя. */
    public Reply uploadImage(byte[] data, String mime, String sessionId, String source) throws IOException {
        return request("POST", "/api/vision/attachments?session_id=" + enc(sessionId) + "&source=" + enc(source),
                mime, data);
    }

    /** Сообщение с вложениями: текст — слова пользователя, вложения — их id из uploadImage. */
    public Reply visionChat(String text, String sessionId, List<String> ids) throws IOException {
        try {
            org.json.JSONArray list = new org.json.JSONArray();
            for (String id : ids) {
                list.put(safe(id));
            }
            return send("POST", "/api/vision/chat", new org.json.JSONObject().put("message", text)
                    .put("session_id", sessionId).put("attachments", list).toString());
        } catch (org.json.JSONException e) {
            throw new IOException(e.getMessage());
        }
    }

    /** Голос с вложениями (AAC в MP4): расшифровка — слова пользователя, изображение — данные. */
    public Reply visionVoice(byte[] audio, String sessionId, List<String> ids) throws IOException {
        StringBuilder joined = new StringBuilder();
        for (String id : ids) {
            joined.append(joined.length() == 0 ? "" : ",").append(safe(id));
        }
        return voice("/api/vision/voice", audio, "voice.m4a", "audio/mp4", sessionId, joined.toString());
    }

    /** Картинка вложения своего чата пишется в out, и возвращается null; при ошибке — ответ сервера. */
    public Reply image(String id, String sessionId, OutputStream out) throws IOException {
        HttpURLConnection c = open("/api/vision/attachments/" + safe(id) + "?session_id=" + enc(sessionId));
        try {
            c.setReadTimeout(30000);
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

    public Reply deleteImage(String id, String sessionId) throws IOException {
        return send("DELETE", "/api/vision/attachments/" + safe(id) + "?session_id=" + enc(sessionId), null);
    }

    private static String enc(String value) throws IOException {
        return URLEncoder.encode(value, "UTF-8");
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

    /** Часть файла для отправки на ПК (PUT, сырые байты, первые length из data). */
    public Reply putBytes(String path, byte[] data, int length) throws IOException {
        HttpURLConnection c = open(path);
        try {
            c.setRequestMethod("PUT");
            c.setDoOutput(true);
            c.setRequestProperty("Content-Type", "application/octet-stream");
            c.setFixedLengthStreamingMode(length);
            try (OutputStream out = c.getOutputStream()) {
                out.write(data, 0, length);
            }
            int status = c.getResponseCode();
            return new Reply(status, text(status < 400 ? c.getInputStream() : c.getErrorStream()));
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

    /** Кадр «Управления ПК». tag — прежний ETag: если экран тот же, сервер отвечает 304 без картинки. */
    public static final class Frame {
        public int status;
        public String tag = "";
        public String error = "";
        public byte[] bytes;
    }

    public Frame controlFrame(int monitor, int width, String tag) throws IOException {
        HttpURLConnection c = open("/api/control/frame?monitor=" + monitor + "&width=" + width + "&quality=60");
        try {
            c.setReadTimeout(20000);
            if (!tag.isEmpty()) {
                c.setRequestProperty("If-None-Match", "\"" + tag + "\"");
            }
            Frame frame = new Frame();
            frame.status = c.getResponseCode();
            String etag = c.getHeaderField("ETag");
            frame.tag = etag == null ? "" : etag.replace("\"", "");
            if (frame.status == 200) {
                ByteArrayOutputStream out = new ByteArrayOutputStream();
                try (InputStream in = c.getInputStream()) {
                    copy(in, out);
                }
                frame.bytes = out.toByteArray();
            } else if (frame.status != 304) {
                frame.error = text(frame.status < 400 ? c.getInputStream() : c.getErrorStream());
            }
            return frame;
        } finally {
            c.disconnect();
        }
    }

    /** Кнопки «Управления ПК»: pause, resume, stop, takeover (управляю сам), release (вернуть Jarvis). */
    public Reply control(String action) throws IOException {
        if (!action.matches("pause|resume|stop|takeover|release")) {
            throw new IOException("Неизвестное действие");
        }
        return send("POST", "/api/control/" + action, null);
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
