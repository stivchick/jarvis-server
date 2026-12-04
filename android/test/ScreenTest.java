package app.jarvis.remote;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertNotNull;
import static org.junit.Assert.assertNull;
import static org.junit.Assert.assertTrue;

import android.Manifest;
import android.app.Activity;
import android.app.AlertDialog;
import android.app.Application;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.content.res.Configuration;
import android.graphics.Bitmap;
import android.graphics.Canvas;
import android.graphics.Rect;
import android.graphics.Typeface;
import android.os.Looper;
import android.view.View;
import android.view.ViewGroup;
import android.widget.CheckBox;
import android.widget.EditText;
import android.widget.ImageView;
import android.widget.TextView;

import com.sun.net.httpserver.HttpExchange;
import com.sun.net.httpserver.HttpHandler;
import com.sun.net.httpserver.HttpServer;

import org.json.JSONArray;
import org.json.JSONObject;
import org.junit.After;
import org.junit.Before;
import org.junit.Test;
import org.junit.runner.RunWith;
import org.robolectric.Robolectric;
import org.robolectric.RobolectricTestRunner;
import org.robolectric.RuntimeEnvironment;
import org.robolectric.Shadows;
import org.robolectric.android.controller.ActivityController;
import org.robolectric.annotation.Config;
import org.robolectric.annotation.GraphicsMode;
import org.robolectric.shadows.ShadowAudioRecord;
import org.robolectric.shadows.ShadowDialog;
import org.robolectric.shadows.ShadowToast;

import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.net.InetAddress;
import java.net.InetSocketAddress;
import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.CopyOnWriteArrayList;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/** Настоящие экраны приложения на ПК с выдуманным сервером. Настоящий сервер, сеть и ключи не нужны. */
@RunWith(RobolectricTestRunner.class)
@Config(sdk = 34, qualifiers = "w390dp-h844dp-xhdpi", application = Application.class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
public class ScreenTest {
    private HttpServer server;
    private ExecutorService pool;
    private final List<String> calls = new CopyOnWriteArrayList<String>();
    private volatile String state;
    private volatile int status = 200;
    private volatile int autoStatus = 200;     // ответ /api/automations: 500 — «нет связи»
    private volatile String notes = NOTES;     // ответ /api/notifications
    private SharedPreferences prefs;
    private ActivityController<MainActivity> controller;
    private MainActivity main;

    @Before
    public void start() throws Exception {
        pool = Executors.newCachedThreadPool();
        server = HttpServer.create(new InetSocketAddress(InetAddress.getLoopbackAddress(), 0), 0);
        server.setExecutor(pool);
        server.createContext("/", new HttpHandler() {
            public void handle(HttpExchange exchange) throws IOException {
                answer(exchange);
            }
        });
        server.start();
        prefs = RuntimeEnvironment.getApplication().getSharedPreferences("settings", Context.MODE_PRIVATE);
        prefs.edit().clear().putString("key", "test").putString("session", "c1").putBoolean("speak", false)
                .putString("url", "http://127.0.0.1:" + server.getAddress().getPort()).apply();
        state = state(true, true).toString();
    }

    @After
    public void stop() {
        if (controller != null) {
            controller.pause().stop().destroy();
        }
        server.stop(0);
        pool.shutdownNow();
    }

    private void answer(HttpExchange exchange) throws IOException {
        String path = exchange.getRequestURI().toString();
        String body = new String(exchange.getRequestBody().readAllBytes(), "UTF-8");
        calls.add(exchange.getRequestMethod() + " " + path + " " + body);
        if (path.startsWith("/api/vision/attachments/img") && exchange.getRequestMethod().equals("GET")) {
            byte[] picture = png(0xFF348BFF); // картинка вложения: байты, не JSON
            exchange.sendResponseHeaders(200, picture.length);
            exchange.getResponseBody().write(picture);
            exchange.close();
            return;
        }
        String reply = "{}";
        if (path.startsWith("/api/vision/attachments?")) {
            reply = "{\"id\":\"img" + count("POST /api/vision/attachments?") + "\",\"status\":\"draft\"}";
        } else if (path.equals("/api/vision/chat")) {
            reply = "{\"reply_text\":\"На фото синий фон.\",\"images\":[]}";
        }
        if (path.startsWith("/api/state?chat=auto-")) { // как настоящий сервер: служебный чат открывается по id
            reply = state.replace("\"chat\":\"c1\"", "\"chat\":\"" + path.substring(path.indexOf('=') + 1) + "\"");
        } else if (path.startsWith("/api/state")) {
            reply = state;
        } else if (path.equals("/api/browse")) {
            reply = "{\"roots\":[{\"root\":0,\"name\":\"Assistant\",\"folder\":\"Рабочий стол\"},"
                    + "{\"root\":1,\"name\":\"Документы\",\"folder\":\"Рабочий стол\"}]}";
        } else if (path.startsWith("/api/browse?")) {
            reply = "{\"entries\":[{\"name\":\"Отчёты\",\"folder\":true,\"modified\":1796200000},"
                    + "{\"name\":\"план.pdf\",\"size\":20480,\"modified\":1796200000,\"sendable\":true},"
                    + "{\"name\":\"кино.mp4\",\"size\":99999999,\"modified\":1796200000,\"sendable\":false}],"
                    + "\"total\":3,\"next\":null}";
        } else if (path.startsWith("/api/memory?")) {
            reply = "{\"total\":2,\"categories\":{\"profile\":\"О пользователе\",\"preferences\":\"Предпочтения\","
                    + "\"projects\":\"Проекты\",\"other\":\"Прочее\"},\"items\":["
                    + "{\"id\":1,\"text\":\"я разрабатываю Jarvis на Python\",\"category\":\"projects\","
                    + "\"category_title\":\"Проекты\",\"source_title\":\"сказано в чате\",\"created\":1796200000,"
                    + "\"updated\":1796200000},{\"id\":2,\"text\":\"я предпочитаю краткие ответы\","
                    + "\"category\":\"preferences\",\"category_title\":\"Предпочтения\",\"outdated\":true,"
                    + "\"source_title\":\"добавлено во вкладке «Память»\",\"created\":1796200000,\"updated\":1796200000}]}";
        } else if (path.startsWith("/api/memory")) {
            reply = "{\"deleted\":1,\"saved\":true,\"message\":\"Запомнил: №3.\"}";
        } else if (path.equals("/api/automations") && exchange.getRequestMethod().equals("GET")) {
            reply = autoStatus == 200 ? AUTOMATIONS : "{\"detail\":\"сбой\"}";
        } else if (path.equals("/api/automations")) {
            reply = body.contains("\"confirm\":false") ? PREVIEW : "{\"created\":true,\"automation\":{}}";
        } else if (path.equals("/api/automations/a1")) {
            reply = full();
        } else if (path.startsWith("/api/automations")) {
            reply = "{\"run\":{\"status\":\"running\",\"reason\":\"\"},\"automation\":{}}";
        } else if (path.startsWith("/api/control")) { // как сервер: перехват помнится до «Вернуть»
            controlManual = path.endsWith("/takeover") || (controlManual && !path.endsWith("/release"));
            reply = CONTROL.replace("\"manual\":false", "\"manual\":" + controlManual);
        } else if (path.startsWith("/api/integrations")) {
            reply = INTEGRATIONS;
        } else if (path.startsWith("/api/notifications?")) {
            reply = notes;
        } else if (path.startsWith("/api/proactive")) {
            reply = "{\"settings\":{\"enabled\":true,\"suggestions\":true,\"quiet_from\":\"23:00\","
                    + "\"quiet_to\":\"08:00\",\"sound\":\"beep\",\"muted\":[]},\"usage\":{\"model\":3,"
                    + "\"model_max\":40,\"tasks\":1,\"tasks_max\":10,\"web\":5,\"web_max\":100}}";
        } else if (path.equals("/api/power")) {
            reply = "{\"delay\":30}";
        } else if (path.equals("/api/chat")) {
            reply = "{\"reply_text\":\"Готово.\"}";
        } else if (path.equals("/api/voice")) {
            reply = "{\"transcript\":\"Выключи компьютер в одиннадцать вечера.\",\"reply_text\":\"Подтверди на экране.\","
                    + "\"confirm\":[{\"id\":\"a1\",\"text\":\"Выключить компьютер?\"}]}";
        }
        byte[] bytes = reply.getBytes("UTF-8");
        exchange.sendResponseHeaders(path.startsWith("/api/state") ? status
                : path.equals("/api/automations") && exchange.getRequestMethod().equals("GET") ? autoStatus : 200,
                bytes.length);
        exchange.getResponseBody().write(bytes);
        exchange.close();
    }

    private static JSONObject state(boolean messages, boolean reminders) throws Exception {
        long now = System.currentTimeMillis() / 1000;
        JSONArray talk = new JSONArray();
        if (messages) {
            talk.put(new JSONObject().put("role", "user").put("text", "Как себя чувствует компьютер?"));
            talk.put(new JSONObject().put("role", "model").put("text",
                    "Всё спокойно. Вот нагрузка:\n- **Процессор:** 1%\n- **Память:** 26%\n- **Диск:** 40%"));
            talk.put(new JSONObject().put("role", "user").put("text", "Удали старый отчёт"));
            talk.put(new JSONObject().put("role", "model").put("text", "Нужно разрешение.")
                    .put("confirm", new JSONArray().put(new JSONObject().put("id", "x1")
                            .put("text", "Удалить файл отчёт.docx?"))));
        }
        JSONArray due = new JSONArray();
        JSONArray upcoming = new JSONArray();
        if (reminders) {
            due.put(new JSONObject().put("id", 5).put("text", "Проверить почту").put("due", "02.12.2026 09:00")
                    .put("at", now - 60));
            upcoming.put(new JSONObject().put("id", 6).put("text", "Выключить компьютер")
                    .put("due", "02.12.2026 23:00").put("at", now + 60));
            for (int i = 0; i < 2; i++) { // серия: в списке одна строка
                upcoming.put(new JSONObject().put("id", 7 + i).put("text", "Зарядка").put("repeat", "daily")
                        .put("due", "03.12.2026 08:30").put("at", now + 86400 * (i + 1)).put("series", 3));
            }
        }
        return new JSONObject().put("chat", "c1").put("messages", talk).put("max_chats", 10)
                .put("chats", new JSONArray().put(new JSONObject().put("id", "c1").put("title", "Компьютер")
                        .put("updated", now)).put(new JSONObject().put("id", "c2").put("title", "Погода")
                        .put("updated", now - 5000)))
                .put("system", new JSONObject().put("cpu_percent", 1.2).put("ram_percent", 26).put("disk_percent", 40))
                .put("reminders", new JSONObject().put("due", due).put("upcoming", upcoming))
                .put("shelf", new JSONArray().put(new JSONObject().put("id", 1).put("name", "архив.zip")
                        .put("size", 5000).put("folder", "Downloads")))
                .put("permissions", new JSONObject().put("files", true).put("screen", false))
                .put("permission_titles", new JSONObject().put("files", "Файлы").put("screen", "Показ экрана ПК"))
                .put("pc_control", true).put("jarvis", "слушает");
    }

    // ---------- главная ----------

    @Test
    public void homeShowsRealLoad() throws Exception {
        open();
        assertTrue(shown("J.a.r.v.i.s."));
        assertTrue(shown("Компьютер в сети"));
        for (String value : new String[] {"1%", "26%", "40%"}) {
            assertTrue(value, shown(value));
        }
        assertTrue(shown("Выключить ПК"));
        assertFalse(shown("Включить ПК"));
        shot(main, "main");
    }

    @Test
    public void homeOfflineOffersPowerOn() throws Exception {
        status = 500;
        open();
        assertTrue(shown("Компьютер не в сети"));
        assertTrue(shown("Включить ПК"));
        assertFalse(shown("Выключить ПК"));
        assertFalse(shown("Нагрузка"));
        assertTrue(shown("Повторить"));
        shot(main, "main-offline");
        status = 200;
        click("Повторить");
        assertTrue(shown("Компьютер в сети"));
        assertTrue(shown("Выключить ПК"));
        assertFalse(shown("Повторить"));
    }

    @Test
    public void homeWithoutKeyOpensSettings() throws Exception {
        prefs.edit().remove("key").apply();
        open();
        Intent next = Shadows.shadowOf(main).getNextStartedActivity();
        assertEquals(SettingsActivity.class.getName(), next.getComponent().getClassName());
        assertTrue(shown("Приложение не настроено"));
        assertTrue(calls.isEmpty());
    }

    @Test
    public void shutdownOnlyAfterConfirmation() throws Exception {
        open();
        click("Выключить ПК");
        AlertDialog ask = (AlertDialog) ShadowDialog.getLatestDialog();
        assertTrue(ask.isShowing());
        assertEquals("Да, выключить", ask.getButton(AlertDialog.BUTTON_POSITIVE).getText().toString());
        assertEquals(0, count("POST /api/power"));
        shot(main, "shutdown", ask.getWindow().getDecorView());
        ask.getButton(AlertDialog.BUTTON_NEGATIVE).performClick();
        settle();
        assertEquals(0, count("POST /api/power"));
        click("Выключить ПК");
        ((AlertDialog) ShadowDialog.getLatestDialog()).getButton(AlertDialog.BUTTON_POSITIVE).performClick();
        settle();
        assertEquals(1, count("POST /api/power {\"action\":\"shutdown\"}"));
    }

    @Test
    public void emblemOpensTalk() throws Exception {
        open();
        described("Говорить с Jarvis").performClick();
        assertEquals(VoiceActivity.class.getName(),
                Shadows.shadowOf(main).getNextStartedActivity().getComponent().getClassName());
        VoiceActivity.open = false;
    }

    @Test
    public void screenButtonAsksMonitors() throws Exception {
        open();
        click("Экран ПК");
        assertEquals(1, count("GET /api/screen/monitors"));
    }

    @Test
    public void silenceButtonOnEveryTab() throws Exception {
        open();
        String[] tabs = {"Главная", "Файлы", "Задачи", "Память", "Чат"};
        for (int i = 0; i < tabs.length; i++) {
            described(tabs[i]).performClick();
            settle();
            described("Стоп озвучка").performClick();
            settle();
            assertEquals(tabs[i], i + 1, count("POST /api/tts/stop"));
        }
    }

    // ---------- меню ----------

    @Test
    public void menuAndBack() throws Exception {
        open();
        described("Файлы").performClick();
        assertTrue(shown("Проводник"));
        assertTrue(described("Файлы").isSelected());
        assertFalse(described("Главная").isSelected());
        described("Чат").performClick();
        assertNull("в чате меню нет", find("Задачи", true));
        main.onBackPressed();
        assertTrue("назад — туда, откуда пришли", shown("Проводник"));
        main.onBackPressed();
        assertTrue(shown("Нагрузка"));
        main.onBackPressed();
        assertTrue(main.isFinishing());
    }

    // ---------- чат ----------

    @Test
    public void chatShowsMessagesCardAndConfirm() throws Exception {
        tab("Чат");
        assertTrue(shown("Как себя чувствует компьютер?"));
        TextView value = (TextView) find("26%", false);
        assertEquals(Palette.RAM, value.getCurrentTextColor());
        assertTrue(shown("Удалить файл отчёт.docx?"));
        shot(main, "chat");
        click("Разрешить");
        assertEquals(1, count("POST /api/confirm {\"id\":\"x1\",\"approve\":true}"));
    }

    @Test
    public void chatShowsTaskCardAndControls() throws Exception {
        JSONObject task = new JSONObject().put("id", "t1").put("title", "Сравнить погоду").put("status", "running")
                .put("status_title", "выполняется").put("current", 1).put("done", 1).put("plan_version", 1)
                .put("stopping", "").put("reason", "").put("question", "")
                .put("steps", new JSONArray().put(new JSONObject().put("title", "Погода в Москве").put("status", "done"))
                        .put(new JSONObject().put("title", "Погода в Казани").put("status", "pending")))
                .put("actions", new JSONArray().put("pause").put("cancel"))
                .put("budget", new JSONObject().put("model", 3).put("model_max", 16).put("tools", 2).put("tools_max", 30));
        state = new JSONObject(state).put("tasks", new JSONArray().put(task)).toString();
        tab("Чат");
        assertTrue(shown("Сравнить погоду"));
        assertTrue(shown("▸  Погода в Казани"));
        assertTrue(shown("Шагов выполнено: 1 из 2"));
        shot(main, "chat-task");
        click("Пауза");
        assertEquals(1, count("POST /api/tasks/t1/pause"));
        click("Отменить");
        assertEquals(0, count("POST /api/tasks/t1/cancel")); // сначала вопрос
        ((AlertDialog) ShadowDialog.getLatestDialog()).getButton(AlertDialog.BUTTON_POSITIVE).performClick();
        settle();
        assertEquals(1, count("POST /api/tasks/t1/cancel"));
    }

    @Test
    public void taskQuestionIsAnsweredWithItsNumber() throws Exception {
        JSONObject task = new JSONObject().put("id", "t2").put("title", "Погода").put("status", "waiting_input")
                .put("status_title", "ждёт ответа").put("done", 0).put("plan_version", 1).put("stopping", "")
                .put("reason", "").put("question", "Какой город?").put("question_id", 2)
                .put("steps", new JSONArray().put(new JSONObject().put("title", "Город").put("status", "pending")))
                .put("actions", new JSONArray().put("input").put("cancel"));
        state = new JSONObject(state).put("tasks", new JSONArray().put(task)).toString();
        tab("Чат");
        assertTrue(shown("Какой город?"));
        edit("Ваш ответ").setText("Казань");
        click("Ответить");
        assertEquals(1, count("POST /api/tasks/t2/input {\"text\":\"Казань\",\"question\":2}"));
    }

    @Test
    public void chatSendsOnlyByButton() throws Exception {
        tab("Чат");
        edit("Напишите Jarvis").setText("Привет");
        settle();
        assertEquals(0, count("POST /api/chat"));
        described("Отправить").performClick();
        settle();
        assertEquals(1, count("POST /api/chat"));
        assertTrue(last("POST /api/chat").contains("\"message\":\"Привет\""));
        assertEquals("", edit("Напишите Jarvis").getText().toString());
    }

    @Test
    public void chipsSendNothing() throws Exception {
        open();
        described("Чат").performClick();
        assertFalse("папки ещё не известны", shown("Открой Assistant"));
        main.onBackPressed();
        described("Файлы").performClick();
        settle();
        described("Чат").performClick();
        click("Открой Assistant");
        assertEquals("Открой Assistant", edit("Напишите Jarvis").getText().toString());
        click("Новая задача");
        assertEquals("набранное не затирается", "Открой Assistant", edit("Напишите Jarvis").getText().toString());
        edit("Напишите Jarvis").setText("");
        click("Новая задача");
        assertEquals("Напомни мне ", edit("Напишите Jarvis").getText().toString());
        assertEquals(0, count("POST /api/chat"));
        click("Покажи экран");
        assertEquals(1, count("GET /api/screen/monitors"));
        assertEquals(0, count("POST /api/chat"));
    }

    @Test
    public void emptyChatListsOldOnes() throws Exception {
        state = state(false, false).toString();
        tab("Чат");
        described("Новый чат и прежние чаты").performClick();
        settle();
        assertTrue(shown("Привет! Я — J.a.r.v.i.s. Чем могу помочь?"));
        assertTrue(shown("Погода"));
        shot(main, "chat-new");
        described("Удалить чат «Погода»").performClick();
        assertEquals(0, count("DELETE /api/chats"));
        ((AlertDialog) ShadowDialog.getLatestDialog()).getButton(AlertDialog.BUTTON_POSITIVE).performClick();
        settle();
        assertEquals(1, count("DELETE /api/chats/c2"));
    }

    @Test
    public void chatErrorIsShown() throws Exception {
        status = 500;
        tab("Чат");
        assertTrue(shown("Повторить"));
        shot(main, "chat-offline");
    }

    // ---------- файлы ----------

    @Test
    public void filesListSearchAndSelect() throws Exception {
        tab("Файлы");
        assertTrue(shown("Assistant"));
        assertTrue(shown("2 папки"));
        assertFalse(shown("true"));
        shot(main, "files");
        int before = count("GET /api/browse");
        edit("Найти файл или папку").setText("ДОК");
        settle();
        assertTrue(shown("Документы"));
        assertFalse(shown("Assistant"));
        assertTrue(shown("1 папка"));
        assertEquals("поиск по папкам без запросов", before, count("GET /api/browse"));
        click("Документы");
        assertTrue(shown("план.pdf"));
        assertEquals("", edit("Найти файл или папку").getText().toString());
        click("кино.mp4");
        assertFalse(shown("Скачать"));
        assertTrue(ShadowToast.getTextOfLatestToast().contains("не передаётся"));
        click("план.pdf");
        assertTrue(shown("Скачать"));
        shot(main, "files-folder");
        click("Сбросить");
        assertFalse(shown("Скачать"));
        edit("Найти файл или папку").setText("план");
        settle();
        assertTrue(last("GET /api/browse").contains("root=1"));
        assertTrue(last("GET /api/browse").contains("query=%D0%BF%D0%BB%D0%B0%D0%BD"));
        main.onBackPressed();
        settle();
        assertTrue(shown("Assistant"));
    }

    @Test
    public void filesRecentAndRefresh() throws Exception {
        tab("Файлы");
        int before = count("GET /api/browse");
        described("Обновить список").performClick();
        settle();
        assertEquals(before + 1, count("GET /api/browse"));
        click("Недавние");
        assertTrue(shown("архив.zip"));
        assertFalse(shown("Assistant"));
        shot(main, "files-recent");
        click("Проводник");
        assertTrue(shown("Assistant"));
        assertFalse(shown("архив.zip"));
    }

    // ---------- задачи ----------

    @Test
    public void tasksShowNextAndSchedule() throws Exception {
        tab("Задачи");
        assertTrue(shown("Следующая"));
        assertTrue(shown("Расписание"));
        assertTrue(shown("Пора"));
        assertEquals("серия — одной строкой", 1, views("Зарядка").size());
        assertEquals("карточка и строка", 2, views("Выключить компьютер").size());
        shot(main, "tasks");
        float density = main.getResources().getDisplayMetrics().density;
        assertEquals("кнопки карточки", 46, find("Изменить время", false).getHeight() / density, 1);
        int[] at = new int[2];
        find("Добавить голосом", false).getLocationInWindow(at);
        assertTrue("всё помещается на экран", at[1] / density < 700);
    }

    @Test
    public void tasksChangeTimeOnlyFillsChat() throws Exception {
        tab("Задачи");
        click("Изменить время");
        assertEquals("Перенеси напоминание «Выключить компьютер» на ",
                edit("Напишите Jarvis").getText().toString());
        assertEquals(0, count("POST "));
    }

    @Test
    public void tasksCancelAsks() throws Exception {
        tab("Задачи");
        click("Отменить задачу");
        assertEquals(0, count("POST /api/reminders"));
        ((AlertDialog) ShadowDialog.getLatestDialog()).getButton(AlertDialog.BUTTON_POSITIVE).performClick();
        settle();
        assertEquals(1, count("POST /api/reminders/6/done"));
        click("Зарядка");
        assertEquals(0, count("POST /api/reminders/7"));
        ((AlertDialog) ShadowDialog.getLatestDialog()).getButton(AlertDialog.BUTTON_POSITIVE).performClick();
        settle();
        assertEquals("вся серия", 1, count("POST /api/reminders/7/cancel"));
    }

    @Test
    public void tasksDueIsMarkedDone() throws Exception {
        tab("Задачи");
        click("Проверить почту");
        assertEquals(1, count("POST /api/reminders/5/done"));
        for (View view : all(root())) { // сервер выдуманный и строку не убрал: отметка не должна остаться ложной
            assertFalse(view instanceof CheckBox && ((CheckBox) view).isChecked());
        }
    }

    @Test
    public void tasksEmpty() throws Exception {
        state = state(false, false).toString();
        tab("Задачи");
        assertTrue(shown("Напоминаний нет"));
        assertFalse(shown("Следующая"));
        shot(main, "tasks-empty");
        click("Написать в чат");
        assertEquals("Напомни мне ", edit("Напишите Jarvis").getText().toString());
    }

    @Test
    public void alertsAreShownOnce() throws Exception {
        JSONObject data = state(false, false);
        state = new JSONObject(data.toString()).put("alerts", new JSONArray().put(alert(5, "старый"))).toString();
        open();
        assertNull("при первом запуске прежнее не показывается", ShadowToast.getLatestToast());
        state = new JSONObject(data.toString()).put("alerts", new JSONArray().put(alert(5, "старый"))
                .put(alert(9, "Температура видеокарты 85°."))).toString();
        for (int i = 0; i < 2; i++) {
            Shadows.shadowOf(Looper.getMainLooper()).idleFor(java.time.Duration.ofSeconds(5));
            settle();
        }
        assertEquals("Температура видеокарты 85°.", ShadowToast.getTextOfLatestToast());
        assertEquals("ровно один раз", 1, ShadowToast.shownToastCount());
    }

    private static JSONObject alert(long id, String text) throws Exception {
        return new JSONObject().put("id", id).put("text", text).put("at", 0);
    }

    // ---------- «Слушаю» ----------

    private VoiceActivity talk;

    private volatile int sound = 10; // громкость выдуманного микрофона

    private ActivityController<VoiceActivity> talkScreen() throws Exception {
        ShadowAudioRecord.setSource(new ShadowAudioRecord.AudioRecordSource() {
            @Override
            public int readInShortArray(short[] buffer, int from, int count, boolean blocking) {
                try {
                    Thread.sleep(20); // настоящий микрофон тоже отдаёт звук не быстрее, чем он звучит
                } catch (InterruptedException e) {
                    return -1;
                }
                for (int i = 0; i < count; i++) {
                    buffer[from + i] = (short) (i % 2 == 0 ? sound : -sound);
                }
                return count;
            }
        });
        Shadows.shadowOf(RuntimeEnvironment.getApplication()).grantPermissions(Manifest.permission.RECORD_AUDIO);
        ActivityController<VoiceActivity> voice = Robolectric.buildActivity(VoiceActivity.class);
        voice.create().start().resume().visible();
        talk = voice.get();
        return voice;
    }

    private static Object field(Object owner, String name) throws Exception {
        java.lang.reflect.Field field = owner.getClass().getDeclaredField(name);
        field.setAccessible(true);
        return field.get(owner);
    }

    @Test
    public void listenScreen() throws Exception {
        ActivityController<VoiceActivity> voice = talkScreen();
        Emblem emblem = (Emblem) field(talk, "emblem");
        assertEquals(Emblem.LISTENING, emblem.state());
        assertTrue(in(talk, "Слушаю"));
        assertTrue(in(talk, "Готово"));
        shot(talk, "listen");
        touchTargets(talk);
        for (View view : all(talk.getWindow().getDecorView())) {
            if ("Отменить".contentEquals(view.getContentDescription() == null ? "" : view.getContentDescription())) {
                view.performClick();
            }
        }
        assertTrue(talk.isFinishing());
        voice.pause().stop().destroy();
    }

    @Test
    public void listenDoneSendsWithoutPause() throws Exception {
        ActivityController<VoiceActivity> voice = talkScreen();
        View done = (View) ((View) field(talk, "doneButton")).getParent();
        settle();
        assertNotNull("микрофон слушает", field(talk, "capture"));
        done.performClick();
        settle();
        assertTrue(in(talk, "Пока ничего не слышно. Скажите и нажмите «Готово»."));
        assertEquals("тишина не отправляется", 0, count("POST /api/voice"));
        sound = 4000;
        Thread.sleep(800);
        assertEquals("без нажатия и паузы не отправляется", 0, count("POST /api/voice"));
        done.performClick();
        for (int i = 0; i < 20 && count("POST /api/voice") == 0; i++) {
            settle();
        }
        assertEquals(1, count("POST /api/voice"));
        assertNull("микрофон отпущен", field(talk, "capture"));
        voice.pause().stop().destroy();
    }

    private static void set(Object owner, String name, Object value) throws Exception {
        java.lang.reflect.Field field = owner.getClass().getDeclaredField(name);
        field.setAccessible(true);
        field.set(owner, value);
    }

    private void call(String name) throws Exception {
        java.lang.reflect.Method method = VoiceActivity.class.getDeclaredMethod(name);
        method.setAccessible(true);
        method.invoke(talk);
    }

    /** Ответ звучит: так же, как после события синтезатора onStart. */
    private void speaking() throws Exception {
        settle();
        call("stopCapture");
        set(talk, "follow", true);
        set(talk, "speaking", true);
        call("next");
        call("startBarge");
    }

    @Test
    public void bargeInStopsSpeechAndSendsNothing() throws Exception {
        ActivityController<VoiceActivity> voice = talkScreen();
        speaking();
        assertNotNull("слушает, не перебьют ли", field(talk, "barge"));
        assertNull("обычный микрофон выключен", field(talk, "capture"));
        Thread.sleep(900);
        Shadows.shadowOf(Looper.getMainLooper()).idle();
        assertEquals("тишина не перебивает", true, field(talk, "speaking"));
        sound = 8000;
        for (int i = 0; i < 30 && (Boolean) field(talk, "speaking"); i++) {
            Thread.sleep(50);
            Shadows.shadowOf(Looper.getMainLooper()).idle();
        }
        sound = 10;
        assertEquals("замолчал", false, field(talk, "speaking"));
        assertNull(field(talk, "barge"));
        settle();
        assertEquals("тем же путём, что «стоп»", 1, count("POST /api/tts/stop"));
        assertEquals("речь поверх ответа не отправляется", 0, count("POST /api/voice"));
        VoiceCapture capture = (VoiceCapture) field(talk, "capture");
        assertNotNull("слушает заново", capture);
        assertEquals("окно продолжения", 8 * 50, field(capture, "silenceFrames"));
        voice.pause().stop().destroy();
    }

    @Test
    public void bargeInCanBeSwitchedOff() throws Exception {
        prefs.edit().putBoolean("bargeIn", false).apply();
        ActivityController<VoiceActivity> voice = talkScreen();
        speaking();
        assertNull(field(talk, "barge"));
        assertEquals(true, field(talk, "speaking"));
        voice.pause().stop().destroy();
    }

    @Test
    public void bargeInNeverListensWithMicrophoneOffOrAfterLeaving() throws Exception {
        ActivityController<VoiceActivity> voice = talkScreen();
        speaking();
        assertNotNull(field(talk, "barge"));
        set(talk, "micOn", false);
        call("next");
        assertNull("микрофон выключили", field(talk, "barge"));
        call("startBarge");
        assertNull(field(talk, "barge"));
        set(talk, "micOn", true);
        speaking();
        voice.pause();
        assertNull("ушли с экрана", field(talk, "barge"));
        assertEquals(false, field(talk, "speaking"));
        voice.resume();
        settle();
        assertNull("сам микрофон не включился", field(talk, "capture"));
        voice.stop().destroy();
    }

    @Test
    public void bargeInKeepsConfirmationForButton() throws Exception {
        ActivityController<VoiceActivity> voice = talkScreen();
        java.lang.reflect.Method ask = VoiceActivity.class.getDeclaredMethod("ask", JSONObject.class);
        ask.setAccessible(true);
        ask.invoke(talk, new JSONObject().put("id", "a1").put("text", "Выключить компьютер?"));
        speaking();
        Thread.sleep(900);
        sound = 8000;
        for (int i = 0; i < 40 && (Boolean) field(talk, "speaking"); i++) {
            Thread.sleep(50);
            Shadows.shadowOf(Looper.getMainLooper()).idle();
        }
        settle();
        assertEquals("замолчал", false, field(talk, "speaking"));
        assertEquals(Emblem.CONFIRM, ((Emblem) field(talk, "emblem")).state());
        assertNull(field(talk, "capture"));
        assertNull(field(talk, "barge"));
        assertEquals(0, count("POST /api/confirm"));
        voice.pause().stop().destroy();
    }

    @Test
    public void followUpWindowClosesWithSilence() throws Exception {
        state = new JSONObject(state).put("voice", new JSONObject().put("follow_up", 3)).toString();
        open();
        assertEquals(3, prefs.getInt("followUp", 0));
        ActivityController<VoiceActivity> voice = talkScreen();
        settle();
        assertEquals("первой фразы ждёт долго", 30 * 50, field(field(talk, "capture"), "silenceFrames"));
        call("stopCapture");
        set(talk, "follow", true);
        call("listen");
        assertEquals(3 * 50, field(field(talk, "capture"), "silenceFrames"));
        for (int i = 0; i < 100 && field(talk, "capture") != null; i++) {
            Thread.sleep(50);
            Shadows.shadowOf(Looper.getMainLooper()).idle();
        }
        assertEquals(Emblem.OFF, ((Emblem) field(talk, "emblem")).state());
        settle();
        assertNull("сам не включился", field(talk, "capture"));
        ((View) field(talk, "emblem")).performClick();
        settle();
        assertEquals("после касания — снова долго", 30 * 50, field(field(talk, "capture"), "silenceFrames"));
        voice.pause().stop().destroy();
    }

    @Test
    public void listenLeavingTurnsMicrophoneOff() throws Exception {
        ActivityController<VoiceActivity> voice = talkScreen();
        voice.pause().stop().start().resume();
        settle();
        assertEquals(Emblem.OFF, ((Emblem) field(talk, "emblem")).state());
        assertTrue(in(talk, "Включить"));
        shot(talk, "listen-off");
        ((View) ((View) field(talk, "doneButton")).getParent()).performClick();
        assertEquals(Emblem.LISTENING, ((Emblem) field(talk, "emblem")).state());
        voice.pause().stop().destroy();
    }

    @Test
    public void listenConfirmOnlyByButton() throws Exception {
        ActivityController<VoiceActivity> voice = talkScreen();
        java.lang.reflect.Method send = VoiceActivity.class.getDeclaredMethod("send", byte[].class);
        send.setAccessible(true);
        send.invoke(talk, new Object[] {new byte[44]});
        assertEquals(Emblem.THINKING, ((Emblem) field(talk, "emblem")).state());
        for (int i = 0; i < 50 && (Boolean) field(talk, "busy"); i++) {
            settle();
        }
        if ((Boolean) field(talk, "speaking")) {
            ((View) field(talk, "emblem")).performClick();
        }
        settle();
        assertTrue(in(talk, "Выключи компьютер в одиннадцать вечера."));
        assertEquals(Emblem.CONFIRM, ((Emblem) field(talk, "emblem")).state());
        assertNull("микрофон выключен", field(talk, "capture"));
        View done = (View) ((View) field(talk, "doneButton")).getParent();
        assertFalse("«Готово» ничего не подтверждает", done.isEnabled());
        ((View) field(talk, "emblem")).performClick();
        settle();
        assertEquals(0, count("POST /api/confirm"));
        shot(talk, "listen-confirm");
        voice.pause().stop().destroy();
    }

    @Test
    public void listenButtonNames() {
        assertEquals("Готово", VoiceActivity.doneLabel(Emblem.LISTENING));
        assertEquals("Перебить", VoiceActivity.doneLabel(Emblem.SPEAKING));
        assertEquals("", VoiceActivity.doneLabel(Emblem.CONFIRM));
        assertEquals("Включить", VoiceActivity.doneLabel(Emblem.ERROR));
    }

    @Test
    public void emblemDrawsEveryState() {
        Activity host = Robolectric.buildActivity(Activity.class).setup().get();
        Emblem emblem = new Emblem(host);
        emblem.layout(0, 0, 600, 600);
        int[] middle = new int[Emblem.ERROR + 1];
        for (int i = Emblem.IDLE; i <= Emblem.ERROR; i++) {
            emblem.setState(i);
            emblem.setLoudness(1);
            Bitmap bitmap = Bitmap.createBitmap(600, 600, Bitmap.Config.ARGB_8888);
            emblem.draw(new Canvas(bitmap));
            middle[i] = bitmap.getPixel(300, 340);
            assertEquals("середина сферы непрозрачна, состояние " + i, 0xFF, middle[i] >>> 24);
        }
        // Состояние видно по цвету ядра: ожидание синее, подтверждение янтарное, ошибка красная.
        assertTrue("ожидание синее", (middle[Emblem.IDLE] & 0xFF) > ((middle[Emblem.IDLE] >> 16) & 0xFF));
        assertTrue("подтверждение янтарное", ((middle[Emblem.CONFIRM] >> 16) & 0xFF) > (middle[Emblem.CONFIRM] & 0xFF));
        assertTrue("ошибка красная", ((middle[Emblem.ERROR] >> 16) & 0xFF) > (middle[Emblem.ERROR] & 0xFF));
        assertFalse("анимация выключена в телефоне", Emblem.moving(Emblem.LISTENING, false));
        assertFalse("анимация выключена в телефоне: и в ожидании", Emblem.moving(Emblem.IDLE, false));
        assertFalse("без связи и с выключенным микрофоном сфера стоит", Emblem.moving(Emblem.OFF, true));
        assertTrue("в ожидании сфера медленно дышит", Emblem.moving(Emblem.IDLE, true));
        assertTrue(Emblem.moving(Emblem.LISTENING, true));
    }

    // ---------- остальные экраны ----------

    @Test
    public void settingsScreen() throws Exception {
        ActivityController<SettingsActivity> screen = Robolectric.buildActivity(SettingsActivity.class).setup();
        settle();
        assertTrue(in(screen.get(), "Показ экрана ПК"));
        shot(screen.get(), "settings");
        screen.pause().stop().destroy();
    }

    @Test
    public void shareScreenSendsOnlyByButton() throws Exception {
        Intent intent = new Intent(Intent.ACTION_SEND).putExtra(Intent.EXTRA_TEXT, "Текст https://example.com/a");
        ActivityController<ShareActivity> screen = Robolectric.buildActivity(ShareActivity.class, intent).setup();
        settle();
        assertTrue(in(screen.get(), "Пересказать"));
        assertEquals(0, count("POST "));
        shot(screen.get(), "share");
        screen.pause().stop().destroy();
    }

    @Test
    public void brandingInPackage() throws Exception {
        Application app = RuntimeEnvironment.getApplication();
        PackageManager packages = app.getPackageManager();
        assertEquals("J.a.r.v.i.s.", packages.getApplicationLabel(app.getApplicationInfo()).toString());
        for (int weight = 400; weight <= 700; weight += 100) {
            Typeface face = Fonts.plex(app, weight);
            assertNotNull(face);
            assertFalse("шрифт не загрузился", face.equals(Typeface.DEFAULT) || face.equals(Typeface.DEFAULT_BOLD));
            app.getAssets().open("fonts/IBMPlexSans-" + weight + ".ttf").close();
        }
        for (int weight = 500; weight <= 700; weight += 100) {
            app.getAssets().open("fonts/Tektur-" + weight + ".ttf").close();
            assertNotNull(Fonts.tektur(app, weight));
        }
        android.graphics.drawable.Drawable icon = app.getDrawable(app.getApplicationInfo().icon);
        Bitmap bitmap = Bitmap.createBitmap(216, 216, Bitmap.Config.ARGB_8888);
        icon.setBounds(0, 0, 216, 216);
        icon.draw(new Canvas(bitmap));
        save(bitmap, "icon");
        assertEquals(0xFF, bitmap.getPixel(108, 10) >>> 24);
    }

    // ---------- JARVIS Vision ----------

    private static byte[] png(int color) {
        Bitmap bitmap = Bitmap.createBitmap(64, 48, Bitmap.Config.ARGB_8888);
        bitmap.eraseColor(color);
        java.io.ByteArrayOutputStream out = new java.io.ByteArrayOutputStream();
        bitmap.compress(Bitmap.CompressFormat.PNG, 100, out);
        return out.toByteArray();
    }

    private void vision(boolean allowed) throws Exception {
        JSONObject data = new JSONObject(state);
        data.getJSONObject("permissions").put("vision", allowed);
        state = data.toString();
    }

    private Attachments attachments() throws Exception {
        java.lang.reflect.Field field = MainActivity.class.getDeclaredField("attachments");
        field.setAccessible(true);
        return (Attachments) field.get(main);
    }

    @Test
    public void imageGoesOnlyWithTypedMessage() throws Exception {
        vision(true);
        tab("Чат");
        attachments().add(png(0xFF2468D8), "gallery");
        settle();
        assertEquals(1, count("POST /api/vision/attachments?session_id=c1&source=gallery"));
        assertNotNull(find("Вложение 1", true));
        assertNotNull(find("Убрать вложение 1", true));
        shot(main, "chat-attach");
        described("Отправить").performClick(); // без вопроса — не отправляется
        settle();
        assertEquals(0, count("POST /api/vision/chat"));
        assertEquals("Напишите вопрос к изображению.", ShadowToast.getTextOfLatestToast());
        edit("Напишите Jarvis").setText("Что на фото?");
        described("Отправить").performClick();
        settle();
        assertEquals(1, count("POST /api/vision/chat"));
        assertTrue(last("POST /api/vision/chat").contains("\"attachments\":[\"img1\"]"));
        assertTrue(last("POST /api/vision/chat").contains("\"message\":\"Что на фото?\""));
        assertEquals(0, count("POST /api/chat"));
        assertNull(find("Вложение 1", true)); // ушло с сообщением
    }

    @Test
    public void removedAttachmentIsDeletedAndTextGoesAsUsual() throws Exception {
        vision(true);
        tab("Чат");
        attachments().add(png(0xFF2468D8), "camera");
        settle();
        described("Убрать вложение 1").performClick();
        settle();
        assertEquals(1, count("DELETE /api/vision/attachments/img1?session_id=c1"));
        edit("Напишите Jarvis").setText("Привет");
        described("Отправить").performClick();
        settle();
        assertEquals(1, count("POST /api/chat"));
        assertEquals(0, count("POST /api/vision/chat"));
    }

    @Test
    public void attachExplainsPermissionAndOldServer() throws Exception {
        tab("Чат"); // в state прежнего сервера права vision нет
        described("Прикрепить изображение").performClick();
        settle();
        assertTrue(ShadowToast.getTextOfLatestToast().contains("старой версии"));
        controller.pause().stop().destroy();
        vision(false);
        tab("Чат");
        described("Прикрепить изображение").performClick();
        settle();
        assertTrue(ShadowToast.getTextOfLatestToast().contains("выключено"));
        assertEquals(0, count("POST /api/vision"));
        assertNull(ShadowDialog.getLatestDialog() == null ? null
                : ((AlertDialog) ShadowDialog.getLatestDialog()).isShowing() ? "диалог" : null);
    }

    @Test
    public void firstAttachShowsNoticeThenChoice() throws Exception {
        vision(true);
        tab("Чат");
        described("Прикрепить изображение").performClick();
        settle();
        AlertDialog notice = (AlertDialog) ShadowDialog.getLatestDialog();
        assertTrue(in(notice, "Gemini"));
        shot(main, "vision-notice", notice.getWindow().getDecorView());
        notice.getButton(AlertDialog.BUTTON_POSITIVE).performClick();
        settle();
        AlertDialog choice = (AlertDialog) ShadowDialog.getLatestDialog();
        assertTrue(in(choice, "Выбрать из галереи"));
        assertTrue(in(choice, "Сделать фото"));
        assertTrue(prefs.getBoolean("vision_notice", false));
        assertEquals(0, count("POST /api/vision"));
    }

    @Test
    public void chatShowsImagesWithStatus() throws Exception {
        JSONObject data = new JSONObject(state);
        JSONArray talk = data.getJSONArray("messages");
        talk.put(new JSONObject().put("role", "user").put("text", "Что на скриншоте?").put("images", new JSONArray()
                .put(new JSONObject().put("id", "img7").put("number", 1).put("source", "gallery").put("status", "sent"))
                .put(new JSONObject().put("id", "old2").put("number", 2).put("source", "screen").put("status", "expired"))));
        talk.put(new JSONObject().put("role", "model").put("text", "На скриншоте ошибка **TypeError**."));
        state = data.toString();
        tab("Чат");
        assertTrue(shown("Изображение 1"));
        assertTrue(shown("Изображение 2 · снимок экрана · срок хранения истёк"));
        assertEquals(1, count("GET /api/vision/attachments/img7?session_id=c1"));
        assertEquals(0, count("GET /api/vision/attachments/old2"));
        shot(main, "chat-images");
        described("Изображение 1: открыть крупно");
    }

    @Test
    public void shareImageAttachesOnlyByButton() throws Exception {
        Application app = RuntimeEnvironment.getApplication();
        Robolectric.setupContentProvider(PhotoProvider.class, PhotoProvider.AUTHORITY);
        try (FileOutputStream out = new FileOutputStream(PhotoProvider.file(app))) {
            out.write(png(0xFF43D9A3));
        }
        Intent intent = new Intent(Intent.ACTION_SEND).setType("image/png")
                .putExtra(Intent.EXTRA_STREAM, PhotoProvider.uri());
        ActivityController<ShareActivity> screen = Robolectric.buildActivity(ShareActivity.class, intent).setup();
        settle();
        assertTrue(in(screen.get(), "Прикрепить в чат"));
        assertEquals(0, count("POST "));
        shot(screen.get(), "share-image");
        View button = null;
        for (View view : all(screen.get().getWindow().getDecorView())) {
            if (view instanceof TextView && "Прикрепить в чат".contentEquals(((TextView) view).getText())) {
                button = view;
            }
        }
        button.performClick();
        for (int i = 0; i < 40 && Shadows.shadowOf(screen.get()).peekNextStartedActivity() == null; i++) {
            settle();
        }
        Intent next = Shadows.shadowOf(screen.get()).getNextStartedActivity();
        StringBuilder seen = new StringBuilder();
        for (View view : all(screen.get().getWindow().getDecorView())) {
            if (view instanceof TextView) {
                seen.append(((TextView) view).getText()).append(" | ");
            }
        }
        assertNotNull(seen.toString(), next);
        assertEquals(MainActivity.class.getName(), next.getComponent().getClassName());
        assertTrue(next.getBooleanExtra(MainActivity.SHARED_IMAGES, false));
        assertEquals(1, ShareActivity.folder(app).listFiles().length);
        assertEquals(0, count("POST ")); // на ПК — только из чата
        screen.pause().stop().destroy();
        for (File file : ShareActivity.folder(app).listFiles()) {
            file.delete();
        }
    }

    @Test
    public void shareIgnoresNonContentImages() throws Exception {
        Intent intent = new Intent(Intent.ACTION_SEND).setType("image/png")
                .putExtra(Intent.EXTRA_STREAM, android.net.Uri.parse("file:///data/data/app.jarvis.remote/x.png"));
        ActivityController<ShareActivity> screen = Robolectric.buildActivity(ShareActivity.class, intent).setup();
        settle();
        assertFalse(in(screen.get(), "Прикрепить в чат"));
        screen.pause().stop().destroy();
    }

    @Test(expected = java.io.FileNotFoundException.class)
    public void cameraProviderServesOnlyItsFile() throws Exception {
        PhotoProvider provider = Robolectric.setupContentProvider(PhotoProvider.class, PhotoProvider.AUTHORITY);
        provider.openFile(android.net.Uri.parse("content://" + PhotoProvider.AUTHORITY + "/../shared_prefs/settings.xml"),
                "r");
    }

    // ---------- интеграции ----------

    private static final String INTEGRATIONS = "{\"available\":true,\"local\":false,\"google_configured\":true,"
            + "\"items\":[{\"id\":\"google\",\"title\":\"Google\",\"status\":\"connected\",\"status_title\":\"подключено\","
            + "\"account\":\"iv***@gmail.com\",\"cached\":2,\"capabilities\":["
            + "{\"permission\":\"gmail_read\",\"title\":\"Читать письма\",\"granted\":true,\"allowed\":true},"
            + "{\"permission\":\"gmail_send\",\"title\":\"Отправлять письма (всегда кнопкой)\",\"changes\":true,"
            + "\"granted\":true,\"allowed\":false},"
            + "{\"permission\":\"drive_write\",\"title\":\"Создавать папки и загружать файлы\",\"changes\":true,"
            + "\"granted\":false,\"allowed\":false}]},"
            + "{\"id\":\"github\",\"title\":\"GitHub\",\"status\":\"not_connected\",\"status_title\":\"не подключено\","
            + "\"repos\":[],\"capabilities\":[{\"permission\":\"github_read\",\"title\":\"Читать выбранные репозитории\","
            + "\"granted\":false,\"allowed\":false}]},"
            + "{\"id\":\"mcp\",\"title\":\"MCP\",\"status\":\"connected\",\"status_title\":\"подключено\",\"capabilities\":["
            + "{\"permission\":\"mcp\",\"title\":\"Инструменты подключённых MCP-серверов\",\"granted\":true,\"allowed\":true}],"
            + "\"servers\":[{\"id\":\"demo\",\"title\":\"Тестовый MCP\",\"transport\":\"stdio\",\"enabled\":true,"
            + "\"tools\":[{\"name\":\"echo\",\"about\":\"Повторяет текст\",\"enabled\":true,\"read\":true},"
            + "{\"name\":\"wipe\",\"about\":\"Только чтение!\",\"enabled\":false,\"changed\":true}]},"
            + "{\"id\":\"shell\",\"title\":\"Запрещённый\",\"transport\":\"stdio\",\"enabled\":false,"
            + "\"problem\":\"«cmd.exe» не запускается как MCP-сервер\",\"tools\":[]}]}]}";

    private boolean controlManual;
    private static final String CONTROL = "{\"active\":true,\"halted\":false,\"manual\":false,"
            + "\"goal\":\"включи тёмную тему\",\"app\":\"Параметры\",\"last\":\"нажал «Персонализация»\","
            + "\"observed\":\"окно «Параметры»\",\"task\":null,\"recording\":null,\"screen\":false,"
            + "\"remote\":true}";

    @Test
    public void controlScreenWatchesAndTakesOverOnlyByButton() throws Exception {
        ActivityController<ControlActivity> screen = Robolectric.buildActivity(ControlActivity.class).setup();
        settle();
        Activity activity = screen.get();
        assertTrue(count("GET /api/control") >= 1);
        assertTrue(in(activity, "Jarvis · действует"));
        assertTrue(in(activity, "Цель: включи тёмную тему"));
        assertTrue("без права screen кадры не просим", count("GET /api/control/frame") == 0);
        assertTrue(in(activity, "Управлять"));
        shot(activity, "control");
        View takeover = null;
        for (View view : all(activity.getWindow().getDecorView())) {
            if (view instanceof TextView && "Перехватить".contentEquals(((TextView) view).getText())) {
                takeover = view;
            }
        }
        assertNotNull(takeover);
        takeover.performClick();
        settle();
        assertEquals(1, count("POST /api/control/takeover"));
        assertTrue("после перехвата — режим управления", in(activity, "Только смотреть"));
        assertTrue(in(activity, "Вернуть Jarvis"));
        assertEquals("сам экран нажатий не шлёт", 0, count("POST /api/control/input"));
        screen.pause().stop().destroy();
    }

    @Test
    public void integrationsScreenTogglesOnlyCapabilities() throws Exception {
        ActivityController<IntegrationsActivity> screen = Robolectric.buildActivity(IntegrationsActivity.class).setup();
        settle();
        Activity activity = screen.get();
        assertTrue(in(activity, "Google"));
        assertTrue(in(activity, "подключено · iv***@gmail.com"));
        assertTrue("подключение — только на ПК",
                in(activity, "Подключить можно только в окне Jarvis на самом компьютере: раздел «Интеграции»."));
        assertTrue(in(activity, "Изменился после вашего согласия: выключен, пока не включите снова."));
        assertTrue(in(activity, "«cmd.exe» не запускается как MCP-сервер"));
        android.widget.Switch send = null;
        android.widget.Switch drive = null;
        for (View view : all(activity.getWindow().getDecorView())) {
            if (view instanceof android.widget.Switch) {
                String text = ((TextView) view).getText().toString();
                if (text.equals("Отправлять письма (всегда кнопкой)")) {
                    send = (android.widget.Switch) view;
                } else if (text.startsWith("Создавать папки и загружать файлы")) {
                    drive = (android.widget.Switch) view;
                }
            }
        }
        assertNotNull("«кнопкой» не повторяется в названии", send);
        assertNotNull(drive);
        assertFalse("без доступа сервиса переключатель не включить", drive.isEnabled());
        assertTrue("выданный доступ можно включить", send.isEnabled());
        assertFalse(send.isChecked());
        shot(activity, "integrations");
        // PATCH на JVM (HttpURLConnection) не отправить, на Android он работает: сеть проверяет test_integrations.py.
        assertEquals("кроме загрузки состояния, экран сам ничего не шлёт", 0, count("POST "));
        screen.pause().stop().destroy();
    }

    // ---------- автоматизации и уведомления ----------

    private static final String AUTOMATIONS = "{\"enabled\":true,\"usage\":{\"model\":3,\"model_max\":40,"
            + "\"tasks\":1,\"tasks_max\":10,\"web\":5,\"web_max\":100},\"automations\":[{\"id\":\"a1\","
            + "\"title\":\"Новости ИИ\",\"request\":\"Каждый понедельник собирай новости\",\"kind\":\"task\","
            + "\"kind_title\":\"сложная задача (Gemini)\",\"what\":\"Собери новости об ИИ\","
            + "\"when\":\"каждую неделю, пн в 09:00\",\"tz\":\"local\",\"status\":\"active\","
            + "\"status_title\":\"включена\",\"reason\":\"\",\"next_at\":1796800000,\"version\":2,"
            + "\"consent\":{\"by\":\"button\",\"at\":1796200000},\"chat_id\":\"auto-a1\","
            + "\"form\":{\"kind\":\"task\",\"title\":\"Новости ИИ\",\"goal\":\"Собери новости об ИИ\","
            + "\"every\":\"days\",\"at\":\"09:00\",\"days\":[\"mon\"],\"misfire\":\"grace\"},"
            + "\"last\":{\"status\":\"done\",\"result\":\"Три новости об ИИ\",\"finished\":1796300000},"
            + "\"running\":null}]}";
    private static final String PREVIEW = "{\"preview\":{\"title\":\"Новости ИИ\",\"items\":["
            + "{\"name\":\"Что\",\"value\":\"Собери новости об ИИ\"},"
            + "{\"name\":\"Расход\",\"value\":\"до 16 обращений к Gemini\"}]}}";
    private static final String NOTES = "{\"unread\":2,\"latest\":5,\"quiet\":false,\"items\":["
            + "{\"id\":5,\"category\":\"confirm\",\"category_title\":\"Нужно подтверждение\","
            + "\"title\":\"«Новости ИИ»: нужно подтверждение\",\"text\":\"секретный итог\",\"at\":1796300000,"
            + "\"chat_id\":\"auto-a1\",\"automation_id\":\"a1\",\"action\":\"\",\"read\":false},"
            + "{\"id\":4,\"category\":\"suggestion\",\"category_title\":\"Предложения\","
            + "\"title\":\"Приостановить «Цены»?\",\"text\":\"Источник не отвечает\",\"at\":1796290000,"
            + "\"chat_id\":\"\",\"automation_id\":\"a2\",\"action\":\"pause:a2\",\"read\":false}]}";

    /** Карточка автоматизации с историей запусков: идущий запуск можно отменить. */
    private static String full() {
        try {
            return new JSONObject(AUTOMATIONS).getJSONArray("automations").getJSONObject(0)
                    .put("runs", new JSONArray().put(new JSONObject().put("id", "r1").put("status", "running")
                            .put("status_title", "выполняется").put("created", 1796200000).put("reason", "")
                            .put("result", ""))).toString();
        } catch (Exception e) {
            throw new AssertionError(e);
        }
    }

    private void autoSection(String name) throws Exception {
        tab("Задачи");
        click(name);
    }

    private static View inDialog(String words) {
        for (View view : all(ShadowDialog.getLatestDialog().getWindow().getDecorView())) {
            if (view instanceof TextView && words.contentEquals(((TextView) view).getText())) {
                return view;
            }
        }
        throw new AssertionError("в окне нет «" + words + "»");
    }

    @Test
    public void automationsListDetailsAndPause() throws Exception {
        autoSection("Автоматизации");
        assertEquals(1, count("GET /api/automations "));
        assertTrue(shown("Новости ИИ"));
        assertTrue(shown("Последний итог: Три новости об ИИ"));
        shot(main, "automations");
        touchTargets(main);
        click("Новости ИИ");
        assertEquals(1, count("GET /api/automations/a1"));
        assertTrue("история запусков", in(ShadowDialog.getLatestDialog(), "выполняется"));
        inDialog("Пауза").performClick();
        settle();
        assertEquals(1, count("POST /api/automations/a1/pause"));
        click("Новости ИИ");
        inDialog("Открыть ход в чате").performClick();
        settle();
        assertEquals("служебный чат открыт", "auto-a1", main.chatId());
    }

    @Test
    public void automationIsCreatedOnlyAfterPreview() throws Exception {
        autoSection("Автоматизации");
        click("Новая автоматизация");
        AlertDialog form = (AlertDialog) ShadowDialog.getLatestDialog();
        for (View view : all(form.getWindow().getDecorView())) {
            if (view instanceof EditText && "Собери главные новости об ИИ за неделю".contentEquals(
                    ((EditText) view).getHint())) {
                ((EditText) view).setText("Собери новости об ИИ");
            }
        }
        form.getButton(AlertDialog.BUTTON_POSITIVE).performClick();
        settle();
        assertTrue(last("POST /api/automations").contains("\"confirm\":false"));
        assertTrue(last("POST /api/automations").contains("\"goal\":\"Собери новости об ИИ\""));
        assertEquals("без подтверждения не создаётся", 0, countWith("POST /api/automations", "\"confirm\":true"));
        AlertDialog preview = (AlertDialog) ShadowDialog.getLatestDialog();
        assertTrue(in(preview, "до 16 обращений к Gemini"));
        preview.getButton(AlertDialog.BUTTON_POSITIVE).performClick();
        settle();
        assertEquals(1, countWith("POST /api/automations", "\"confirm\":true"));
        assertTrue(last("POST /api/automations").contains("\"request_id\""));
    }

    @Test
    public void automationsOfflineShowStaleState() throws Exception {
        autoSection("Автоматизации");
        autoStatus = 500;
        click("Напоминания");
        click("Автоматизации");
        assertTrue("последнее известное", shown("Новости ИИ"));
        boolean stale = false;
        for (View view : all(root())) {
            stale |= view instanceof TextView && ((TextView) view).getText().toString().contains("могло устареть");
        }
        assertTrue(stale);
    }

    @Test
    public void inboxActions() throws Exception {
        autoSection("Уведомления");
        assertTrue(shown("● «Новости ИИ»: нужно подтверждение"));
        shot(main, "inbox");
        click("Прочитать все");
        assertEquals("POST /api/notifications/read-all {\"upto\":5}", last("POST /api/notifications/read-all"));
        click("Приостановить");
        assertEquals(1, count("POST /api/notifications/4/accept"));
        click("Ответить");
        assertEquals(1, count("POST /api/notifications/5/read"));
        assertEquals("auto-a1", main.chatId());
    }

    @Test
    public void systemNotificationsOnceNeutralAndCursor() throws Exception {
        Context context = RuntimeEnvironment.getApplication();
        android.app.NotificationManager manager = (android.app.NotificationManager)
                context.getSystemService(Context.NOTIFICATION_SERVICE);
        Inbox.fetch(context, prefs);
        assertEquals("первый запуск: прежнее не показывается", 0, Shadows.shadowOf(manager).size());
        assertEquals(5, prefs.getLong("notifSeen", 0));
        prefs.edit().putLong("notifSeen", 3).apply();
        Inbox.fetch(context, prefs);
        assertEquals(2, Shadows.shadowOf(manager).size());
        Inbox.fetch(context, prefs); // повторная доставка того же
        assertEquals(2, Shadows.shadowOf(manager).size());
        for (android.app.Notification shown : Shadows.shadowOf(manager).getAllNotifications()) {
            String text = String.valueOf(shown.extras.getCharSequence(android.app.Notification.EXTRA_TEXT));
            assertFalse("без подробностей по умолчанию", text.contains("Новости") || text.contains("секрет"));
            assertFalse("без ключа", shown.extras.toString().contains("test"));
            assertEquals(android.app.Notification.VISIBILITY_PRIVATE, shown.visibility);
        }
        assertTrue(calls.toString().contains("GET /api/notifications?limit=20&after=3"));
    }

    @Test
    public void notificationOpensInboxAndJobIsScheduled() throws Exception {
        controller = Robolectric.buildActivity(MainActivity.class,
                new Intent(RuntimeEnvironment.getApplication(), MainActivity.class).putExtra("open", "inbox")).setup();
        main = controller.get();
        settle();
        assertTrue(shown("● «Новости ИИ»: нужно подтверждение"));
        android.app.job.JobScheduler jobs = (android.app.job.JobScheduler) main.getSystemService(
                Context.JOB_SCHEDULER_SERVICE);
        assertEquals("фоновая проверка одна", 1, jobs.getAllPendingJobs().size());
        assertTrue(jobs.getAllPendingJobs().get(0).isPeriodic());
        assertTrue(jobs.getAllPendingJobs().get(0).getIntervalMillis() >= 15 * 60 * 1000L);
        // Android 14+: задание с условием сети без этого права роняет onCreate при каждом запуске (Robolectric не ловит).
        String[] asked = main.getPackageManager().getPackageInfo(main.getPackageName(),
                PackageManager.GET_PERMISSIONS).requestedPermissions;
        assertTrue("ACCESS_NETWORK_STATE в манифесте",
                java.util.Arrays.asList(asked).contains("android.permission.ACCESS_NETWORK_STATE"));
    }

    // ---------- память ----------

    @Test
    public void memoryTab() throws Exception {
        tab("Память");
        assertEquals(1, count("GET /api/memory?query=&category= "));
        assertTrue(shown("я разрабатываю Jarvis на Python"));
        assertTrue(shown("Проекты"));
        assertTrue(shown("Предпочтения"));
        assertTrue(shown("Записей: 2"));
        touchTargets(main);

        click("я предпочитаю краткие ответы");
        AlertDialog menu = (AlertDialog) ShadowDialog.getLatestDialog();
        menu.getListView().performItemClick(null, 1, 1); // «Удалить»
        settle();
        assertEquals("без согласия ничего не удаляется", 0, count("DELETE"));
        ((AlertDialog) ShadowDialog.getLatestDialog()).getButton(AlertDialog.BUTTON_POSITIVE).performClick();
        settle();
        assertEquals(1, count("DELETE /api/memory/2 "));

        click("Запомнить новое");
        AlertDialog ask = (AlertDialog) ShadowDialog.getLatestDialog();
        for (View view : all(ask.getWindow().getDecorView())) {
            if (view instanceof EditText) {
                ((EditText) view).setText("я люблю чай");
            }
        }
        ask.getButton(AlertDialog.BUTTON_POSITIVE).performClick();
        settle();
        ((AlertDialog) ShadowDialog.getLatestDialog()).getListView().performItemClick(null, 1, 1); // «Предпочтения»
        settle();
        assertEquals("POST /api/memory {\"text\":\"я люблю чай\",\"category\":\"preferences\"}", last("POST /api/memory"));

        edit("Найти по смыслу").setText("проект");
        settle();
        assertEquals(1, count("GET /api/memory?query=%D0%BF%D1%80%D0%BE%D0%B5%D0%BA%D1%82&category= "));
    }

    // ---------- размеры экранов ----------

    @Test
    public void touchTargetsAndLabels() throws Exception {
        open();
        for (String name : new String[] {"Главная", "Файлы", "Задачи", "Память", "Чат"}) {
            described(name).performClick();
            settle();
            touchTargets(main);
        }
    }

    @Test
    @Config(qualifiers = "w320dp-h568dp-xhdpi")
    public void smallPhone() throws Exception {
        everyTab("small");
    }

    @Test
    @Config(qualifiers = "w320dp-h640dp-xhdpi", fontScale = 1.3f)
    public void largeFont() throws Exception {
        everyTab("large-font");
    }

    @Test
    @Config(qualifiers = "w412dp-h915dp-420dpi")
    public void usualPhone() throws Exception {
        everyTab("usual");
    }

    @Test
    @Config(qualifiers = "w800dp-h1280dp-hdpi")
    public void tablet() throws Exception {
        everyTab("tablet");
    }

    @Test
    @Config(qualifiers = "w844dp-h390dp-land-xhdpi")
    public void landscape() throws Exception {
        everyTab("land");
    }

    private void everyTab(String name) throws Exception {
        open();
        String[] tabs = {"Главная", "Файлы", "Задачи", "Память", "Чат"};
        for (int i = 0; i < tabs.length; i++) {
            described(tabs[i]).performClick();
            settle();
            shot(main, name + "-" + i);
            inside(main);
        }
        controller.pause().stop().destroy();
        controller = null;
        ActivityController<VoiceActivity> voice = talkScreen();
        shot(talk, name + "-voice");
        inside(talk);
        voice.pause().stop().destroy();
    }

    // ---------- помощники ----------

    private void open() throws Exception {
        controller = Robolectric.buildActivity(MainActivity.class).setup();
        main = controller.get();
        settle();
    }

    private void tab(String name) throws Exception {
        open();
        described(name).performClick();
        settle();
    }

    /** Ждёт ответы выдуманного сервера и всё, что они запускают. */
    private void settle() throws Exception {
        int seen = -1;
        for (int i = 0; i < 12 || (seen != calls.size() && i < 60); i++) {
            seen = calls.size();
            Thread.sleep(25);
            Shadows.shadowOf(Looper.getMainLooper()).idle();
        }
        Shadows.shadowOf(Looper.getMainLooper()).idleFor(java.time.Duration.ofMillis(450)); // анимации и поиск
        Thread.sleep(80);
        Shadows.shadowOf(Looper.getMainLooper()).idle();
    }

    private int count(String start) {
        int total = 0;
        for (String call : calls) {
            total += call.startsWith(start) ? 1 : 0;
        }
        return total;
    }

    private int countWith(String start, String part) {
        int total = 0;
        for (String call : calls) {
            total += call.startsWith(start) && call.contains(part) ? 1 : 0;
        }
        return total;
    }

    private static boolean in(android.app.Dialog dialog, String words) {
        for (View view : all(dialog.getWindow().getDecorView())) {
            if (view instanceof TextView && ((TextView) view).getText().toString().contains(words)) {
                return true;
            }
        }
        return false;
    }

    private String last(String start) {
        String found = "";
        for (String call : calls) {
            found = call.startsWith(start) ? call : found;
        }
        return found;
    }

    private View root() {
        return main.getWindow().getDecorView();
    }

    private static List<View> all(View from) {
        List<View> found = new ArrayList<View>();
        if (from.getVisibility() != View.VISIBLE) {
            return found;
        }
        found.add(from);
        if (from instanceof ViewGroup) {
            for (int i = 0; i < ((ViewGroup) from).getChildCount(); i++) {
                found.addAll(all(((ViewGroup) from).getChildAt(i)));
            }
        }
        return found;
    }

    private List<TextView> views(String words) {
        List<TextView> found = new ArrayList<TextView>();
        for (View view : all(root())) {
            if (view instanceof TextView && words.contentEquals(((TextView) view).getText())) {
                found.add((TextView) view);
            }
        }
        return found;
    }

    private View find(String words, boolean description) {
        for (View view : all(root())) {
            CharSequence text = description ? view.getContentDescription()
                    : view instanceof TextView ? ((TextView) view).getText() : null;
            if (text != null && words.contentEquals(text)) {
                return view;
            }
        }
        return null;
    }

    private View described(String words) {
        View view = find(words, true);
        assertNotNull("нет «" + words + "»", view);
        return view;
    }

    private boolean shown(String words) {
        return find(words, false) != null;
    }

    private static boolean in(Activity activity, String words) {
        for (View view : all(activity.getWindow().getDecorView())) {
            if (view instanceof TextView && words.contentEquals(((TextView) view).getText())) {
                return true;
            }
        }
        return false;
    }

    private EditText edit(String hint) {
        for (View view : all(root())) {
            if (view instanceof EditText && hint.contentEquals(((EditText) view).getHint())) {
                return (EditText) view;
            }
        }
        throw new AssertionError("нет поля «" + hint + "»");
    }

    private void click(String words) throws Exception {
        View view = find(words, false);
        assertNotNull("нет надписи «" + words + "»", view);
        while (!view.hasOnClickListeners()) {
            view = (View) view.getParent();
        }
        view.performClick();
        settle();
    }

    /** Нажать можно на всё не меньше 44 dp; у кнопок-значков есть подпись. */
    private static void touchTargets(Activity activity) {
        float density = activity.getResources().getDisplayMetrics().density;
        for (View view : all(activity.getWindow().getDecorView())) {
            if (!view.hasOnClickListeners()) {
                continue;
            }
            String name = view.getClass().getSimpleName() + " «" + view.getContentDescription() + "» "
                    + (view instanceof TextView ? ((TextView) view).getText() : "");
            assertTrue(name + " низкая: " + view.getHeight() / density, view.getHeight() / density >= 43.5f);
            assertTrue(name + " узкая: " + view.getWidth() / density, view.getWidth() / density >= 43.5f);
            assertTrue(name + " без подписи", !(view instanceof ImageView) || (view.getContentDescription() != null
                    && view.getContentDescription().length() > 0));
        }
    }

    /** Ничто не вылезает за края окна по горизонтали (быстрые команды прокручиваются, их не считаем). */
    private static void inside(Activity activity) {
        View decor = activity.getWindow().getDecorView();
        for (View view : all(decor)) {
            boolean scrolls = false;
            for (View up = view; up.getParent() instanceof View; up = (View) up.getParent()) {
                scrolls |= up.getParent() instanceof android.widget.HorizontalScrollView;
            }
            if (scrolls || view.getWidth() == 0) {
                continue;
            }
            int[] at = new int[2];
            view.getLocationInWindow(at);
            Rect box = new Rect(at[0], at[1], at[0] + view.getWidth(), at[1] + view.getHeight());
            assertTrue(view + " вылезает за край: " + box, box.left >= 0 && box.right <= decor.getWidth());
        }
    }

    private static void shot(Activity activity, String name) throws Exception {
        shot(activity, name, activity.getWindow().getDecorView());
    }

    private static void shot(Activity activity, String name, View view) throws Exception {
        assertTrue(name, view.getWidth() > 0 && view.getHeight() > 0);
        Bitmap bitmap = Bitmap.createBitmap(view.getWidth(), view.getHeight(), Bitmap.Config.ARGB_8888);
        view.draw(new Canvas(bitmap));
        save(bitmap, name);
    }

    private static void save(Bitmap bitmap, String name) throws Exception {
        String folder = System.getProperty("shots", "");
        if (folder.isEmpty()) {
            return;
        }
        try (FileOutputStream out = new FileOutputStream(new File(folder, name + ".png"))) {
            bitmap.compress(Bitmap.CompressFormat.PNG, 100, out);
        }
    }
}
