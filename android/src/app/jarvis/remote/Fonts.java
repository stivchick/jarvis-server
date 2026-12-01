package app.jarvis.remote;

import android.content.Context;
import android.graphics.Typeface;

import java.util.HashMap;
import java.util.Map;

/** Шрифты из assets/fonts: Tektur — заголовки и цифры, IBM Plex Sans — остальное. */
final class Fonts {
    private static final Map<String, Typeface> LOADED = new HashMap<String, Typeface>();

    private Fonts() {
    }

    static Typeface tektur(Context context, int weight) {
        return load(context, "Tektur-" + weight);
    }

    static Typeface plex(Context context, int weight) {
        return load(context, "IBMPlexSans-" + weight);
    }

    private static synchronized Typeface load(Context context, String name) {
        Typeface face = LOADED.get(name);
        if (face == null) {
            try {
                face = Typeface.createFromAsset(context.getAssets(), "fonts/" + name + ".ttf");
            } catch (RuntimeException e) { // без шрифта приложение должно работать
                face = Typeface.create("sans-serif", name.endsWith("400") ? Typeface.NORMAL : Typeface.BOLD);
            }
            LOADED.put(name, face);
        }
        return face;
    }
}
