package ru.pavel9876543.yadiskuploader;

import org.junit.Test;
import java.io.IOException;
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicReference;
import static org.junit.Assert.*;

public class UploadEngineTest {
    static List<MediaSelection.Item> items(String... names){
        List<MediaSelection.Item> items=new ArrayList<>();
        for(String name:names)items.add(new MediaSelection.Item(null,name,4));return items;
    }
    static UploadEngine.Result run(DiskClient disk,String... names)throws Exception{
        return UploadEngine.upload(null,disk,"/Media",items(names),(done,total,completed,count)->{});
    }
    static class RecordingDisk extends DiskClient {
        final AtomicInteger active=new AtomicInteger(),videos=new AtomicInteger(),maxPhotos=new AtomicInteger();
        final List<String> events=Collections.synchronizedList(new ArrayList<>());
        final CountDownLatch photos=new CountDownLatch(4);
        RecordingDisk(){super("test-token");}
        @Override public void ensureDir(String path){}
        boolean transfer(String path,boolean video)throws Exception{
            int current=active.incrementAndGet();
            try{
                events.add("start:"+path);
                if(video){assertEquals("Videos must not overlap any other transfer",1,current);assertEquals(1,videos.incrementAndGet());}
                else{
                    assertEquals(0,videos.get());maxPhotos.accumulateAndGet(current,Math::max);
                    if(path.contains("batch")){photos.countDown();assertTrue("Four photo workers should run",photos.await(3,TimeUnit.SECONDS));}
                }
                Thread.sleep(15);cancel.check();
                if(path.contains("error"))throw new IOException("File error");
                return !path.contains("skip");
            }finally{if(video)videos.decrementAndGet();events.add("finish:"+path);active.decrementAndGet();}
        }
        @Override boolean upload(String path,long size,Input input,boolean overwrite,Progress progress)throws Exception{
            assertFalse(overwrite);assertFalse(MediaSelection.isVideo(path));return transfer(path,false);
        }
        @Override boolean uploadVideo(String path,long size,Input input,Progress progress)throws Exception{
            assertTrue(MediaSelection.isVideo(path));return transfer(path,true);
        }
    }
    @Test public void videosRunSequentiallyAndPhotosStillUseFourWorkers()throws Exception{
        RecordingDisk disk=new RecordingDisk();
        UploadEngine.Result result=run(disk,"batch1.jpg","batch2.jpg","batch3.cr3","batch4.heic","one.MP4","two.mov","after.jpg");
        assertEquals(7,result.uploaded);assertTrue(result.errors.toString(),result.errors.isEmpty());assertEquals(4,disk.maxPhotos.get());
        assertTrue(disk.events.indexOf("finish:/Media/one.MP4")<disk.events.indexOf("start:/Media/two.mov"));
        assertTrue(disk.events.indexOf("finish:/Media/two.mov")<disk.events.indexOf("start:/Media/after.jpg"));
        assertEquals(0,disk.active.get());
    }
    @Test public void normalizedVideoCollisionFailsBeforeAnyUpload()throws Exception{
        RecordingDisk disk=new RecordingDisk();
        IOException error=assertThrows(IOException.class,()->run(disk,"clip.mov","CLIP.mkv"));
        assertTrue(error.getMessage().contains("одинаковое имя"));assertTrue(disk.events.isEmpty());
    }
    @Test public void errorsAndSkipsDoNotPreventFollowingVideos()throws Exception{
        RecordingDisk disk=new RecordingDisk();UploadEngine.Result result=run(disk,"error.mp4","skip.mov","ok.mp4");
        assertEquals(1,result.uploaded);assertEquals(1,result.skipped);assertEquals(1,result.errors.size());
        assertTrue(result.errors.get(0).contains("error.mp4"));assertEquals(0,disk.active.get());
    }
    @Test public void cancellationStopsBeforeStartingNextVideo()throws Exception{
        RecordingDisk disk=new RecordingDisk(){
            @Override boolean uploadVideo(String path,long size,Input input,Progress progress)throws Exception{
                events.add(path);cancel.cancel();cancel.check();return true;
            }
        };
        assertThrows(DiskClient.Cancelled.class,()->run(disk,"one.mp4","two.mp4"));
        assertEquals(List.of("/Media/one.mp4"),disk.events);
    }
    @Test public void interruptedCallerWaitsForRunningTransfersToExit()throws Exception{
        CountDownLatch started=new CountDownLatch(1),release=new CountDownLatch(1),exited=new CountDownLatch(1);
        RecordingDisk disk=new RecordingDisk(){
            @Override boolean upload(String path,long size,Input input,boolean overwrite,Progress progress){
                started.countDown();
                try{
                    while(true){try{release.await();return true;}catch(InterruptedException ignored){}}
                }finally{exited.countDown();}
            }
        };
        AtomicReference<Throwable> failure=new AtomicReference<>();
        Thread caller=new Thread(()->{try{run(disk,"one.jpg");}catch(Throwable e){failure.set(e);}});
        caller.start();
        try{
            assertTrue(started.await(3,TimeUnit.SECONDS));caller.interrupt();
            caller.join(150);assertTrue("Caller must wait until the connection finishes",caller.isAlive());
        }finally{release.countDown();caller.join(3000);}
        assertFalse(caller.isAlive());assertEquals(0,exited.getCount());assertTrue(failure.get() instanceof InterruptedException);
    }
    @Test public void nestedDirectoriesArePreparedAndEmptyInputCompletes()throws Exception{
        List<String> dirs=new ArrayList<>();RecordingDisk disk=new RecordingDisk(){
            @Override public void ensureDir(String path){dirs.add(path);}
        };
        assertEquals(2,run(disk,"nested/one.mp4","nested/two.mp4").uploaded);assertEquals(List.of("/Media/nested"),dirs);
        assertEquals(0,run(disk).uploaded);
    }
}
