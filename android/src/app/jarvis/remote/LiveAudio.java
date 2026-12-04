package app.jarvis.remote;

import android.content.SharedPreferences;
import android.media.AudioDeviceCallback;
import android.media.AudioDeviceInfo;
import android.media.AudioManager;
import android.media.AudioRecord;
import android.media.AudioTrack;
import android.os.Build;
import android.os.Handler;
import android.os.Looper;

import java.util.List;

/**
 * Куда звучит JARVIS Live. По умолчанию — как мультимедиа: режим AudioManager не меняется, громкость — мультимедийная,
 * наушники Android подключает сам. Выбор пользователя («Динамики телефона», «Наушники») — предпочтительное устройство
 * потока, не системная настройка. Режим связи (Android 12+, только по выбору пользователя) — для телефонов, где
 * эхоподавление работает лишь в нём: устройство выбирается setCommunicationDevice, громкость — голосовой связи. Идущий
 * звонок не трогается: режим меняется только из обычного и возвращается, только если его никто не сменил.
 */
final class LiveAudio {
    static final String AUTO = "auto", SPEAKER = "speaker", HEADSET = "headset";
    static final int EARPIECE = 1, BUILTIN_SPEAKER = 2, WIRED_HEADSET = 3, WIRED_HEADPHONES = 4, BLUETOOTH_SCO = 7,
            BLUETOOTH_A2DP = 8, USB_DEVICE = 11, BUILTIN_MIC = 15, USB_HEADSET = 22, HEARING_AID = 23,
            BLE_HEADSET = 26, BLE_SPEAKER = 27;
    private static final int[] HEADSETS = {WIRED_HEADSET, WIRED_HEADPHONES, USB_HEADSET, USB_DEVICE, BLUETOOTH_A2DP,
            BLUETOOTH_SCO, BLE_HEADSET, BLE_SPEAKER, HEARING_AID};

    static String name(int type) {
        if (type == BUILTIN_SPEAKER) return "Динамики";
        if (type == EARPIECE) return "Разговорный динамик";
        if (type == BLUETOOTH_A2DP || type == BLUETOOTH_SCO || type == BLE_HEADSET || type == BLE_SPEAKER
                || type == HEARING_AID) return "Bluetooth";
        return headset(type, true) ? "Наушники" : "Другое устройство";
    }

    /** Наушники или гарнитура. call — режим связи: там Bluetooth — SCO, в мультимедиа — A2DP. */
    static boolean headset(int type, boolean call) {
        if (type == BLUETOOTH_SCO && !call) return false;
        for (int one : HEADSETS) if (one == type) return true;
        return false;
    }

    /** Какое из устройств выбрать: индекс в types или -1 — решает Android. В режиме связи без выбора — громкий
     *  динамик, а не разговорный. */
    static int pick(String choice, int[] types, boolean call) {
        int speaker = -1, phones = -1;
        for (int i = 0; i < types.length; i++) {
            if (types[i] == BUILTIN_SPEAKER && speaker < 0) speaker = i;
            if (headset(types[i], call) && phones < 0) phones = i;
        }
        if (SPEAKER.equals(choice)) return speaker;
        if (HEADSET.equals(choice) || call) return phones >= 0 ? phones : call ? speaker : -1;
        return -1;
    }

    static String title(String choice) {
        return SPEAKER.equals(choice) ? "Динамики телефона" : HEADSET.equals(choice) ? "Наушники" : "Автоматически";
    }

    private final AudioManager audio;
    private final SharedPreferences prefs;
    private final Runnable changed;
    private final Handler main = new Handler(Looper.getMainLooper());
    private AudioRecord record;
    private AudioTrack track;
    private boolean call;
    private int savedMode = -1;

    private final AudioDeviceCallback devices = new AudioDeviceCallback() {
        public void onAudioDevicesAdded(AudioDeviceInfo[] added) {
            apply();
        }

        public void onAudioDevicesRemoved(AudioDeviceInfo[] removed) {
            apply();
        }
    };

    @SuppressWarnings("deprecation") // AudioRouting (API 24) нет в android-23.jar сборки; слушатель тот же
    private final AudioTrack.OnRoutingChangedListener routed = new AudioTrack.OnRoutingChangedListener() {
        public void onRoutingChanged(AudioTrack track) {
            changed.run();
        }
    };

    LiveAudio(AudioManager audio, SharedPreferences prefs, Runnable changed) {
        this.audio = audio;
        this.prefs = prefs;
        this.changed = changed;
        audio.registerAudioDeviceCallback(devices, main);
    }

    String choice() {
        String value = prefs.getString("liveOutput", AUTO);
        return SPEAKER.equals(value) || HEADSET.equals(value) ? value : AUTO;
    }

    void choose(String value) {
        prefs.edit().putString("liveOutput", value).apply();
        apply();
    }

    static boolean callAvailable() {
        return Build.VERSION.SDK_INT >= 31;
    }

    boolean callWanted() {
        return callAvailable() && prefs.getBoolean("liveCallMode", false);
    }

    void setCallWanted(boolean on) {
        prefs.edit().putBoolean("liveCallMode", on).apply();
    }

    /** До создания потоков: true — режим связи (USAGE_VOICE_COMMUNICATION), иначе мультимедиа. */
    synchronized boolean prepare() {
        call = callWanted() && audio.getMode() == AudioManager.MODE_NORMAL; // во время звонка — только мультимедиа
        if (call) {
            savedMode = audio.getMode();
            audio.setMode(AudioManager.MODE_IN_COMMUNICATION);
        }
        return call;
    }

    synchronized boolean callMode() {
        return call;
    }

    @SuppressWarnings("deprecation")
    synchronized void attach(AudioRecord rec, AudioTrack out) {
        record = rec;
        track = out;
        out.addOnRoutingChangedListener(routed, main);
        apply();
    }

    /** Применить выбор к текущим потокам; вызывается и при подключении или отключении наушников. */
    synchronized void apply() {
        AudioRecord rec = record;
        AudioTrack out = track;
        if (out != null) {
            if (call) communicate();
            else media(rec, out);
        }
        main.post(changed);
    }

    private void media(AudioRecord rec, AudioTrack out) {
        AudioDeviceInfo[] outs = audio.getDevices(AudioManager.GET_DEVICES_OUTPUTS);
        int i = pick(choice(), types(outs), false);
        out.setPreferredDevice(i < 0 ? null : outs[i]);
        if (rec == null) return;
        // Микрофон: «Динамики» — встроенный; проводная гарнитура — её; Bluetooth в мультимедиа — встроенный.
        int want = AUTO.equals(choice()) ? -1 : BUILTIN_MIC;
        if (i >= 0 && (outs[i].getType() == WIRED_HEADSET || outs[i].getType() == USB_HEADSET)) want = outs[i].getType();
        AudioDeviceInfo mic = null;
        if (want >= 0) {
            for (AudioDeviceInfo in : audio.getDevices(AudioManager.GET_DEVICES_INPUTS)) {
                if (in.getType() == want) {
                    mic = in;
                    break;
                }
            }
        }
        rec.setPreferredDevice(mic);
    }

    @SuppressWarnings("unchecked")
    private void communicate() {
        try {
            List<AudioDeviceInfo> list = (List<AudioDeviceInfo>) AudioManager.class
                    .getMethod("getAvailableCommunicationDevices").invoke(audio);
            AudioDeviceInfo[] all = list.toArray(new AudioDeviceInfo[0]);
            int i = pick(choice(), types(all), true);
            if (i >= 0) AudioManager.class.getMethod("setCommunicationDevice", AudioDeviceInfo.class)
                    .invoke(audio, all[i]);
        } catch (Exception ignored) {
            // нет метода (Android до 12) — режим связи не выбирается, см. callAvailable
        }
    }

    private static int[] types(AudioDeviceInfo[] devices) {
        int[] types = new int[devices.length];
        for (int i = 0; i < devices.length; i++) types[i] = devices[i].getType();
        return types;
    }

    /** Куда звук идёт сейчас: тип устройства или -1. */
    synchronized int routedType() {
        AudioDeviceInfo device = null;
        if (call) {
            try {
                device = (AudioDeviceInfo) AudioManager.class.getMethod("getCommunicationDevice").invoke(audio);
            } catch (Exception ignored) {
                // неизвестно
            }
        } else if (track != null) {
            device = track.getRoutedDevice();
        }
        return device == null ? -1 : device.getType();
    }

    /** Ответ может попасть в микрофон: звучит не в наушники. */
    boolean echoRisk() {
        return !headset(routedType(), true);
    }

    boolean hasHeadset() {
        for (AudioDeviceInfo out : audio.getDevices(AudioManager.GET_DEVICES_OUTPUTS)) {
            if (headset(out.getType(), false)) return true;
        }
        return false;
    }

    /** Подпись кнопки: фактическое устройство, пока идёт разговор, иначе выбор. */
    String label() {
        int type = routedType();
        return type >= 0 ? name(type) : title(choice());
    }

    /** Сбросить свой запрос маршрутизации и вернуть режим. Звонок, начавшийся за это время, не трогается. */
    @SuppressWarnings("deprecation")
    synchronized void detach() {
        if (track != null) track.removeOnRoutingChangedListener(routed);
        if (track != null) track.setPreferredDevice(null);
        if (record != null) record.setPreferredDevice(null);
        track = null;
        record = null;
        if (call) {
            try {
                AudioManager.class.getMethod("clearCommunicationDevice").invoke(audio);
            } catch (Exception ignored) {
                // Android до 12: запроса не было
            }
            if (savedMode >= 0 && audio.getMode() == AudioManager.MODE_IN_COMMUNICATION) audio.setMode(savedMode);
        }
        savedMode = -1;
        call = false;
        main.post(changed);
    }

    void close() {
        detach();
        audio.unregisterAudioDeviceCallback(devices);
    }
}
