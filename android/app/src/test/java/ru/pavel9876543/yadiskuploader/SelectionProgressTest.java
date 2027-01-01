package ru.pavel9876543.yadiskuploader;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.Context;
import android.content.Intent;
import android.content.DialogInterface;
import android.net.Uri;
import android.os.Bundle;
import android.os.Looper;
import android.view.View;
import android.widget.LinearLayout;
import android.widget.ProgressBar;
import org.junit.*;
import org.junit.runner.RunWith;
import org.robolectric.Robolectric;
import org.robolectric.RobolectricTestRunner;
import org.robolectric.Shadows;
import org.robolectric.android.controller.ActivityController;
import org.robolectric.annotation.Config;
import org.robolectric.annotation.LooperMode;
import org.robolectric.shadows.ShadowAlertDialog;
import java.lang.reflect.Field;
import java.util.ArrayList;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.TimeUnit;
import static org.junit.Assert.*;

@RunWith(RobolectricTestRunner.class)
@Config(sdk=28,manifest=Config.NONE)
@LooperMode(LooperMode.Mode.PAUSED)
public class SelectionProgressTest {
    ActivityController<MainActivity> controller;MainActivity activity;
    static Object get(Object target,String name)throws Exception{Field f=MainActivity.class.getDeclaredField(name);f.setAccessible(true);return f.get(target);}
    static void set(Object target,String name,Object value)throws Exception{Field f=MainActivity.class.getDeclaredField(name);f.setAccessible(true);f.set(target,value);}
    @Before public void setup()throws Exception{
        UploadService.state=new UploadService.State(false,"Ожидание","",0);
        controller=Robolectric.buildActivity(MainActivity.class).create();activity=controller.get();
        // Tests call refresh explicitly. A repeating UI timer must not keep idle() draining forever.
        ((android.os.Handler)get(activity,"handler")).removeCallbacks((Runnable)get(activity,"tick"));
        String raw=SettingsTransferTest.config();
        set(activity,"bundledJson",raw);set(activity,"configJson",raw);set(activity,"jsonDraft",raw);
        set(activity,"config",AppConfig.parse(raw));set(activity,"installedVersion","1.1.5");
        activity.getSharedPreferences("yadisk_private",Context.MODE_PRIVATE).edit().clear().putString("token","preserved-token").commit();
        activity.showTab(0);
    }
    @After public void cleanup(){UploadService.state=new UploadService.State(false,"Ожидание","",0);controller.destroy();}
    @SuppressWarnings("unchecked") ArrayList<Uri> files()throws Exception{return (ArrayList<Uri>)get(activity,"files");}
    void choose(String path){activity.onActivityResult(11,Activity.RESULT_OK,new Intent().setData(Uri.parse(path)).addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION));}
    void awaitWork()throws Exception{
        ((ExecutorService)get(activity,"executor")).submit(()->{}).get(5,TimeUnit.SECONDS);
        // Wait for this operation's callback, not every future timer/animation in the Activity.
        for(int i=0;i<100&&(Boolean)get(activity,"busy");i++)Shadows.shadowOf(Looper.getMainLooper()).runOneTask();
        assertFalse("The operation callback did not finish",(Boolean)get(activity,"busy"));
    }
    @Test public void choosingFilesAgainAccumulatesAndOnlyCrossRemoves()throws Exception{
        choose("content://docs/a.jpg");choose("content://docs/b.jpg");choose("content://docs/a.jpg");
        activity.onActivityResult(11,Activity.RESULT_CANCELED,null);
        assertEquals(java.util.List.of(Uri.parse("content://docs/a.jpg"),Uri.parse("content://docs/b.jpg")),files());
        LinearLayout rows=(LinearLayout)get(activity,"fileSelectionList");
        ((LinearLayout)rows.getChildAt(0)).getChildAt(1).performClick();
        assertEquals(java.util.List.of(Uri.parse("content://docs/b.jpg")),files());
    }
    @Test public void folderSelectionStillReplacesOneFolder()throws Exception{
        Uri first=Uri.parse("content://docs/tree/primary%3AA"),second=Uri.parse("content://docs/tree/primary%3AB");
        activity.onActivityResult(10,Activity.RESULT_OK,new Intent().setData(first));
        activity.onActivityResult(10,Activity.RESULT_OK,new Intent().setData(second));
        assertEquals(second,get(activity,"folder"));assertTrue(files().isEmpty());
    }
    @Test public void selectedFilesSurviveTabChangesAndAreSavedInActivityState()throws Exception{
        choose("content://docs/a.jpg");choose("content://docs/b.jpg");activity.showTab(2);activity.showTab(0);
        assertEquals(2,((LinearLayout)get(activity,"fileSelectionList")).getChildCount());
        Bundle state=new Bundle();activity.onSaveInstanceState(state);
        assertEquals(2,state.getParcelableArrayList("files").size());
    }
    @Test public void cancelledImportWarnsAndLeavesSettingsUntouched()throws Exception{
        activity.confirmSettingsImport(SettingsTransfer.parse(SettingsTransferTest.config()));
        AlertDialog dialog=ShadowAlertDialog.getLatestAlertDialog();
        assertNotNull(dialog.getButton(DialogInterface.BUTTON_NEUTRAL));
        assertTrue(dialog.getButton(DialogInterface.BUTTON_NEUTRAL).getText().toString().contains("экспортировать"));
        dialog.getButton(DialogInterface.BUTTON_NEGATIVE).performClick();
        assertFalse(activity.getSharedPreferences("yadisk_private",Context.MODE_PRIVATE).contains("config_json_backup"));
        assertEquals("preserved-token",MainActivity.token(activity));
    }
    @Test public void confirmedImportNormalizesInstalledVersionAndCommitsOnlyAfterConsent()throws Exception{
        org.json.JSONObject changed=new org.json.JSONObject(SettingsTransferTest.config());changed.getJSONObject("app").put("version","99.0.0").put("date_suffixes_path","/Мои/Даты.txt");
        activity.confirmSettingsImport(SettingsTransfer.parse(changed.toString()));
        assertFalse(activity.getSharedPreferences("yadisk_private",Context.MODE_PRIVATE).contains("config_json_backup"));
        ShadowAlertDialog.getLatestAlertDialog().getButton(DialogInterface.BUTTON_POSITIVE).performClick();
        // AlertDialog dispatches its button listener through the main looper before starting the worker.
        for(int i=0;i<100&&!(Boolean)get(activity,"busy");i++)Shadows.shadowOf(Looper.getMainLooper()).runOneTask();
        assertTrue("Confirmation did not start the import",(Boolean)get(activity,"busy"));awaitWork();
        String saved=activity.getSharedPreferences("yadisk_private",Context.MODE_PRIVATE).getString("config_json","");
        assertEquals("1.1.5",AppConfig.parse(saved).version);assertEquals("/Мои/Даты.txt",AppConfig.parse(saved).registryPath);
        assertEquals("preserved-token",MainActivity.token(activity));
    }
    @Test public void globalProgressCoversIndeterminateWorkFailureAndUploadPercent()throws Exception{
        activity.documentWork("Проверка JSON…",()->{throw new java.io.IOException("test failure");},ok->{});
        ProgressBar progress=(ProgressBar)get(activity,"operationProgress");assertEquals(View.VISIBLE,progress.getVisibility());assertTrue(progress.isIndeterminate());
        awaitWork();assertEquals(View.GONE,progress.getVisibility());
        UploadService.state=new UploadService.State(true,"Загрузка","файл",42);activity.refresh();
        assertEquals(View.VISIBLE,progress.getVisibility());assertFalse(progress.isIndeterminate());assertEquals(42,progress.getProgress());
        UploadService.state=new UploadService.State(false,"Готово","",100);activity.refresh();assertEquals(View.GONE,progress.getVisibility());
    }
    @Test public void shareUsesJsonReadGrantAndDoesNotExposeAnyOtherCacheFile()throws Exception{
        activity.shareSettings();awaitWork();Intent chooser=Shadows.shadowOf(activity).getNextStartedActivity();
        assertEquals(Intent.ACTION_CHOOSER,chooser.getAction());Intent share=chooser.getParcelableExtra(Intent.EXTRA_INTENT);
        assertEquals("application/json",share.getType());assertTrue((share.getFlags()&Intent.FLAG_GRANT_READ_URI_PERMISSION)!=0);
        assertEquals("/settings.json",((Uri)share.getParcelableExtra(Intent.EXTRA_STREAM)).getPath());
        SettingsProvider provider=new SettingsProvider();
        assertThrows(SecurityException.class,()->provider.openFile(Uri.parse("content://test.settings/settings.json"),"w"));
        assertThrows(SecurityException.class,()->provider.file(Uri.parse("content://test.settings/../other")));
    }
}
