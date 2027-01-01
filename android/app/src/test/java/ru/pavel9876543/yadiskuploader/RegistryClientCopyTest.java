package ru.pavel9876543.yadiskuploader;

import org.junit.*;
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.time.LocalDate;
import static org.junit.Assert.*;

public class RegistryClientCopyTest {
    File directory;Store store;DateRegistry registry;
    static final LocalDate DAY=DateRegistryTest.DAY;
    static class Store extends DateRegistryTest.MemoryStore {
        File uploaded;int writes,reads;String remotePath;boolean fail,lost;
        @Override public boolean mkdirUnique(String path){throw new AssertionError("Save must not create remote locks");}
        @Override public void releaseLock(String path){throw new AssertionError("Save must not use remote locks");}
        @Override public void writeFile(String path,File file)throws Exception{
            assertTrue(file.isFile());uploaded=file;writes++;
            if(fail)throw new IOException("Upload failed");
            if(!lost)files.put(path,Files.readAllBytes(file.toPath()));
        }
    }
    @Before public void setup()throws Exception{
        directory=Files.createTempDirectory("registry-copy-tests").toFile();store=new Store();
        registry=new DateRegistry(AppConfig.parse(DateRegistryTest.JSON),store,directory);store.remotePath=registry.path;
        store.files.put(registry.path,"2025.12.24 Earlier\n2025.12.25 Previous\n".getBytes(StandardCharsets.UTF_8));
    }
    @After public void cleanup(){assertEquals(0,directory.list().length);directory.delete();}
    @Test public void existingLockIsIgnoredAndTemporaryUploadCopyIsDeleted()throws Exception{
        store.dirs.add(registry.path+".lock");registry.save(DAY,"New","Previous");
        assertEquals("New",registry.lookup(DAY));assertEquals("Earlier",registry.lookup(DAY.minusDays(1)));
        assertNotNull(store.uploaded);assertFalse(store.uploaded.exists());assertTrue(store.dirs.contains(registry.path+".lock"));
    }
    @Test public void firstRecordCreatesRemoteFileAndCleansLocalCopy()throws Exception{
        store.files.clear();registry.save(DAY,"First",null);assertEquals("First",registry.lookup(DAY));assertFalse(store.uploaded.exists());
    }
    @Test public void confirmedDeletionPreservesOtherDatesAndCleansCopy()throws Exception{
        registry.save(DAY,"","Previous");assertNull(registry.lookup(DAY));assertEquals("Earlier",registry.lookup(DAY.minusDays(1)));assertFalse(store.uploaded.exists());
    }
    @Test public void changedRecordCannotBeReplacedUsingStaleConsent()throws Exception{
        store.files.put(registry.path,"2025.12.25 Changed\n".getBytes(StandardCharsets.UTF_8));
        assertThrows(IllegalStateException.class,()->registry.save(DAY,"New","Previous"));
        assertEquals(0,store.writes);assertEquals("Changed",registry.lookup(DAY));
    }
    @Test public void newRecordAppearingBeforeSaveRequiresConsent()throws Exception{
        assertThrows(IllegalStateException.class,()->registry.save(DAY,"New",null));assertEquals(0,store.writes);
    }
    @Test public void anotherDatesUpdateIsPreservedBeforeOverwrite()throws Exception{
        Store changing=new Store(){@Override public byte[] read(String path,int max){
            if(++reads==2)files.put(path,"2025.12.24 Earlier\n2025.12.25 Previous\n2025.12.26 Added elsewhere\n".getBytes(StandardCharsets.UTF_8));
            return super.read(path,max);
        }};changing.files.putAll(store.files);DateRegistry client=new DateRegistry(AppConfig.parse(DateRegistryTest.JSON),changing,directory);
        client.save(DAY,"New","Previous");assertEquals("Added elsewhere",client.lookup(DAY.plusDays(1)));assertEquals("New",client.lookup(DAY));
    }
    @Test public void sameDateChangedJustBeforeUploadIsNotOverwritten()throws Exception{
        Store changing=new Store(){@Override public byte[] read(String path,int max){
            if(++reads==2)files.put(path,"2025.12.25 Late change\n".getBytes(StandardCharsets.UTF_8));return super.read(path,max);
        }};changing.files.putAll(store.files);DateRegistry client=new DateRegistry(AppConfig.parse(DateRegistryTest.JSON),changing,directory);
        assertThrows(IllegalStateException.class,()->client.save(DAY,"New","Previous"));assertEquals(0,changing.writes);
    }
    @Test public void failedAndUnverifiedWritesAlsoDeleteLocalCopy()throws Exception{
        store.fail=true;assertThrows(IOException.class,()->registry.save(DAY,"New","Previous"));assertFalse(store.uploaded.exists());
        store.fail=false;store.lost=true;assertThrows(IllegalStateException.class,()->registry.save(DAY,"New","Previous"));assertFalse(store.uploaded.exists());
        assertEquals("Previous",registry.lookup(DAY));
    }
    @Test public void malformedFileIsNeverOverwrittenAndCopyIsRemoved()throws Exception{
        store.files.put(registry.path,"bad text".getBytes(StandardCharsets.UTF_8));
        assertThrows(IllegalArgumentException.class,()->registry.save(DAY,"New",null));assertEquals(0,store.writes);
    }
}
