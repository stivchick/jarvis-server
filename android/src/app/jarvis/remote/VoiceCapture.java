package app.jarvis.remote;

import android.media.AudioFormat;
import android.media.AudioRecord;
import android.media.MediaRecorder;
import android.os.Handler;
import android.os.Looper;

import java.io.ByteArrayOutputStream;
import java.util.ArrayDeque;
import java.util.Arrays;

/**
 * Слушает микрофон до конца одной фразы и сразу отпускает его. Тишина никуда не отправляется и не сохраняется:
 * звук живёт только в памяти. Все вызовы Listener, кроме paused, приходят в главный
 * поток и не приходят после stop().
 */
final class VoiceCapture {
    interface Listener {
        void level(float loudness, boolean speech); // от 0 до 1, для анимации

        String paused(byte[] wav) throws Exception; // закончена ли мысль; в отдельном потоке, может ждать сеть

        void phrase(byte[] wav);

        void silence(); // долго никто не говорил

        void nothing(); // нажали «Готово», а сказать ещё ничего не успели; запись продолжается

        void failed(String why);
    }

    private static final int TAIL_FRAMES = 15;         // 0,3 с тишины оставляем в конце фразы

    private static final int ASK_BYTES = 200 * Vad.FRAME * 2; // последние 4 с: по ним ПК судит, закончена ли мысль

    private final Handler main = new Handler(Looper.getMainLooper());
    private final Listener listener;
    private final int silenceFrames; // столько без законченной фразы — и микрофон выключается
    private volatile boolean stopped;
    private volatile boolean finishing;
    private volatile boolean asking;
    private volatile Verdict verdict;

    private static final class Verdict {
        final int pause;
        final String state;

        Verdict(int pause, String state) {
            this.pause = pause;
            this.state = state;
        }
    }

    VoiceCapture(Listener listener, int seconds) {
        silenceFrames = seconds * 50;
        this.listener = listener;
    }

    void start() {
        new Thread() {
            public void run() {
                try {
                    record();
                } catch (RuntimeException e) { // нет разрешения или микрофон занят
                    fail("Не удалось включить микрофон: " + e.getMessage());
                }
            }
        }.start();
    }

    /** Вызывать из главного потока: после этого ни одного вызова Listener уже не будет. */
    void stop() {
        stopped = true;
    }

    /** «Готово»: отправить сказанное, не дожидаясь паузы. */
    void finish() {
        finishing = true;
    }

    private void record() {
        int least = AudioRecord.getMinBufferSize(Vad.RATE, AudioFormat.CHANNEL_IN_MONO,
                AudioFormat.ENCODING_PCM_16BIT);
        AudioRecord record = new AudioRecord(MediaRecorder.AudioSource.VOICE_RECOGNITION, Vad.RATE,
                AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT, Math.max(least, Vad.FRAME * 2) * 4);
        try {
            if (record.getState() != AudioRecord.STATE_INITIALIZED) {
                fail("Не удалось включить микрофон. Возможно, он занят другим приложением.");
                return;
            }
            record.startRecording();
            listen(record);
        } finally {
            record.release();
        }
    }

    private void listen(AudioRecord record) {
        Vad vad = new Vad();
        short[] frame = new short[Vad.FRAME];
        ArrayDeque<byte[]> before = new ArrayDeque<byte[]>();
        ByteArrayOutputStream phrase = new ByteArrayOutputStream();
        int total = 0;
        while (!stopped) {
            int filled = 0;
            while (filled < frame.length && !stopped) {
                int read = record.read(frame, filled, frame.length - filled);
                if (read <= 0) {
                    fail("Микрофон перестал отдавать звук.");
                    return;
                }
                filled += read;
            }
            if (stopped) {
                return;
            }
            final double level = Vad.level(frame, filled);
            byte[] bytes = bytes(frame);
            boolean was = vad.speaking();
            Verdict told = verdict;
            if (told != null) {
                verdict = null;
                vad.decide(told.pause, told.state);
            }
            int event = vad.add(level);
            if (was) {
                phrase.write(bytes, 0, bytes.length);
            } else {
                before.add(bytes);
                if (before.size() > Vad.LOOKBACK) {
                    before.remove();
                }
            }
            boolean asked = finishing;
            finishing = false;
            if (event == Vad.STARTED) {
                phrase.reset();
                for (byte[] earlier : before) {
                    phrase.write(earlier, 0, earlier.length);
                }
                before.clear();
            }
            if (asked && event != Vad.FINISHED) {
                event = event == Vad.DISCARDED ? event : vad.finish();
                if (event != Vad.FINISHED) {
                    post(new Runnable() {
                        public void run() {
                            listener.nothing();
                        }
                    });
                }
            }
            if (event == Vad.PAUSED) {
                byte[] pcm = phrase.toByteArray();
                ask(vad.pause(), pcm, pcm.length - (vad.trailingQuiet() - TAIL_FRAMES) * Vad.FRAME * 2);
            }
            if (event == Vad.DISCARDED) {
                phrase.reset();
            } else if (event == Vad.FINISHED) {
                int extra = Math.max(0, vad.trailingQuiet() - TAIL_FRAMES) * Vad.FRAME * 2;
                final byte[] wav = wav(phrase.toByteArray(), Math.max(0, phrase.size() - extra));
                post(new Runnable() {
                    public void run() {
                        listener.phrase(wav);
                    }
                });
                return;
            }
            // Счётчик идёт и во время шума, который окажется не речью.
            if (++total >= silenceFrames && !vad.speaking()) {
                post(new Runnable() {
                    public void run() {
                        listener.silence();
                    }
                });
                return;
            }
            if (total % 3 == 0) {
                final float loudness = (float) Math.min(1, Math.sqrt(level / 6000));
                final boolean speech = vad.speaking();
                post(new Runnable() {
                    public void run() {
                        listener.level(loudness, speech);
                    }
                });
            }
        }
    }

    /** Пауза: спросить ПК, закончена ли мысль. Не ответил вовремя — обычная пауза. */
    private void ask(final int pause, byte[] pcm, int end) {
        if (asking || stopped || end <= 0) {
            return;
        }
        asking = true;
        byte[] tail = Arrays.copyOfRange(pcm, Math.max(0, end - ASK_BYTES), end);
        final byte[] wav = wav(tail, tail.length);
        new Thread() {
            public void run() {
                try {
                    verdict = new Verdict(pause, listener.paused(wav));
                } catch (Exception ignored) {
                    // прежний сервер или нет связи: фразу закончит обычная пауза
                } finally {
                    asking = false;
                }
            }
        }.start();
    }

    private void fail(final String why) {
        post(new Runnable() {
            public void run() {
                listener.failed(why);
            }
        });
    }

    private void post(final Runnable call) {
        main.post(new Runnable() {
            public void run() {
                if (!stopped) {
                    call.run();
                }
            }
        });
    }

    private static byte[] bytes(short[] samples) {
        byte[] out = new byte[samples.length * 2];
        for (int i = 0; i < samples.length; i++) {
            out[2 * i] = (byte) samples[i];
            out[2 * i + 1] = (byte) (samples[i] >> 8);
        }
        return out;
    }

    /** Первые length байт PCM (16 бит, моно) с заголовком WAV. */
    private static byte[] wav(byte[] pcm, int length) {
        byte[] out = new byte[44 + length];
        text(out, 0, "RIFF");
        number(out, 4, 36 + length, 4);
        text(out, 8, "WAVEfmt ");
        number(out, 16, 16, 4);
        number(out, 20, 1, 2); // PCM
        number(out, 22, 1, 2); // моно
        number(out, 24, Vad.RATE, 4);
        number(out, 28, Vad.RATE * 2, 4);
        number(out, 32, 2, 2);
        number(out, 34, 16, 2);
        text(out, 36, "data");
        number(out, 40, length, 4);
        System.arraycopy(pcm, 0, out, 44, length);
        return out;
    }

    private static void text(byte[] out, int at, String value) {
        for (int i = 0; i < value.length(); i++) {
            out[at + i] = (byte) value.charAt(i);
        }
    }

    private static void number(byte[] out, int at, int value, int size) {
        for (int i = 0; i < size; i++) {
            out[at + i] = (byte) (value >> (8 * i));
        }
    }
}
