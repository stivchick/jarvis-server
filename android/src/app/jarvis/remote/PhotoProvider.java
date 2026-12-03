package app.jarvis.remote;

import android.content.ContentProvider;
import android.content.ContentValues;
import android.content.Context;
import android.database.Cursor;
import android.database.MatrixCursor;
import android.net.Uri;
import android.os.ParcelFileDescriptor;
import android.provider.OpenableColumns;

import java.io.File;
import java.io.FileNotFoundException;

/**
 * Один файл для системной камеры (ACTION_IMAGE_CAPTURE): content://app.jarvis.remote.photos/photo.jpg → кэш
 * приложения. Не экспортирован; камера получает право записи только на время съёмки (FLAG_GRANT_*). Других путей
 * провайдер не знает, файл удаляется сразу после чтения (MainActivity) и при следующем запуске, если остался.
 */
public class PhotoProvider extends ContentProvider {
    static final String AUTHORITY = "app.jarvis.remote.photos";
    private static final String NAME = "photo.jpg";

    static Uri uri() {
        return Uri.parse("content://" + AUTHORITY + "/" + NAME);
    }

    static File file(Context context) {
        File folder = new File(context.getCacheDir(), "camera");
        folder.mkdirs();
        return new File(folder, NAME);
    }

    @Override
    public boolean onCreate() {
        return true;
    }

    @Override
    public ParcelFileDescriptor openFile(Uri uri, String mode) throws FileNotFoundException {
        if (!("/" + NAME).equals(uri.getPath())) {
            throw new FileNotFoundException();
        }
        return ParcelFileDescriptor.open(file(getContext()), ParcelFileDescriptor.parseMode(mode));
    }

    @Override
    public Cursor query(Uri uri, String[] projection, String selection, String[] args, String order) {
        if (!("/" + NAME).equals(uri.getPath())) {
            return null;
        }
        File photo = file(getContext());
        MatrixCursor cursor = new MatrixCursor(new String[] {OpenableColumns.DISPLAY_NAME, OpenableColumns.SIZE});
        cursor.addRow(new Object[] {NAME, photo.length()});
        return cursor;
    }

    @Override
    public String getType(Uri uri) {
        return "image/jpeg";
    }

    @Override
    public Uri insert(Uri uri, ContentValues values) {
        return null;
    }

    @Override
    public int delete(Uri uri, String selection, String[] args) {
        return 0;
    }

    @Override
    public int update(Uri uri, ContentValues values, String selection, String[] args) {
        return 0;
    }
}
