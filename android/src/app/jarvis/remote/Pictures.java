package app.jarvis.remote;

import android.content.ContentResolver;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.net.Uri;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.IOException;
import java.io.InputStream;

/**
 * Изображения на телефоне (JARVIS Vision): чтение выбранного с пределом, формат по содержимому, перекодировка того,
 * что сервер не примет (HEIC, слишком большое), миниатюры. Проверку, нормализацию и удаление метаданных всё равно
 * делает сервер; здесь — лишь чтобы не слать лишнего и понятно ответить сразу.
 */
final class Pictures {
    static final int MAX_BYTES = 15 * 1024 * 1024;  // как на сервере
    static final int MAX_READ = 40 * 1024 * 1024;   // HEIC и огромные снимки: прочитать, чтобы уменьшить
    static final int MAX_SIDE = 4096;               // при перекодировке на телефоне

    static final class Prepared {
        final byte[] data;
        final String mime;

        Prepared(byte[] data, String mime) {
            this.data = data;
            this.mime = mime;
        }
    }

    private Pictures() {
    }

    /** Формат по первым байтам: image/jpeg, image/png, image/webp; иначе null (расширение и тип не в счёт). */
    static String kind(byte[] head) {
        if (head == null || head.length < 12) {
            return null;
        }
        if ((head[0] & 0xff) == 0xff && (head[1] & 0xff) == 0xd8 && (head[2] & 0xff) == 0xff) {
            return "image/jpeg";
        }
        if ((head[0] & 0xff) == 0x89 && head[1] == 'P' && head[2] == 'N' && head[3] == 'G') {
            return "image/png";
        }
        if (head[0] == 'R' && head[1] == 'I' && head[2] == 'F' && head[3] == 'F'
                && head[8] == 'W' && head[9] == 'E' && head[10] == 'B' && head[11] == 'P') {
            return "image/webp";
        }
        return null;
    }

    static byte[] read(ContentResolver resolver, Uri uri) throws IOException {
        InputStream in = resolver.openInputStream(uri);
        if (in == null) {
            throw new IOException("Файл недоступен.");
        }
        return read(in);
    }

    static byte[] read(File file) throws IOException {
        return read(new FileInputStream(file));
    }

    private static byte[] read(InputStream source) throws IOException {
        try (InputStream in = source) {
            ByteArrayOutputStream out = new ByteArrayOutputStream();
            byte[] buffer = new byte[65536];
            for (int n = in.read(buffer); n >= 0; n = in.read(buffer)) {
                out.write(buffer, 0, n);
                if (out.size() > MAX_READ) {
                    throw new IOException("Изображение слишком большое (больше 40 МБ).");
                }
            }
            return out.toByteArray();
        }
    }

    /** JPEG, PNG, WebP до 15 МБ — как есть; остальное, что умеет Android (HEIC и др.), — в JPEG до 4096 px. */
    static Prepared prepare(byte[] raw) throws IOException {
        String kind = kind(raw);
        if (kind != null && raw.length <= MAX_BYTES) {
            return new Prepared(raw, kind);
        }
        BitmapFactory.Options bounds = new BitmapFactory.Options();
        bounds.inJustDecodeBounds = true;
        BitmapFactory.decodeByteArray(raw, 0, raw.length, bounds);
        if (bounds.outWidth <= 0 || bounds.outHeight <= 0) {
            throw new IOException("Это не изображение или формат не поддерживается: нужен JPEG, PNG или WebP.");
        }
        BitmapFactory.Options options = new BitmapFactory.Options();
        options.inSampleSize = sample(bounds.outWidth, bounds.outHeight, MAX_SIDE);
        Bitmap bitmap = BitmapFactory.decodeByteArray(raw, 0, raw.length, options);
        if (bitmap == null) {
            throw new IOException("Не удалось прочитать изображение.");
        }
        try {
            Bitmap scaled = fit(bitmap, MAX_SIDE);
            ByteArrayOutputStream out = new ByteArrayOutputStream();
            scaled.compress(Bitmap.CompressFormat.JPEG, 90, out);
            if (scaled != bitmap) {
                scaled.recycle();
            }
            if (out.size() > MAX_BYTES) {
                throw new IOException("Изображение больше 15 МБ даже после сжатия.");
            }
            return new Prepared(out.toByteArray(), "image/jpeg");
        } finally {
            bitmap.recycle();
        }
    }

    /** Уменьшенная копия для показа: длинная сторона не больше side. null — не изображение. */
    static Bitmap thumb(byte[] data, int side) {
        BitmapFactory.Options bounds = new BitmapFactory.Options();
        bounds.inJustDecodeBounds = true;
        BitmapFactory.decodeByteArray(data, 0, data.length, bounds);
        if (bounds.outWidth <= 0 || bounds.outHeight <= 0) {
            return null;
        }
        BitmapFactory.Options options = new BitmapFactory.Options();
        options.inSampleSize = sample(bounds.outWidth, bounds.outHeight, side);
        Bitmap bitmap = BitmapFactory.decodeByteArray(data, 0, data.length, options);
        return bitmap == null ? null : fit(bitmap, side);
    }

    static int sample(int width, int height, int side) {
        int sample = 1;
        while (Math.max(width, height) / (sample * 2) >= side) {
            sample *= 2;
        }
        return sample;
    }

    private static Bitmap fit(Bitmap bitmap, int side) {
        int longest = Math.max(bitmap.getWidth(), bitmap.getHeight());
        if (longest <= side) {
            return bitmap;
        }
        float k = side / (float) longest;
        return Bitmap.createScaledBitmap(bitmap, Math.max(1, Math.round(bitmap.getWidth() * k)),
                Math.max(1, Math.round(bitmap.getHeight() * k)), true);
    }
}
