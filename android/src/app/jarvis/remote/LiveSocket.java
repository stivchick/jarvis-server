package app.jarvis.remote;

import java.io.ByteArrayOutputStream;
import java.io.DataInputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.InetSocketAddress;
import java.net.Socket;
import java.net.URI;
import java.nio.charset.Charset;
import java.security.MessageDigest;
import java.security.SecureRandom;

import javax.net.ssl.HttpsURLConnection;
import javax.net.ssl.SSLSocket;
import javax.net.ssl.SSLSocketFactory;

/** Минимальный клиент WebSocket (RFC 6455) для JARVIS Live: без библиотек. Кадры клиента маскируются, кадры
 *  сервера — до MAX_FRAME байт. Ключ доступа сюда не попадает: вход — одноразовый билет в адресе. */
final class LiveSocket {
    interface Listener {
        void onText(String text);
        void onBinary(byte[] data);
        void onClosed(String why);
    }

    static final int MAX_FRAME = 1 << 20;
    private static final Charset UTF8 = Charset.forName("UTF-8");
    private static final String GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11";
    private final SecureRandom random = new SecureRandom();
    private final Object sendLock = new Object();
    private Socket socket;
    private OutputStream out;
    private volatile boolean closed;

    /** Адрес сервера (http/https) → ws/wss. Возвращает после рукопожатия; чтение — в своём потоке. */
    void connect(String base, String pathAndQuery, final Listener listener) throws IOException {
        URI uri = URI.create(base.replaceAll("/+$", "") + pathAndQuery);
        boolean tls = "https".equalsIgnoreCase(uri.getScheme());
        int port = uri.getPort() > 0 ? uri.getPort() : tls ? 443 : 80;
        String host = uri.getHost();
        if (host == null) throw new IOException("Неверный адрес сервера");
        Socket plain = new Socket();
        plain.connect(new InetSocketAddress(host, port), 15000);
        if (tls) {
            SSLSocket ssl = (SSLSocket) ((SSLSocketFactory) SSLSocketFactory.getDefault())
                    .createSocket(plain, host, port, true);
            ssl.startHandshake();
            if (!HttpsURLConnection.getDefaultHostnameVerifier().verify(host, ssl.getSession())) {
                ssl.close();
                throw new IOException("Сертификат сервера не подходит к адресу");
            }
            socket = ssl;
        } else {
            socket = plain;
        }
        socket.setSoTimeout(15000);
        out = socket.getOutputStream();
        byte[] nonce = new byte[16];
        random.nextBytes(nonce);
        String key = android.util.Base64.encodeToString(nonce, android.util.Base64.NO_WRAP);
        String path = uri.getRawPath() + (uri.getRawQuery() == null ? "" : "?" + uri.getRawQuery());
        String request = "GET " + path + " HTTP/1.1\r\nHost: " + host + (uri.getPort() > 0 ? ":" + port : "")
                + "\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: " + key
                + "\r\nSec-WebSocket-Version: 13\r\n\r\n";
        out.write(request.getBytes(UTF8));
        out.flush();
        final DataInputStream in = new DataInputStream(socket.getInputStream());
        String status = line(in);
        String accept = "";
        for (String header = line(in); !header.isEmpty(); header = line(in)) {
            int colon = header.indexOf(':');
            if (colon > 0 && header.substring(0, colon).trim().equalsIgnoreCase("Sec-WebSocket-Accept")) {
                accept = header.substring(colon + 1).trim();
            }
        }
        if (!status.contains(" 101 ") || !accept.equals(expected(key))) {
            close();
            throw new IOException(status.contains(" 403") || status.contains(" 401")
                    ? "Сервер не принял подключение Live" : "Сервер не поддерживает Live");
        }
        socket.setSoTimeout(0); // дальше — ждём сколько угодно; тишину закрывает сервер
        new Thread(new Runnable() {
            public void run() {
                String why = "Соединение закрыто.";
                try {
                    read(in, listener);
                } catch (IOException e) {
                    if (!closed) why = "Связь с сервером потеряна.";
                }
                close();
                listener.onClosed(why);
            }
        }, "live-socket").start();
    }

    static String expected(String key) {
        try {
            byte[] sha = MessageDigest.getInstance("SHA-1").digest((key + GUID).getBytes(UTF8));
            return android.util.Base64.encodeToString(sha, android.util.Base64.NO_WRAP);
        } catch (Exception e) {
            return "";
        }
    }

    private static String line(InputStream in) throws IOException {
        StringBuilder b = new StringBuilder();
        for (int c = in.read(); c != '\n'; c = in.read()) {
            if (c < 0) throw new IOException("Сервер закрыл соединение");
            if (c != '\r') b.append((char) c);
            if (b.length() > 8192) throw new IOException("Слишком длинный заголовок");
        }
        return b.toString();
    }

    private void read(DataInputStream in, Listener listener) throws IOException {
        ByteArrayOutputStream parts = new ByteArrayOutputStream();
        int kind = 0;
        while (!closed) {
            int first = in.readUnsignedByte();
            int second = in.readUnsignedByte();
            long length = second & 0x7F;
            if (length == 126) length = in.readUnsignedShort();
            else if (length == 127) length = in.readLong();
            if (length < 0 || length > MAX_FRAME || (second & 0x80) != 0) throw new IOException("Неверный кадр");
            byte[] data = new byte[(int) length];
            in.readFully(data);
            int opcode = first & 0x0F;
            if (opcode == 8) return;
            if (opcode == 9) {
                send(10, data);
                continue;
            }
            if (opcode == 10) continue;
            if (opcode != 0) kind = opcode;
            parts.write(data);
            if (parts.size() > MAX_FRAME) throw new IOException("Слишком большое сообщение");
            if ((first & 0x80) == 0) continue;
            byte[] whole = parts.toByteArray();
            parts.reset();
            if (kind == 1) listener.onText(new String(whole, UTF8));
            else if (kind == 2) listener.onBinary(whole);
        }
    }

    void sendText(String text) throws IOException {
        send(1, text.getBytes(UTF8));
    }

    void sendBinary(byte[] data, int length) throws IOException {
        byte[] exact = new byte[length];
        System.arraycopy(data, 0, exact, 0, length);
        send(2, exact);
    }

    private void send(int opcode, byte[] data) throws IOException {
        synchronized (sendLock) {
            if (closed || out == null) throw new IOException("Соединение закрыто");
            ByteArrayOutputStream frame = new ByteArrayOutputStream(data.length + 14);
            frame.write(0x80 | opcode);
            if (data.length < 126) {
                frame.write(0x80 | data.length);
            } else if (data.length < 65536) {
                frame.write(0x80 | 126);
                frame.write(data.length >> 8);
                frame.write(data.length & 0xFF);
            } else {
                frame.write(0x80 | 127);
                for (int shift = 56; shift >= 0; shift -= 8) frame.write((int) ((long) data.length >> shift) & 0xFF);
            }
            byte[] mask = new byte[4];
            random.nextBytes(mask);
            frame.write(mask, 0, 4);
            for (int i = 0; i < data.length; i++) frame.write(data[i] ^ mask[i & 3]);
            out.write(frame.toByteArray());
            out.flush();
        }
    }

    boolean isOpen() {
        return !closed && socket != null;
    }

    void close() {
        if (closed) return;
        try {
            send(8, new byte[0]);
        } catch (IOException ignored) {
            // соединение уже оборвано
        }
        closed = true;
        try {
            if (socket != null) socket.close();
        } catch (IOException ignored) {
            // закрываем в любом случае
        }
    }
}
