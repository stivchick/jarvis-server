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
    }

    private static void check(String name, boolean ok) {
        if (!ok) throw new AssertionError(name);
        System.out.println("ok  " + name);
    }
}
