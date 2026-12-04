package app.jarvis.remote;

/** JARVIS Live без телефона: состояния сервера → сфера и надписи, время, громкость. */
public final class LiveTest {
    public static void main(String[] args) {
        check("слушает", LiveActivity.look("listening") == Emblem.LISTENING);
        check("перебили — снова слушает", LiveActivity.look("interrupted") == Emblem.LISTENING);
        check("ждёт кнопку", LiveActivity.look("waiting_confirmation") == Emblem.CONFIRM);
        check("ошибка", LiveActivity.look("error") == Emblem.ERROR);
        check("закрыто — сфера стоит", LiveActivity.look("closed") == Emblem.OFF);
        check("неизвестное — как закрыто", LiveActivity.look("paused") == Emblem.OFF);
        check("переподключение", LiveActivity.look("reconnecting") == Emblem.IDLE);
        check("надпись", LiveActivity.titleOf("waiting_confirmation").equals("Жду кнопку"));
        check("время", LiveActivity.clock(125).equals("2:05"));
        check("предел без ограничения", LiveLimits.title("max_daily_minutes", 0).equals("без внутреннего ограничения"));
        check("предел в часах", LiveLimits.title("max_daily_minutes", 480).equals("8 ч"));
        check("длинная сессия", LiveLimits.title("max_session_minutes", 0).startsWith("длинная"));
        check("тишина", LiveLimits.title("idle_timeout_seconds", 300).equals("5 мин"));
        check("тишина", LiveActivity.loudness(new byte[3200], 3200) == 0f);
        byte[] loud = new byte[3200];
        for (int i = 0; i < loud.length; i += 2) loud[i + 1] = (byte) 0x40;
        check("громко", LiveActivity.loudness(loud, loud.length) == 1f);
        check("100 мс звука", LiveActivity.CHUNK == 3200);

        int[] phone = {LiveAudio.EARPIECE, LiveAudio.BUILTIN_SPEAKER};
        int[] bluetooth = {LiveAudio.EARPIECE, LiveAudio.BUILTIN_SPEAKER, LiveAudio.BLUETOOTH_SCO, LiveAudio.BLUETOOTH_A2DP};
        check("авто — решает Android", LiveAudio.pick(LiveAudio.AUTO, bluetooth, false) == -1);
        check("динамики, не разговорный", LiveAudio.pick(LiveAudio.SPEAKER, phone, false) == 1);
        check("наушники в мультимедиа — A2DP", LiveAudio.pick(LiveAudio.HEADSET, bluetooth, false) == 3);
        check("наушников нет — решает Android", LiveAudio.pick(LiveAudio.HEADSET, phone, false) == -1);
        check("режим связи без наушников — громкий динамик", LiveAudio.pick(LiveAudio.AUTO, phone, true) == 1);
        check("режим связи с гарнитурой — SCO", LiveAudio.pick(LiveAudio.AUTO, bluetooth, true) == 2);
        check("режим связи, выбраны динамики", LiveAudio.pick(LiveAudio.SPEAKER, bluetooth, true) == 1);
        check("проводные", LiveAudio.headset(LiveAudio.WIRED_HEADPHONES, false));
        check("динамик — не наушники", !LiveAudio.headset(LiveAudio.BUILTIN_SPEAKER, true));
        check("надпись динамиков", LiveAudio.name(LiveAudio.BUILTIN_SPEAKER).equals("Динамики"));
        check("надпись Bluetooth", LiveAudio.name(LiveAudio.BLUETOOTH_A2DP).equals("Bluetooth"));
        check("надпись выбора", LiveAudio.title("unknown").equals("Автоматически"));

        short[] frame = new short[Vad.FRAME];
        byte[] echo = tone(600);
        byte[] voice = tone(4000);
        Barge barge = new Barge();
        boolean heard = false;
        for (int i = 0; i < 10; i++) heard |= LiveActivity.heard(barge, echo, echo.length, frame);
        check("эхо ответа — не перебивание", !heard);
        for (int i = 0; i < 4 && !heard; i++) heard = LiveActivity.heard(barge, voice, voice.length, frame);
        check("громкая речь поверх ответа — перебивание", heard);
    }

    private static byte[] tone(int amplitude) {
        byte[] pcm = new byte[LiveActivity.CHUNK];
        for (int i = 0; i < pcm.length; i += 2) {
            short v = (short) (i % 4 == 0 ? amplitude : -amplitude);
            pcm[i] = (byte) v;
            pcm[i + 1] = (byte) (v >> 8);
        }
        return pcm;
    }

    private static void check(String name, boolean ok) {
        if (!ok) throw new AssertionError(name);
        System.out.println("ok  " + name);
    }
}
