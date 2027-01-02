package ru.pavel9876543.yadiskuploader;

import org.junit.Test;
import java.io.ByteArrayInputStream;
import java.io.IOException;
import java.io.InputStream;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import static org.junit.Assert.*;

public class VideoUploadTest {
    static final String TARGET="/Видео/Вложенная папка/Запись.mp4";
    static final byte[] DATA={1,2,3,4};
    static class MemoryDisk extends DiskClient {
        final Map<String,Meta> files=new HashMap<>();
        final List<String> events=new ArrayList<>();
        String temporary;int uploads,moves;boolean loseMoveResponse,failMove,shortUpload,cancelUpload,conflict;
        MemoryDisk(){super("test-token");}
        @Override Meta meta(String path){return files.get(path);}
        @Override boolean upload(String path,long size,Input input,boolean overwrite,Progress progress)throws Exception{
            uploads++;temporary=path;events.add("upload");
            assertTrue("Only the unique staging file may be replaced on retry",overwrite);
            assertFalse(path.substring(path.lastIndexOf('/')+1).contains("."));
            assertEquals(TARGET.substring(0,TARGET.lastIndexOf('/')),path.substring(0,path.lastIndexOf('/')));
            try(InputStream in=input.open()){
                byte[] content=in.readAllBytes();
                long length=shortUpload?content.length-1:content.length;
                files.put(path,new Meta(length,"file"));progress.update(content.length,size);
            }
            if(cancelUpload){cancel.cancel();cancel.check();}
            if(conflict)files.put(TARGET,new Meta(99,"file"));
            return true;
        }
        @Override void verifyVideo(String path,long size)throws Exception{events.add("verify:"+path);super.verifyVideo(path,size);}
        @Override public void move(String from,String to)throws Exception{
            moves++;events.add("move");
            if(failMove)throw new DiskError(403,"");
            if(files.containsKey(to))throw new IOException("Target exists");
            files.put(to,files.remove(from));
            if(loseMoveResponse){loseMoveResponse=false;throw new IOException("Response lost");}
        }
    }
    boolean upload(MemoryDisk disk,long size)throws Exception{
        return disk.uploadVideo(TARGET,size,()->new ByteArrayInputStream(DATA),(done,total)->{});
    }
    @Test public void allVideoExtensionsAreRestoredExactlyAfterUpload()throws Exception{
        for(String extension:List.of("MOV","mkv","avi","MP4","flv","mxf","m2v")){
            MemoryDisk disk=new MemoryDisk();
            String source=TARGET.substring(0,TARGET.lastIndexOf('.'))+"."+extension;
            assertTrue(disk.uploadVideo(source,DATA.length,()->new ByteArrayInputStream(DATA),(done,total)->{}));
            assertEquals(DATA.length,disk.files.get(source).size);
            assertFalse(disk.files.containsKey(disk.temporary));
        }
    }
    @Test public void renameHappensOnlyAfterVerifiedExtensionlessUpload()throws Exception{
        MemoryDisk disk=new MemoryDisk();assertTrue(upload(disk,DATA.length));
        assertEquals(1,disk.uploads);assertEquals(1,disk.moves);
        assertEquals(DATA.length,disk.files.get(TARGET).size);assertFalse(disk.files.containsKey(disk.temporary));
        assertEquals(List.of("upload","verify:"+disk.temporary,"move","verify:"+TARGET),disk.events);
    }
    @Test public void unknownSizeUsesActualTransferredBytes()throws Exception{
        MemoryDisk disk=new MemoryDisk();assertTrue(upload(disk,-1));assertEquals(DATA.length,disk.files.get(TARGET).size);
    }
    @Test public void existingFinalVideoIsSkippedWithoutOpeningSource()throws Exception{
        MemoryDisk disk=new MemoryDisk();disk.files.put(TARGET,new DiskClient.Meta(4,"file"));
        assertFalse(disk.uploadVideo(TARGET,4,()->{throw new AssertionError("Must not open skipped source");},(a,b)->{}));
        assertEquals(0,disk.uploads);assertEquals(0,disk.moves);
    }
    @Test public void existingDirectoryIsAnError()throws Exception{
        MemoryDisk disk=new MemoryDisk();disk.files.put(TARGET,new DiskClient.Meta(0,"dir"));
        assertThrows(IOException.class,()->upload(disk,4));assertEquals(0,disk.uploads);
    }
    @Test public void incompleteRemoteVideoNeverGetsExtension()throws Exception{
        MemoryDisk disk=new MemoryDisk();disk.shortUpload=true;
        IOException error=assertThrows(IOException.class,()->upload(disk,4));
        assertTrue(error.getMessage().contains(disk.temporary));assertEquals(0,disk.moves);assertFalse(disk.files.containsKey(TARGET));
    }
    @Test public void inconsistentSourceSizeNeverGetsExtension()throws Exception{
        MemoryDisk disk=new MemoryDisk();assertThrows(IOException.class,()->upload(disk,5));assertEquals(0,disk.moves);
    }
    @Test public void failedRenamePreservesRecoverableExtensionlessVideo()throws Exception{
        MemoryDisk disk=new MemoryDisk();disk.failMove=true;
        IOException error=assertThrows(IOException.class,()->upload(disk,4));
        assertTrue(error.getMessage().contains(disk.temporary));assertTrue(disk.files.containsKey(disk.temporary));
        assertFalse(disk.files.containsKey(TARGET));
    }
    @Test public void lostMoveResponseIsReconciledWithoutReupload()throws Exception{
        MemoryDisk disk=new MemoryDisk();disk.loseMoveResponse=true;
        assertTrue(upload(disk,4));assertEquals(1,disk.uploads);assertEquals(1,disk.moves);
    }
    @Test public void concurrentFinalFileIsNeverOverwritten()throws Exception{
        MemoryDisk disk=new MemoryDisk();disk.conflict=true;
        assertThrows(IOException.class,()->upload(disk,4));assertEquals(99,disk.files.get(TARGET).size);
        assertEquals(4,disk.files.get(disk.temporary).size);
    }
    @Test public void cancellationNeverRenamesPartialVideo()throws Exception{
        MemoryDisk disk=new MemoryDisk();disk.cancelUpload=true;
        assertThrows(DiskClient.Cancelled.class,()->upload(disk,4));assertEquals(0,disk.moves);
    }
    @Test public void temporaryNameCannotCollideWithAnExtensionlessOriginal()throws Exception{
        MemoryDisk disk=new MemoryDisk();String base=TARGET.substring(0,TARGET.lastIndexOf('.'));
        disk.files.put(base,new DiskClient.Meta(99,"file"));
        assertTrue(upload(disk,4));assertEquals(99,disk.files.get(base).size);
    }
    @Test public void temporaryNameIsUniqueForEveryUploadAttempt()throws Exception{
        MemoryDisk disk=new MemoryDisk();upload(disk,4);String first=disk.temporary;
        disk.files.remove(TARGET);upload(disk,4);assertNotEquals(first,disk.temporary);
    }
    @Test public void videoDetectionPreservesPhotoFormatsAndIsCaseInsensitive(){
        for(String extension:List.of("mp4","MOV","mkv","avi","m4v","mts","m2ts","wmv","webm","mpeg","mpg","3gp","mxf","ts"))
            assertTrue(extension,MediaSelection.isVideo("folder.with.dots/file."+extension));
        for(String name:List.of("a.JPG","raw.CR3","raw.NEF","image.heic","a",".mp4","mp4/photo.jpg"))
            assertFalse(name,MediaSelection.isVideo(name));
    }
}
