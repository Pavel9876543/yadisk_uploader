package ru.pavel9876543.yadiskuploader;

import org.junit.Test;
import java.nio.charset.StandardCharsets;
import java.time.LocalDate;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.HashSet;
import static org.junit.Assert.*;

public class DateRegistryTest {
    static final LocalDate DAY=LocalDate.of(2025,12,25);
    static final String JSON="""
      {"app":{"name":"YadiskUploader","version":"1.1.0","update_path":"/Updates"},
       "question":"Тип","options":[
        {"label":"Фото","question":"Тип фото","options":[
         {"id":"photo","label":"Фото","yadisk_path":"/Media/{year}/<date>/Фото","extensions":[".jpg"]},
         {"id":"raw","label":"Исходные","yadisk_path":"/Media/{year}/<date>/Исходники/Фото","extensions":[".cr3"]}]},
        {"id":"video","label":"Видео","yadisk_path":"/Media/{year}/<date>/Видео","extensions":[".mp4"]}],
       "date_suffixes":["Рождество"]}
      """;
    static class MemoryStore implements DateRegistry.Store {
        final Map<String,byte[]> files=new HashMap<>();
        final Set<String> dirs=new HashSet<>(Set.of("/","/Updates"));
        final List<String> moves=new ArrayList<>();
        @Override public byte[] read(String path,int max){return files.get(path);}
        @Override public void write(String path,byte[] content){files.put(path,content);}
        @Override public void ensureDir(String path){throw new AssertionError("Registry must never create parent directories");}
        @Override public void requireDir(String path)throws Exception{
            if(!dirs.contains(path)||files.containsKey(path))throw new java.io.IOException("Папка не найдена: "+path);
        }
        @Override public boolean mkdirUnique(String path){return dirs.add(path);}
        @Override public void remove(String path){dirs.remove(path);}
        @Override public Map<String,String> list(String path){
            Map<String,String> result=new LinkedHashMap<>();
            String prefix=path.replaceAll("/+$","")+"/";
            for(String value:dirs)if(value.startsWith(prefix)&&value.length()>prefix.length()&&!value.substring(prefix.length()).contains("/"))
                result.put(value.substring(prefix.length()),"dir");
            for(String value:files.keySet())if(value.startsWith(prefix)&&!value.substring(prefix.length()).contains("/"))
                result.put(value.substring(prefix.length()),"file");
            return result;
        }
        @Override public void move(String source,String target){
            if(dirs.contains(target)||files.containsKey(target))throw new IllegalStateException("Conflict");
            moves.add(source+" -> "+target);dirs.remove(source);dirs.add(target);
        }
    }
    @Test public void configParsesSameDateAliasesAndDefaults()throws Exception{
        AppConfig config=AppConfig.parse(JSON);
        assertFalse(config.askSuffix);
        assertEquals(3,config.destinations.size());
        assertEquals("/Media/2025/2025.12.25 Рождество/Фото",config.destinations.get(0).resolve(DAY,"Рождество"));
        assertTrue(config.destinations.get(0).accepts("PHOTO.JPG"));
        assertFalse(config.destinations.get(0).accepts("movie.mp4"));
        assertTrue(AppConfig.parse(JSON.replace("\"date_suffixes\"","\"ask_date_suffix\":true,\"date_suffixes\"")).askSuffix);
        assertEquals("/2025.12.25",AppConfig.format(AppConfig.normalizeTemplate("/{date}"),DAY,"2025.12.25"));
    }
    @Test public void sharedRegistryPreservesOtherDatesAndDeletesRecord()throws Exception{
        MemoryStore disk=new MemoryStore();
        DateRegistry registry=new DateRegistry(AppConfig.parse(JSON),disk);
        assertEquals("/Updates/YadiskUploader_date_suffixes.txt",registry.path);
        assertNull(registry.lookup(DAY));
        registry.save(DAY,"Рождество");
        registry.save(DAY.plusDays(1),"Гости");
        registry.save(DAY,"Новое");
        assertEquals("Новое",registry.lookup(DAY));
        assertEquals("Гости",registry.lookup(DAY.plusDays(1)));
        assertTrue(new String(disk.files.get(registry.path),StandardCharsets.UTF_8).contains("2025.12.25 Новое"));
        assertFalse(disk.dirs.contains(registry.path+".lock"));
        registry.save(DAY,"");assertNull(registry.lookup(DAY));
    }
    @Test public void lockAndMalformedRegistryProtectExistingData()throws Exception{
        MemoryStore disk=new MemoryStore();DateRegistry registry=new DateRegistry(AppConfig.parse(JSON),disk);
        disk.dirs.add(registry.path+".lock");
        try{registry.save(DAY,"Рождество");fail();}catch(IllegalStateException expected){}
        disk.dirs.remove(registry.path+".lock");
        disk.files.put(registry.path,"bad".getBytes(StandardCharsets.UTF_8));
        try{registry.save(DAY,"Рождество");fail();}catch(IllegalArgumentException expected){}
        assertEquals("bad",new String(disk.files.get(registry.path),StandardCharsets.UTF_8));
    }
    @Test public void onlyDateFolderIsInspectedOrRenamed()throws Exception{
        MemoryStore disk=new MemoryStore();AppConfig config=AppConfig.parse(JSON);DateRegistry registry=new DateRegistry(config,disk);
        registry.save(DAY,"Рождество");
        String parent="/Media/2025",old=parent+"/2025.12.25 Другая",target=parent+"/2025.12.25 Рождество";
        disk.dirs.addAll(List.of(parent,old,old+"/Фото",old+"/Видео",parent+"/2025.12.24",parent+"/2025.12.250"));
        DateRegistry.Report report=registry.inspect(DAY);
        assertEquals(1,report.matches.size());
        assertEquals(1,DateRegistry.plans(config.destinations,DAY,"Рождество").size());
        assertEquals(old,report.matches.get(0).source);
        assertEquals(target,report.matches.get(0).target);
        registry.rename(DAY,report.matches.get(0));
        assertEquals(List.of(old+" -> "+target),disk.moves);
    }
    @Test public void noOverwriteAndStaleRenameIsRejected()throws Exception{
        MemoryStore disk=new MemoryStore();DateRegistry registry=new DateRegistry(AppConfig.parse(JSON),disk);registry.save(DAY,"Рождество");
        String parent="/Media/2025",old=parent+"/2025.12.25",target=parent+"/2025.12.25 Рождество";
        disk.dirs.addAll(List.of(parent,old,target));DateRegistry.Match conflict=registry.inspect(DAY).matches.stream()
                .filter(m->m.source.equals(old)).findFirst().get();
        assertTrue(conflict.conflict);
        try{registry.rename(DAY,conflict);fail();}catch(IllegalStateException expected){}
        disk.dirs.remove(target);DateRegistry.Match stale=registry.inspect(DAY).matches.get(0);
        registry.save(DAY,"Иное");
        try{registry.rename(DAY,stale);fail();}catch(IllegalStateException expected){}
        assertTrue(disk.moves.isEmpty());
    }
    @Test public void apkVersionFileSupportsOptionalHash()throws Exception{
        AndroidUpdate.Release release=AndroidUpdate.parse(("1.1.0\nsha256="+"a".repeat(64)).getBytes(StandardCharsets.UTF_8));
        assertEquals("1.1.0",release.version);assertEquals("a".repeat(64),release.sha256);
        try{AndroidUpdate.parse("bad version".getBytes(StandardCharsets.UTF_8));fail();}catch(java.io.IOException expected){}
    }
    @Test public void explicitJsonPathOverridesUpdateFolder()throws Exception{
        AppConfig config=AppConfig.parse(JSON.replace("\"update_path\":\"/Updates\"", "\"update_path\":\"/Updates\",\"date_suffixes_path\":\"/Shared/Приписки.txt\""));
        MemoryStore disk=new MemoryStore();disk.dirs.add("/Shared");
        DateRegistry registry=new DateRegistry(config,disk);registry.save(DAY,"Рождество");
        assertEquals("/Shared/Приписки.txt",registry.path);
        assertTrue(disk.files.containsKey(registry.path));assertEquals(1,disk.files.size());
    }
    @Test public void missingParentIsAnErrorAndIsNeverCreated()throws Exception{
        MemoryStore disk=new MemoryStore();disk.dirs.remove("/Updates");
        DateRegistry registry=new DateRegistry(AppConfig.parse(JSON),disk);
        assertThrows(java.io.IOException.class,()->registry.save(DAY,"Праздник"));
        assertThrows(java.io.IOException.class,()->registry.lookup(DAY));
        assertTrue(disk.files.isEmpty());assertFalse(disk.dirs.contains("/Updates"));
        assertFalse(disk.dirs.contains(registry.path+".lock"));
    }
    @Test public void invalidExplicitRegistryPathIsRejected()throws Exception{
        for(String path:List.of("relative.txt","/Shared/","/Shared/.txt","/Shared/a.json","/Shared/../a.txt","/Shared/a\nb.txt")){
            org.json.JSONObject root=new org.json.JSONObject(JSON);
            root.getJSONObject("app").put("date_suffixes_path",path);
            assertThrows(path,IllegalArgumentException.class,()->AppConfig.parse(root.toString()));
        }
    }
    @Test public void rootFolderSupportsCreatingTextRegistry()throws Exception{
        AppConfig config=AppConfig.parse(JSON.replace("/Updates","/"));MemoryStore disk=new MemoryStore();
        DateRegistry registry=new DateRegistry(config,disk);registry.save(DAY,"Праздник");
        assertEquals("/YadiskUploader_date_suffixes.txt",registry.path);assertEquals("Праздник",registry.lookup(DAY));
    }
    @Test public void failedWriteReleasesLockAndDoesNotReportSuccess()throws Exception{
        MemoryStore disk=new MemoryStore(){@Override public void write(String path,byte[] content){throw new IllegalStateException("write failed");}};
        DateRegistry registry=new DateRegistry(AppConfig.parse(JSON),disk);
        assertThrows(IllegalStateException.class,()->registry.save(DAY,"Праздник"));
        assertFalse(disk.dirs.contains(registry.path+".lock"));assertTrue(disk.files.isEmpty());
    }
    @Test public void silentlyLostWriteFailsReadbackVerification()throws Exception{
        MemoryStore disk=new MemoryStore(){@Override public void write(String path,byte[] content){}};
        DateRegistry registry=new DateRegistry(AppConfig.parse(JSON),disk);
        assertThrows(IllegalStateException.class,()->registry.save(DAY,"Праздник"));assertFalse(disk.dirs.contains(registry.path+".lock"));
    }

}
