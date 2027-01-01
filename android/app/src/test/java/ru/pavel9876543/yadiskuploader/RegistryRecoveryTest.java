package ru.pavel9876543.yadiskuploader;

import org.junit.Test;
import java.nio.charset.StandardCharsets;
import static org.junit.Assert.*;

public class RegistryRecoveryTest {
    static class Store extends DateRegistryTest.MemoryStore {
        long age=3600;
        @Override public long lockAgeSeconds(String path){return dirs.contains(path)?age:-2;}
    }
    @Test public void explicitRecoveryPreservesRegistryAndAllowsNextSave()throws Exception{
        Store store=new Store();DateRegistry registry=new DateRegistry(AppConfig.parse(DateRegistryTest.JSON),store);
        store.dirs.add(registry.path+".lock");store.files.put(registry.path,"2025.12.24 Earlier\n".getBytes(StandardCharsets.UTF_8));
        assertThrows(IllegalStateException.class,()->registry.save(DateRegistryTest.DAY,"Пасха"));
        assertTrue(store.dirs.contains(registry.path+".lock"));assertTrue(registry.releaseStaleLock());
        registry.save(DateRegistryTest.DAY,"Пасха");assertEquals("Пасха",registry.lookup(DateRegistryTest.DAY));
        assertTrue(new String(store.files.get(registry.path),StandardCharsets.UTF_8).contains("2025.12.24 Earlier"));
    }
    @Test public void activeUnknownAndNonemptyLocksAreNeverRemoved()throws Exception{
        Store store=new Store();DateRegistry registry=new DateRegistry(AppConfig.parse(DateRegistryTest.JSON),store);String lock=registry.path+".lock";
        store.dirs.add(lock);store.age=10;assertThrows(IllegalStateException.class,registry::releaseStaleLock);
        store.age=-1;assertThrows(IllegalStateException.class,registry::releaseStaleLock);
        store.age=3600;store.files.put(lock+"/owner",new byte[]{1});assertThrows(IllegalStateException.class,registry::releaseStaleLock);
        assertTrue(store.dirs.contains(lock));
    }
    @Test public void absentLockDoesNotTouchTheRegistry()throws Exception{
        Store store=new Store();DateRegistry registry=new DateRegistry(AppConfig.parse(DateRegistryTest.JSON),store);
        assertFalse(registry.releaseStaleLock());assertTrue(store.files.isEmpty());
    }
    @Test public void aNewLockAppearingDuringRecoveryIsPreserved()throws Exception{
        Store store=new Store(){int calls;@Override public long lockAgeSeconds(String path){return ++calls==1?3600:5;}};
        DateRegistry registry=new DateRegistry(AppConfig.parse(DateRegistryTest.JSON),store);store.dirs.add(registry.path+".lock");
        assertThrows(IllegalStateException.class,registry::releaseStaleLock);assertTrue(store.dirs.contains(registry.path+".lock"));
    }
}
