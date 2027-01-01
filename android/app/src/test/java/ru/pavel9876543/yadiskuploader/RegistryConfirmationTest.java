package ru.pavel9876543.yadiskuploader;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.Context;
import android.content.DialogInterface;
import android.os.Looper;
import android.widget.TextView;
import org.junit.*;
import org.junit.runner.RunWith;
import org.robolectric.Robolectric;
import org.robolectric.Shadows;
import org.robolectric.android.controller.ActivityController;
import org.robolectric.annotation.Config;
import org.robolectric.annotation.LooperMode;
import org.robolectric.shadows.ShadowAlertDialog;
import java.io.File;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.util.HashMap;
import java.util.Map;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.TimeUnit;
import static org.junit.Assert.*;
import static ru.pavel9876543.yadiskuploader.SelectionProgressTest.get;
import static ru.pavel9876543.yadiskuploader.SelectionProgressTest.set;

@RunWith(org.robolectric.RobolectricTestRunner.class)
@Config(sdk=28,manifest=Config.NONE)
@LooperMode(LooperMode.Mode.PAUSED)
public class RegistryConfirmationTest {
    ActivityController<MainActivity> controller;MainActivity activity;AppConfig config;
    Map<String,byte[]> files=new HashMap<>();int writes;File uploaded;
    class Client extends DiskClient {
        Client(String token,Cancellation cancellation){super(token,cancellation);}
        @Override public byte[] read(String path,int max){return files.get(path);}
        @Override public void requireDir(String path){}
        @Override public boolean mkdirUnique(String path){throw new AssertionError("No server-side locks");}
        @Override public void writeFile(String path,File file)throws Exception{
            assertTrue(file.exists());uploaded=file;writes++;files.put(path,Files.readAllBytes(file.toPath()));
        }
    }
    @Before public void setup()throws Exception{
        UploadService.state=new UploadService.State(false,"Ожидание","",0);
        controller=Robolectric.buildActivity(MainActivity.class).create();activity=controller.get();
        ((android.os.Handler)get(activity,"handler")).removeCallbacks((Runnable)get(activity,"tick"));
        String raw=SettingsTransferTest.config();config=AppConfig.parse(raw);
        set(activity,"bundledJson",raw);set(activity,"configJson",raw);set(activity,"jsonDraft",raw);set(activity,"config",config);set(activity,"installedVersion","1.1.6");
        set(activity,"registryDate",DateRegistryTest.DAY);set(activity,"registryDraft","New");
        activity.getSharedPreferences("yadisk_private",Context.MODE_PRIVATE).edit().clear().putString("token","test-token")
                .putString("folder.photo","content://docs/tree/photo").putString("config_json",raw).commit();
        files.put(config.registryPath,"2025.12.24 Earlier\n2025.12.25 Previous\n".getBytes(StandardCharsets.UTF_8));
        activity.diskFactory=(token,cancel)->new Client(token,cancel);activity.showTab(1);
    }
    void awaitWork()throws Exception{
        ((ExecutorService)get(activity,"executor")).submit(()->{}).get(5,TimeUnit.SECONDS);
        for(int i=0;i<100&&(Boolean)get(activity,"busy");i++)Shadows.shadowOf(Looper.getMainLooper()).runOneTask();
        assertFalse((Boolean)get(activity,"busy"));
    }
    void confirmOk(AlertDialog dialog)throws Exception{
        dialog.getButton(DialogInterface.BUTTON_POSITIVE).performClick();
        for(int i=0;i<100&&!(Boolean)get(activity,"busy");i++)Shadows.shadowOf(Looper.getMainLooper()).runOneTask();
        assertTrue((Boolean)get(activity,"busy"));awaitWork();
    }
    void noCopies(){File[] copies=activity.getCacheDir().listFiles((dir,name)->name.startsWith("yadisk-suffix-"));assertNotNull(copies);assertEquals(0,copies.length);}
    @After public void cleanup(){noCopies();controller.destroy();UploadService.state=new UploadService.State(false,"Ожидание","",0);}
    @Test public void cancelShowsBothValuesAndNeverWritesToDisk()throws Exception{
        activity.saveRegistry();awaitWork();AlertDialog dialog=ShadowAlertDialog.getLatestAlertDialog();
        String message=((TextView)dialog.findViewById(android.R.id.message)).getText().toString();
        assertTrue(message.contains("Previous"));assertTrue(message.contains("New"));assertTrue(message.contains("2025.12.25"));assertEquals(0,writes);
        dialog.getButton(DialogInterface.BUTTON_NEGATIVE).performClick();
        for(int i=0;i<100&&dialog.isShowing();i++)Shadows.shadowOf(Looper.getMainLooper()).runOneTask();
        assertFalse(dialog.isShowing());assertEquals(0,writes);assertNull(uploaded);noCopies();
    }
    @Test public void okOverwritesFromClientAndDeletesCopyWithoutChangingSettings()throws Exception{
        Map<String,?> prefs=new HashMap<>(activity.getSharedPreferences("yadisk_private",Context.MODE_PRIVATE).getAll());
        activity.saveRegistry();awaitWork();assertEquals(0,writes);confirmOk(ShadowAlertDialog.getLatestAlertDialog());
        assertEquals(1,writes);assertEquals("New",DateRegistry.parse(files.get(config.registryPath)).get(DateRegistryTest.DAY));
        assertFalse(uploaded.exists());noCopies();
        assertEquals(prefs,activity.getSharedPreferences("yadisk_private",Context.MODE_PRIVATE).getAll());
    }
    @Test public void recordChangedWhileDialogWasOpenIsNotOverwritten()throws Exception{
        activity.saveRegistry();awaitWork();AlertDialog dialog=ShadowAlertDialog.getLatestAlertDialog();
        files.put(config.registryPath,"2025.12.25 Changed elsewhere\n".getBytes(StandardCharsets.UTF_8));confirmOk(dialog);
        assertEquals(0,writes);assertEquals("Changed elsewhere",DateRegistry.parse(files.get(config.registryPath)).get(DateRegistryTest.DAY));noCopies();
    }
    @Test public void firstRecordCanBeSavedWithoutReplacementDialog()throws Exception{
        files.clear();activity.confirmRegistryChange(DateRegistryTest.DAY,null,"New");awaitWork();
        assertEquals(1,writes);assertFalse(uploaded.exists());noCopies();
    }
}
