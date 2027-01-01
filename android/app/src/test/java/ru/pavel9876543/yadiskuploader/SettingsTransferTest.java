package ru.pavel9876543.yadiskuploader;

import android.content.Context;
import android.content.SharedPreferences;
import org.json.JSONObject;
import org.junit.Test;
import org.junit.Before;
import org.junit.runner.RunWith;
import org.robolectric.RobolectricTestRunner;
import org.robolectric.RuntimeEnvironment;
import org.robolectric.annotation.Config;
import java.io.ByteArrayInputStream;
import java.nio.charset.StandardCharsets;
import static org.junit.Assert.*;

@RunWith(RobolectricTestRunner.class)
@Config(sdk=28,manifest=Config.NONE)
public class SettingsTransferTest {
    SharedPreferences prefs;
    static String config()throws Exception{
        JSONObject root=new JSONObject(DateRegistryTest.JSON);
        root.getJSONObject("app").put("version","1.1.5")
                .put("android_apk_path","/Медиатека/Софт/Android/YadiskUploader_android.apk")
                .put("android_version_path","/Медиатека/Софт/Android/YadiskUploader_android_версия.txt")
                .put("date_suffixes_path","/Медиатека/Программные_данные/YadiskUploader_date_suffixes.txt")
                .put("settings_path","/Медиатека/Программные_данные/YadiskUploader/YadiskUploader_settings.json");
        root.put("custom",new JSONObject().put("keep",42));return root.toString();
    }
    @Before public void setup(){prefs=RuntimeEnvironment.getApplication().getSharedPreferences("transfer-tests",Context.MODE_PRIVATE);prefs.edit().clear()
            .putString("token","phone-token").putString("folder.photo","content://docs/tree/photo").putString("folder.orphan","content://docs/tree/old").commit();}
    @Test public void fullExportAndImportKeepEverySettingAndUnknownConfigurationField()throws Exception{
        String original=config(),raw=SettingsTransfer.export(prefs,original);SettingsTransfer.Parsed parsed=SettingsTransfer.parse(raw);
        prefs.edit().putString("token","changed").putString("folder.photo","content://docs/tree/new").commit();
        SettingsTransfer.apply(prefs,parsed,parsed.configuration.toString(),original);
        assertEquals("phone-token",prefs.getString("token",""));assertEquals("content://docs/tree/photo",prefs.getString("folder.photo",""));
        assertEquals("content://docs/tree/old",prefs.getString("folder.orphan",""));
        assertEquals(42,new JSONObject(prefs.getString("config_json","{}")).getJSONObject("custom").getInt("keep"));
        assertEquals(original,prefs.getString("config_json_backup",""));
    }
    @Test public void foreignPlatformFoldersStaySeparateAndSurviveAnotherExport()throws Exception{
        JSONObject data=new JSONObject(SettingsTransfer.export(prefs,config()));
        JSONObject windows=new JSONObject().put("token","desktop-token").put("local_paths",new JSONObject().put("photo","D:/Фото"));
        data.put("platforms",new JSONObject().put("windows",windows));
        SettingsTransfer.apply(prefs,SettingsTransfer.parse(data.toString()),config(),config());
        assertEquals("desktop-token",prefs.getString("token",""));assertEquals("content://docs/tree/photo",prefs.getString("folder.photo",""));
        assertEquals(windows.toString(),new JSONObject(SettingsTransfer.export(prefs,config())).getJSONObject("platforms").getJSONObject("windows").toString());
    }
    @Test public void rawConfigurationDoesNotEraseTokenOrLocalFolders()throws Exception{
        SettingsTransfer.apply(prefs,SettingsTransfer.parse(config()),config(),config());
        assertEquals("phone-token",prefs.getString("token",""));assertEquals("content://docs/tree/photo",prefs.getString("folder.photo",""));
    }
    @Test public void malformedTokenOrFolderIsRejectedBeforePersistence()throws Exception{
        JSONObject data=new JSONObject(SettingsTransfer.export(prefs,config()));
        data.getJSONObject("platforms").getJSONObject("android").put("token","bad\nvalue");
        assertThrows(IllegalArgumentException.class,()->SettingsTransfer.parse(data.toString()));
        data.getJSONObject("platforms").getJSONObject("android").put("token","okay").getJSONObject("local_paths").put("photo","file:///bad");
        assertThrows(IllegalArgumentException.class,()->SettingsTransfer.parse(data.toString()));
        assertEquals("phone-token",prefs.getString("token",""));
    }
    @Test public void configuredRemoteSettingsPathFollows302AndParsesFullExport()throws Exception{
        AppConfig config=AppConfig.parse(config());String raw=SettingsTransfer.export(prefs,config());
        RedirectTransferTest.NetworkDisk disk=new RedirectTransferTest.NetworkDisk();
        disk.metadata.put(config.settingsPath,new DiskClient.Meta(raw.getBytes(StandardCharsets.UTF_8).length,"file"));
        disk.queue(302,"","https://storage.example/settings");disk.queue(200,raw,null);
        assertNotNull(SettingsTransfer.download(config,disk).platforms);
        assertEquals(java.util.List.of(config.settingsPath),disk.paths);disk.allClosed();
    }
    @Test public void missingAndInvalidRemoteSettingsDoNotChangePreferences()throws Exception{
        RedirectTransferTest.NetworkDisk disk=new RedirectTransferTest.NetworkDisk();AppConfig config=AppConfig.parse(config());
        assertThrows(java.io.IOException.class,()->SettingsTransfer.download(config,disk));
        disk.metadata.put(config.settingsPath,new DiskClient.Meta(2,"file"));disk.queue(200,"{}",null);
        assertThrows(Exception.class,()->SettingsTransfer.download(config,disk));assertEquals("phone-token",prefs.getString("token",""));
    }
    @Test public void utf8BomAndSizeLimitAreHandled()throws Exception{
        String raw="\uFEFF"+config();assertNotNull(SettingsTransfer.parse(SettingsTransfer.read(new ByteArrayInputStream(raw.getBytes(StandardCharsets.UTF_8)))));
        assertThrows(java.io.IOException.class,()->SettingsTransfer.read(new ByteArrayInputStream(new byte[SettingsTransfer.MAX_BYTES+1])));
    }
    @Test public void knownDefaultsAndReportedTypoMigrateButCustomLocationsStay()throws Exception{
        JSONObject old=new JSONObject(config());old.getJSONObject("app").put("version","1.1.4")
                .put("date_suffixes_path","/Медиатека/Программный_данные/YadiskUploader_date_suffixes.txt")
                .put("android_apk_path","/Медиатека/Софт/Windows/YadiskUploader_android.apk");
        old.getJSONObject("app").remove("settings_path");
        AppConfig result=AppConfig.parse(LocationUpgrade.migrate(old.toString(),config()));
        assertEquals(AppConfig.parse(config()).registryPath,result.registryPath);assertEquals(AppConfig.parse(config()).androidApkPath,result.androidApkPath);
        assertEquals(AppConfig.parse(config()).settingsPath,result.settingsPath);
        old.getJSONObject("app").put("date_suffixes_path","/Личное/Даты.txt");
        assertEquals("/Личное/Даты.txt",AppConfig.parse(LocationUpgrade.migrate(old.toString(),config())).registryPath);
    }
}
