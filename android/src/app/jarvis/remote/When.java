package app.jarvis.remote;

import java.text.SimpleDateFormat;
import java.util.Calendar;
import java.util.Date;
import java.util.Locale;
import java.util.TimeZone;

/** Время и количество словами: «23:00», «сегодня», «2 папки». Без Android. */
final class When {
    private When() {
    }

    static String time(long seconds, TimeZone zone) {
        return format("HH:mm", seconds, zone);
    }

    static String day(long seconds, long nowMillis, TimeZone zone) {
        Calendar day = Calendar.getInstance(zone);
        day.setTimeInMillis(nowMillis);
        String wanted = format("dd.MM.yyyy", seconds, zone);
        for (String name : new String[] {"сегодня", "завтра"}) {
            if (wanted.equals(format("dd.MM.yyyy", day.getTimeInMillis() / 1000, zone))) {
                return name;
            }
            day.add(Calendar.DAY_OF_MONTH, 1);
        }
        return wanted.endsWith(format("yyyy", nowMillis / 1000, zone)) ? wanted.substring(0, 5) : wanted;
    }

    static String folders(int count) {
        int tens = count % 100;
        int ones = count % 10;
        return count + (tens >= 11 && tens <= 14 || ones == 0 || ones > 4 ? " папок"
                : ones == 1 ? " папка" : " папки");
    }

    private static String format(String pattern, long seconds, TimeZone zone) {
        SimpleDateFormat format = new SimpleDateFormat(pattern, Locale.US);
        format.setTimeZone(zone);
        return format.format(new Date(seconds * 1000));
    }
}
