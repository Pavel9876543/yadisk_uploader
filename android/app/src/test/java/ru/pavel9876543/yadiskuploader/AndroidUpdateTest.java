package ru.pavel9876543.yadiskuploader;

import org.json.JSONObject;
import org.junit.Test;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.List;
import static org.junit.Assert.*;

public class AndroidUpdateTest {
    static AppConfig custom()throws Exception{
        JSONObject root=new JSONObject(DateRegistryTest.JSON);
        root.getJSONObject("app").put("windows_archive_path","/Медиатека/Софт/Windows/YadiskUploader.zip")
                .put("windows_version_path","/Медиатека/Софт/Windows/YadiskUploader_версия.txt")
                .put("android_apk_path","/Медиатека/Софт/Windows/YadiskUploader_android.apk")
                .put("android_version_path","/Медиатека/Софт/Windows/YadiskUploader_android_версия.txt");
        return AppConfig.parse(root.toString());
    }
    static class MemoryDisk extends DiskClient{
        boolean apk=true,version=true;int failure;
        final List<String> reads=new ArrayList<>(),metadata=new ArrayList<>();
        MemoryDisk(){super("test-token");}
        @Override Meta meta(String path)throws Exception{
            metadata.add(path);if(failure!=0)throw new DiskError(failure,"");
            return apk?new Meta(4,"file"):null;
        }
        @Override public byte[] read(String path,int max)throws Exception{
            reads.add(path);return version?"\uFEFF2.0.0\n".getBytes(StandardCharsets.UTF_8):null;
        }
    }
    @Test public void exactConfiguredPathsAreUsed()throws Exception{
        AppConfig config=custom();MemoryDisk disk=new MemoryDisk();
        assertEquals("2.0.0",new AndroidUpdate(config,disk).check().version);
        assertEquals(List.of("/Медиатека/Софт/Windows/YadiskUploader_android.apk"),disk.metadata);
        assertEquals(List.of("/Медиатека/Софт/Windows/YadiskUploader_android_версия.txt"),disk.reads);
        assertEquals("/Медиатека/Софт/Windows/YadiskUploader.zip",config.windowsArchivePath);
        assertEquals("/Медиатека/Софт/Windows/YadiskUploader_версия.txt",config.windowsVersionPath);
    }
    @Test public void manuallyEditedJsonOverridesBundledLocations()throws Exception{
        JSONObject raw=new JSONObject(DateRegistryTest.JSON);
        raw.getJSONObject("app").put("android_apk_path","/Телефон/Другая сборка.apk")
                .put("android_version_path","/Версии/Телефон.txt");
        MemoryDisk disk=new MemoryDisk();AppConfig edited=AppConfig.parse(raw.toString());
        new AndroidUpdate(edited,disk).check();
        assertEquals(List.of("/Телефон/Другая сборка.apk"),disk.metadata);
        assertEquals(List.of("/Версии/Телефон.txt"),disk.reads);
    }
    @Test public void legacyJsonKeepsPreviousFileNames()throws Exception{
        AppConfig old=AppConfig.parse(DateRegistryTest.JSON);
        assertEquals("/Updates/YadiskUploader_android.apk",old.androidApkPath);
        assertEquals("/Updates/YadiskUploader_android_version.txt",old.androidVersionPath);
    }
    @Test public void missingVersionShowsRequestedMessage()throws Exception{
        MemoryDisk disk=new MemoryDisk();disk.version=false;
        AndroidUpdate.NotFound error=assertThrows(AndroidUpdate.NotFound.class,()->new AndroidUpdate(custom(),disk).check());
        assertEquals("Приложение не найдено",UserErrors.message(error));
    }
    @Test public void missingApkStopsCheckAndInstallWithRequestedMessage()throws Exception{
        MemoryDisk disk=new MemoryDisk();disk.apk=false;AndroidUpdate updater=new AndroidUpdate(custom(),disk);
        assertEquals("Приложение не найдено",assertThrows(AndroidUpdate.NotFound.class,updater::check).getMessage());
        assertThrows(AndroidUpdate.NotFound.class,()->updater.prepare(null,new AndroidUpdate.Release("2.0.0",null),(a,b)->{}));
        assertTrue(disk.reads.isEmpty());
    }
    @Test public void remote404IsMissingButPermissionDeniedIsDifferent()throws Exception{
        MemoryDisk disk=new MemoryDisk();disk.failure=404;
        assertThrows(AndroidUpdate.NotFound.class,()->new AndroidUpdate(custom(),disk).check());
        disk.failure=403;assertThrows(DiskClient.DiskError.class,()->new AndroidUpdate(custom(),disk).check());
    }
    @Test public void invalidExplicitPathsAreRejected()throws Exception{
        for(String key:List.of("windows_archive_path","windows_version_path","android_apk_path","android_version_path")){
            for(String value:List.of("relative.txt","/../bad.txt","/folder/","/bad\nname.txt")){
                JSONObject raw=new JSONObject(DateRegistryTest.JSON);raw.getJSONObject("app").put(key,value);
                assertThrows(key+":"+value,IllegalArgumentException.class,()->AppConfig.parse(raw.toString()));
            }
        }
    }
    @Test public void versionHashAndMalformedMetadataAreValidated()throws Exception{
        String hash="a".repeat(64);
        assertEquals(hash,AndroidUpdate.parse(("2.0.0\nsha256="+hash).getBytes(StandardCharsets.UTF_8)).sha256);
        assertThrows(Exception.class,()->AndroidUpdate.parse("2.0.0\nsha256=bad".getBytes(StandardCharsets.UTF_8)));
    }
}
