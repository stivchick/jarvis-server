package app.jarvis.remote;

import android.graphics.Typeface;
import android.text.SpannableStringBuilder;
import android.text.Spanned;
import android.text.style.LeadingMarginSpan;
import android.text.style.RelativeSizeSpan;
import android.text.style.StyleSpan;
import android.text.style.TypefaceSpan;

import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * Разметка ответов ассистента: тот же набор, что в server/assistant/core/style.py. Только оформление текста:
 * ссылок и картинок нет, потому что в ответе бывает чужой текст.
 */
final class Markup {
    private static final Pattern RULE = Pattern.compile("\\s*[-─━═_*]{3,}\\s*");
    private static final Pattern HEADING = Pattern.compile("\\s*#{1,6}\\s+(.*)");
    private static final Pattern BULLET = Pattern.compile("(\\s*)[-*•]\\s+(.*)");
    private static final Pattern STEP = Pattern.compile("(\\s*)(\\d{1,3}[.)])\\s+(.*)");
    private static final Pattern INLINE = Pattern.compile("\\*\\*([^*]+)\\*\\*|`([^`]+)`");
    private static final String LINE = "──────────────";

    private Markup() {
    }

    /** indent — отступ продолжения строки в пикселях, чтобы пункт списка переносился ровно. */
    static CharSequence render(String text, int indent) {
        SpannableStringBuilder out = new SpannableStringBuilder();
        boolean code = false;
        boolean first = true;
        for (String line : text.split("\r?\n", -1)) {
            if (line.trim().startsWith("```")) {
                code = !code;
                continue;
            }
            if (!first) {
                out.append('\n');
            }
            first = false;
            int start = out.length();
            if (code) {
                out.append(line);
                span(out, new TypefaceSpan("monospace"), start);
                span(out, new RelativeSizeSpan(0.88f), start);
                continue;
            }
            Matcher found;
            if (RULE.matcher(line).matches()) {
                out.append(LINE);
            } else if ((found = HEADING.matcher(line)).matches()) {
                inline(out, found.group(1));
                span(out, new StyleSpan(Typeface.BOLD), start);
                span(out, new RelativeSizeSpan(1.08f), start);
            } else if ((found = BULLET.matcher(line)).matches()) {
                out.append(found.group(1).length() > 1 ? "    ◦ " : "• ");
                inline(out, found.group(2));
                span(out, new LeadingMarginSpan.Standard(0, indent), start);
            } else if ((found = STEP.matcher(line)).matches()) {
                out.append(found.group(1).length() > 1 ? "    " : "").append(found.group(2)).append(' ');
                inline(out, found.group(3));
                span(out, new LeadingMarginSpan.Standard(0, indent), start);
            } else {
                inline(out, line);
            }
        }
        return out;
    }

    /** Текст для озвучки: без значков, схемы и разделители не читаются. */
    static String plain(String text) {
        StringBuilder out = new StringBuilder();
        boolean code = false;
        for (String line : text.split("\r?\n")) {
            if (line.trim().startsWith("```")) {
                code = !code;
                if (code) {
                    out.append("Схема на экране.\n");
                }
                continue;
            }
            if (code || RULE.matcher(line).matches()) {
                continue;
            }
            String spoken = BULLET.matcher(HEADING.matcher(line).replaceFirst("$1")).replaceFirst("$2")
                    .replace("**", "").replace("`", "").replace("→", ", ");
            if (!spoken.trim().isEmpty()) {
                out.append(spoken).append('\n');
            }
        }
        return out.toString().trim();
    }

    /** **жирный** и `код`; непарные значки остаются как есть. */
    private static void inline(SpannableStringBuilder out, String text) {
        Matcher found = INLINE.matcher(text);
        int done = 0;
        while (found.find()) {
            out.append(text, done, found.start());
            int start = out.length();
            boolean bold = found.group(1) != null;
            out.append(bold ? found.group(1) : found.group(2));
            span(out, bold ? new StyleSpan(Typeface.BOLD) : new TypefaceSpan("monospace"), start);
            done = found.end();
        }
        out.append(text, done, text.length());
    }

    private static void span(SpannableStringBuilder out, Object what, int start) {
        out.setSpan(what, start, out.length(), Spanned.SPAN_EXCLUSIVE_EXCLUSIVE);
    }
}
