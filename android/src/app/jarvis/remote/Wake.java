package app.jarvis.remote;

import android.content.SharedPreferences;

import org.json.JSONArray;

import java.net.DatagramPacket;
import java.net.DatagramSocket;
import java.net.InetAddress;
import java.net.InterfaceAddress;
import java.net.NetworkInterface;
import java.util.Collections;
import java.util.LinkedHashSet;
import java.util.Set;

/** Wake-on-LAN: «волшебный пакет» в домашнюю сеть и, если задан, на внешний адрес роутера. */
final class Wake {
    private Wake() {
    }

    /** Запоминает MAC компьютера, пока он на связи: у выключенного его не спросить. */
    static void remember(SharedPreferences prefs, JSONArray targets) {
        if (targets != null && targets.length() > 0 && !targets.toString().equals(prefs.getString("wake", ""))) {
            prefs.edit().putString("wake", targets.toString()).apply();
        }
    }

    /** Вызывать не из главного потока. Возвращает пустую строку или текст проблемы. */
    static String send(SharedPreferences prefs) {
        int sent = 0;
        String failure = "";
        try {
            JSONArray targets = new JSONArray(prefs.getString("wake", "[]"));
            if (targets.length() == 0) {
                return "Телефон ещё не знает MAC-адрес ПК. Один раз откройте приложение при включённом ассистенте.";
            }
            Set<String> local = new LinkedHashSet<String>();
            local.add("255.255.255.255");
            for (NetworkInterface net : Collections.list(NetworkInterface.getNetworkInterfaces())) {
                if (!net.isUp() || net.isLoopback()) {
                    continue;
                }
                for (InterfaceAddress address : net.getInterfaceAddresses()) {
                    if (address.getBroadcast() != null) {
                        local.add(address.getBroadcast().getHostAddress());
                    }
                }
            }
            for (int i = 0; i < targets.length(); i++) {
                byte[] packet = packet(targets.getJSONObject(i).getString("mac"));
                for (int repeat = 0; repeat < 3; repeat++) { // UDP без подтверждений
                    for (String host : local) {
                        for (int port : new int[] {9, 7}) {
                            if (transmit(packet, host, port)) {
                                sent++;
                            }
                        }
                    }
                }
                String outside = prefs.getString("wakeHost", "").trim();
                if (!outside.isEmpty()) {
                    int colon = outside.lastIndexOf(':');
                    String host = colon < 0 ? outside : outside.substring(0, colon);
                    int port = colon < 0 ? 9 : Integer.parseInt(outside.substring(colon + 1));
                    for (int repeat = 0; repeat < 3; repeat++) {
                        if (transmit(packet, host, port)) {
                            sent++;
                        }
                    }
                }
            }
        } catch (Exception e) {
            failure = e.getMessage();
        }
        return sent > 0 ? "" : "Не удалось отправить сигнал включения. Подключитесь к домашнему Wi-Fi. " + failure;
    }

    private static boolean transmit(byte[] packet, String host, int port) {
        try (DatagramSocket socket = new DatagramSocket()) {
            socket.setBroadcast(true);
            socket.send(new DatagramPacket(packet, packet.length, InetAddress.getByName(host), port));
            return true;
        } catch (Exception e) {
            return false; // этот путь недоступен, пробуем остальные
        }
    }

    /** 6 байт FF и 16 повторов MAC-адреса. */
    static byte[] packet(String mac) {
        String[] parts = mac.split("[:-]");
        if (parts.length != 6) {
            throw new IllegalArgumentException("Неверный MAC-адрес");
        }
        byte[] packet = new byte[6 + 16 * 6];
        for (int i = 0; i < 6; i++) {
            packet[i] = (byte) 0xFF;
        }
        for (int i = 6; i < packet.length; i++) {
            packet[i] = (byte) Integer.parseInt(parts[(i - 6) % 6], 16);
        }
        return packet;
    }
}
