package app.jarvis.remote;

import java.util.regex.Matcher;
import java.util.regex.Pattern;

/** Карточка нагрузки в чате: цифры берутся только из самого ответа. Без Android. */
final class Load {
    private static final Pattern CPU = row("(?:процессор|cpu|цп)");
    private static final Pattern RAM = row("(?:оперативная память|память|ram|озу)");
    private static final Pattern DISK = row("диск");

    private Load() {
    }

    /** Строка «Процессор: 12%»: после названия — только значки, слово «загрузка» и сама цифра. */
    private static Pattern row(String name) {
        return Pattern.compile("^[\\s*•-]*" + name + "[\\s*:—–-]*(?:загрузка|занято)?[\\s*:—–-]*"
                        + "(\\d{1,3})(?:[.,]\\d+)?\\s?%",
                Pattern.CASE_INSENSITIVE | Pattern.UNICODE_CASE | Pattern.MULTILINE);
    }

    /** {процессор, память, диск} или null, если хотя бы одной цифры в ответе нет. */
    static int[] parse(String reply) {
        int[] found = new int[3];
        Pattern[] rows = {CPU, RAM, DISK};
        for (int i = 0; i < rows.length; i++) {
            Matcher row = rows[i].matcher(reply);
            if (!row.find()) {
                return null;
            }
            found[i] = Integer.parseInt(row.group(1));
            if (found[i] > 100) {
                return null;
            }
        }
        return found;
    }
}
