package app.jarvis.remote;

import android.media.AudioFormat;
import android.media.AudioRecord;
import android.media.MediaRecorder;
import android.media.audiofx.AcousticEchoCanceler;
import android.os.Handler;
import android.os.Looper;

/**
 * Слушает микрофон, пока звучит ответ, только чтобы заметить речь. Звук нигде не копится и никуда не отправляется:
 * в нём эхо ответа, и чужой текст не должен стать командой. Любая неудача молча оставляет касание.
 */
final class BargeIn {
    interface Listener {
        void spoke();
    }

    private final Handler main = new Handler(Looper.getMainLooper());
    private final Listener listener;
    private volatile boolean stopped;

    BargeIn(Listener listener) {
        this.listener = listener;
    }

    void start() {
        new Thread() {
            public void run() {
                try {
                    record();
                } catch (RuntimeException ignored) {
                    // микрофон занят или нет права: перебить можно касанием
                }
            }
        }.start();
    }

    /** Вызывать из главного потока: после этого вызова Listener уже не будет. */
    void stop() {
        stopped = true;
    }

    private void record() {
        int least = AudioRecord.getMinBufferSize(Vad.RATE, AudioFormat.CHANNEL_IN_MONO,
                AudioFormat.ENCODING_PCM_16BIT);
        // Источник со встроенным подавлением эха.
        AudioRecord record = new AudioRecord(MediaRecorder.AudioSource.VOICE_COMMUNICATION, Vad.RATE,
                AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT, Math.max(least, Vad.FRAME * 2) * 4);
        AcousticEchoCanceler canceler = null;
        try {
            if (record.getState() != AudioRecord.STATE_INITIALIZED) {
                return;
            }
            if (AcousticEchoCanceler.isAvailable()) {
                canceler = AcousticEchoCanceler.create(record.getAudioSessionId());
                if (canceler != null) {
                    canceler.setEnabled(true);
                }
            }
            record.startRecording();
            listen(record);
        } finally {
            if (canceler != null) {
                canceler.release();
            }
            record.release();
        }
    }

    private void listen(AudioRecord record) {
        Barge barge = new Barge();
        short[] frame = new short[Vad.FRAME];
        while (!stopped) {
            int filled = 0;
            while (filled < frame.length && !stopped) {
                int read = record.read(frame, filled, frame.length - filled);
                if (read <= 0) {
                    return;
                }
                filled += read;
            }
            if (!stopped && barge.add(Vad.level(frame, filled))) {
                main.post(new Runnable() {
                    public void run() {
                        if (!stopped) {
                            listener.spoke();
                        }
                    }
                });
                return;
            }
        }
    }
}
