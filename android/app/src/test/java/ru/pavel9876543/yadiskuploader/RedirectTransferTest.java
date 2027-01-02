package ru.pavel9876543.yadiskuploader;

import org.junit.Test;
import java.io.*;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.time.LocalDate;
import java.util.*;
import static org.junit.Assert.*;

public class RedirectTransferTest {
    static final String START="https://download.example/start";
    static final String REGISTRY="/Медиатека/Программные_данные/YadiskUploader_date_suffixes.txt";
    static class Connection extends HttpURLConnection {
        final int status;final byte[] body;final String location;
        final ByteArrayOutputStream sent=new ByteArrayOutputStream();boolean closed,bodyRead;Runnable responseHook=()->{};
        Connection(int status,String body,String location)throws Exception{
            super(new URL(START));this.status=status;this.body=body.getBytes(StandardCharsets.UTF_8);this.location=location;
        }
        public void connect(){}public void disconnect(){closed=true;}public boolean usingProxy(){return false;}
        public int getResponseCode(){responseHook.run();return status;}
        public String getHeaderField(String key){return "Location".equalsIgnoreCase(key)?location:null;}
        public InputStream getInputStream(){bodyRead=true;return new ByteArrayInputStream(body);}
        public OutputStream getOutputStream(){return sent;}
    }
    static class NetworkDisk extends DiskClient {
        final ArrayDeque<Connection> responses=new ArrayDeque<>();final List<Connection> opened=new ArrayList<>();
        final List<String> addresses=new ArrayList<>(),methods=new ArrayList<>(),paths=new ArrayList<>();
        final List<Boolean> auth=new ArrayList<>();final Map<String,Meta> metadata=new HashMap<>();boolean released;
        NetworkDisk(){super("test-token");}
        Connection queue(int status,String body,String location)throws Exception{
            Connection c=new Connection(status,body,location);responses.add(c);return c;
        }
        @Override HttpURLConnection connect(String address,String method,boolean authenticated)throws Exception{
            cancel.check();addresses.add(address);methods.add(method);auth.add(authenticated);
            Connection c=responses.remove();opened.add(c);return c;
        }
        @Override Meta meta(String path){return metadata.get(path);}
        @Override String link(String path,boolean upload,boolean overwrite){paths.add(path);return upload?"https://upload.example/start":START;}
        @Override public void requireDir(String path){}
        @Override public boolean mkdirUnique(String path){return true;}
        @Override public void releaseLock(String path){released=true;}
        void allClosed(){for(Connection c:opened)assertTrue(c.closed);}
    }
    static AppConfig config()throws Exception{
        org.json.JSONObject data=new org.json.JSONObject(DateRegistryTest.JSON);
        data.getJSONObject("app").put("date_suffixes_path",REGISTRY)
                .put("android_apk_path","/Медиатека/Софт/Android/YadiskUploader_android.apk")
                .put("android_version_path","/Медиатека/Софт/Android/YadiskUploader_android_версия.txt");
        return AppConfig.parse(data.toString());
    }
    @Test public void allGetRedirectStatusesAndRelativeLocationsWorkWithoutToken()throws Exception{
        NetworkDisk disk=new NetworkDisk();
        for(int code:new int[]{301,302,303,307,308})disk.queue(code,"not file contents","/next-"+code);
        disk.queue(200,"version",null);ByteArrayOutputStream out=new ByteArrayOutputStream();
        disk.download("/version.txt",out,7,(a,b)->{});
        assertEquals("version",out.toString("UTF-8"));assertEquals(6,disk.opened.size());
        assertEquals("https://download.example/next-308",disk.addresses.get(5));
        for(boolean auth:disk.auth)assertFalse(auth);
        for(int i=0;i<5;i++)assertFalse(disk.opened.get(i).bodyRead);disk.allClosed();
    }
    @Test public void updateCheckReadsConfiguredVersionThrough302()throws Exception{
        NetworkDisk disk=new NetworkDisk();AppConfig config=config();String version="1.1.5\n";
        disk.metadata.put(config.androidApkPath,new DiskClient.Meta(10,"file"));
        disk.metadata.put(config.androidVersionPath,new DiskClient.Meta(version.length(),"file"));
        disk.queue(302,"","https://storage.example/version");disk.queue(200,version,null);
        assertEquals("1.1.5",new AndroidUpdate(config,disk).check().version);
        assertEquals(List.of(config.androidVersionPath),disk.paths);disk.allClosed();
    }
    @Test public void apkDownloadFollowsRedirectAndKeepsExactBytes()throws Exception{
        NetworkDisk disk=new NetworkDisk();String path=config().androidApkPath;
        disk.metadata.put(path,new DiskClient.Meta(8,"file"));disk.queue(302,"","/apk");disk.queue(200,"APK-data",null);
        File parent=Files.createTempDirectory("apk-redirect").toFile(),file=new File(parent,"update.apk");
        try{disk.downloadTo(path,file,(a,b)->{});assertArrayEquals("APK-data".getBytes(StandardCharsets.UTF_8),Files.readAllBytes(file.toPath()));}
        finally{file.delete();parent.delete();}disk.allClosed();
    }
    @Test public void registrySaveVerifiesRedirectedReadAndReleasesLock()throws Exception{
        NetworkDisk disk=new NetworkDisk();String original="2025.12.24 Earlier\n";
        LocalDate day=LocalDate.of(2027,1,2);String expected=original+"2027.01.02 Праздник\n";
        disk.metadata.put(REGISTRY,new DiskClient.Meta(original.getBytes(StandardCharsets.UTF_8).length,"file"));
        disk.queue(302,"","/registry-old");disk.queue(200,original,null);
        disk.queue(302,"","/registry-current");disk.queue(200,original,null);
        Connection put=disk.queue(201,"",null);
        put.responseHook=()->disk.metadata.put(REGISTRY,new DiskClient.Meta(expected.getBytes(StandardCharsets.UTF_8).length,"file"));
        disk.queue(302,"","/registry-new");disk.queue(200,expected,null);
        new DateRegistry(config(),disk).save(day,"Праздник");
        assertEquals(expected,put.sent.toString("UTF-8"));assertFalse(disk.released);disk.allClosed();
    }
    @Test public void registryFirstCreationCanVerifyRedirectedDownload()throws Exception{
        NetworkDisk disk=new NetworkDisk();String expected="2027.01.02 Праздник\n";
        Connection put=disk.queue(201,"",null);
        put.responseHook=()->disk.metadata.put(REGISTRY,new DiskClient.Meta(expected.getBytes(StandardCharsets.UTF_8).length,"file"));
        disk.queue(302,"","/created");disk.queue(200,expected,null);
        new DateRegistry(config(),disk).save(LocalDate.of(2027,1,2),"Праздник");
        assertEquals(expected,put.sent.toString("UTF-8"));assertFalse(disk.released);disk.allClosed();
    }
    @Test public void uploadRedirectsReplayPutWithSameBytesAndNoToken()throws Exception{
        for(int code:new int[]{301,302,307,308}){
            NetworkDisk disk=new NetworkDisk();disk.queue(code,"","https://upload2.example/file");disk.queue(201,"",null);
            byte[] data="Приписка".getBytes(StandardCharsets.UTF_8);
            assertTrue(disk.upload(REGISTRY,data.length,()->new ByteArrayInputStream(data),true,(a,b)->{}));
            assertEquals(List.of("PUT","PUT"),disk.methods);
            for(Connection c:disk.opened)assertArrayEquals(data,c.sent.toByteArray());
            for(boolean auth:disk.auth)assertFalse(auth);disk.allClosed();
        }
    }
    @Test public void upload303CannotReportSuccessfulWrite()throws Exception{
        NetworkDisk disk=new NetworkDisk();disk.queue(303,"","/get-only");
        assertThrows(DiskClient.RedirectError.class,()->disk.upload(REGISTRY,1,()->new ByteArrayInputStream(new byte[]{1}),true,(a,b)->{}));
        assertEquals(1,disk.opened.size());disk.allClosed();
    }
    @Test public void apiGetCanRedirectOnlyOnAuthenticatedApiOrigin()throws Exception{
        NetworkDisk disk=new NetworkDisk();disk.queue(302,"","/v1/disk/new");disk.queue(200,"{\"ok\":true}",null);
        assertTrue(disk.api("GET","https://cloud-api.yandex.net/v1/disk/old",200).getBoolean("ok"));
        assertEquals(List.of(true,true),disk.auth);disk.allClosed();
        NetworkDisk bad=new NetworkDisk();bad.queue(302,"","https://other.example/collect");
        assertThrows(DiskClient.RedirectError.class,()->bad.api("GET","https://cloud-api.yandex.net/v1/disk",200));
        assertEquals(1,bad.opened.size());bad.allClosed();
    }
    @Test public void unsafeOrMissingLocationNeverOpensNextConnection()throws Exception{
        for(String target:Arrays.asList(null,"","http://storage.example/file","file:///secret","https://token@storage.example/file","https://storage.example:444/file","https://storage.example/bad path")){
            NetworkDisk disk=new NetworkDisk();disk.queue(302,"",target);
            assertThrows(String.valueOf(target),DiskClient.RedirectError.class,()->disk.get(START,false));
            assertEquals(1,disk.opened.size());disk.allClosed();
        }
    }
    @Test public void loopsAndExcessiveRedirectsStopAndCloseConnections()throws Exception{
        NetworkDisk loop=new NetworkDisk();loop.queue(302,"",START);
        assertThrows(DiskClient.RedirectError.class,()->loop.get(START,false));loop.allClosed();
        NetworkDisk chain=new NetworkDisk();for(int i=0;i<6;i++)chain.queue(302,"","/step"+i);
        assertThrows(DiskClient.RedirectError.class,()->chain.get(START,false));assertEquals(6,chain.opened.size());chain.allClosed();
    }
    @Test public void cancellationAtRedirectClosesCurrentConnection()throws Exception{
        NetworkDisk disk=new NetworkDisk();Connection c=disk.queue(302,"","/next");c.responseHook=disk.cancel::cancel;
        assertThrows(DiskClient.Cancelled.class,()->disk.get(START,false));assertEquals(1,disk.opened.size());disk.allClosed();
    }
    @Test public void final404RemainsMissingAndBadSizeIsNotAccepted()throws Exception{
        NetworkDisk missing=new NetworkDisk();missing.queue(302,"","/missing");missing.queue(404,"",null);
        assertEquals(404,assertThrows(DiskClient.DiskError.class,()->missing.download("/file",new ByteArrayOutputStream(),1,(a,b)->{})).status);missing.allClosed();
        NetworkDisk shortFile=new NetworkDisk();shortFile.queue(302,"","/short");shortFile.queue(200,"x",null);
        assertThrows(IOException.class,()->shortFile.download("/file",new ByteArrayOutputStream(),2,(a,b)->{}));shortFile.allClosed();
    }
}
