package ru.pavel9876543.yadiskuploader;

import org.json.JSONObject;
import org.junit.Test;
import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.List;
import static org.junit.Assert.*;

public class DiskClientTest {
    static class Connection extends HttpURLConnection {
        final int status;final byte[] response;final ByteArrayOutputStream sent=new ByteArrayOutputStream();boolean closed;
        Connection(int status,String body)throws Exception{super(new URL("https://cloud-api.yandex.net"));this.status=status;response=body.getBytes(java.nio.charset.StandardCharsets.UTF_8);}
        public void connect(){}public void disconnect(){closed=true;}public boolean usingProxy(){return false;}
        public int getResponseCode(){return status;}
        public InputStream getInputStream(){return new ByteArrayInputStream(response);}
        public OutputStream getOutputStream(){return sent;}
    }
    static class NetworkDisk extends DiskClient {
        final ArrayDeque<Connection> responses=new ArrayDeque<>();
        final List<String> requests=new ArrayList<>();
        NetworkDisk(){super("test-token");}
        @Override HttpURLConnection connect(String address,String method,boolean auth)throws Exception{
            cancel.check();requests.add(method+" "+address);return responses.remove();
        }
        @Override Meta meta(String path){return null;}
    }
    @Test public void asynchronousResponsesRequireValidOperationLink()throws Exception{
        for(String href:List.of("","http://cloud-api.yandex.net/v1/disk/operations/id","https://other.example/v1/disk/operations/id",
                "https://cloud-api.yandex.net/v1/disk/resources/id","https://cloud-api.yandex.net/v1/disk/operations/",
                "https://token@cloud-api.yandex.net/v1/disk/operations/id","https://cloud-api.yandex.net:444/v1/disk/operations/id")){
            NetworkDisk disk=new NetworkDisk();Connection c=new Connection(202,new JSONObject().put("href",href).toString());disk.responses.add(c);
            assertThrows(href,IOException.class,()->disk.api("POST","https://cloud-api.yandex.net",202));assertTrue(c.closed);
        }
        assertTrue(DiskClient.operationLink("https://cloud-api.yandex.net/v1/disk/operations/id"));
    }
    @Test public void asynchronousMoveWaitsForSuccess()throws Exception{
        NetworkDisk disk=new NetworkDisk();
        disk.responses.add(new Connection(202,"{\"href\":\"https://cloud-api.yandex.net/v1/disk/operations/test\"}"));
        disk.responses.add(new Connection(200,"{\"status\":\"in-progress\"}"));
        disk.responses.add(new Connection(200,"{\"status\":\"success\"}"));
        disk.move("/without_extension","/movie.mp4");assertEquals(3,disk.requests.size());
        assertTrue(disk.requests.get(0).contains("overwrite=false"));
    }
    @Test public void failedOrUnknownOperationIsNeverReportedAsSuccess()throws Exception{
        for(String status:List.of("failed","unknown","")){
            NetworkDisk disk=new NetworkDisk();
            disk.responses.add(new Connection(202,"{\"href\":\"https://cloud-api.yandex.net/v1/disk/operations/test\"}"));
            disk.responses.add(new Connection(200,new JSONObject().put("status",status).toString()));
            assertThrows(IOException.class,()->disk.move("/without_extension","/movie.mp4"));assertEquals(2,disk.requests.size());
        }
    }
    @Test public void photoUploadStillUsesOriginalPathWithoutOverwrite()throws Exception{
        NetworkDisk disk=new NetworkDisk();
        disk.responses.add(new Connection(200,"{\"href\":\"https://upload.example/file\"}"));
        Connection put=new Connection(201,"");disk.responses.add(put);
        assertTrue(disk.upload("/photo.JPG",3,()->new ByteArrayInputStream(new byte[]{1,2,3}),false,(a,b)->{}));
        assertTrue(disk.requests.get(0).contains("path=%2Fphoto.JPG"));assertTrue(disk.requests.get(0).contains("overwrite=false"));
        assertArrayEquals(new byte[]{1,2,3},put.sent.toByteArray());assertTrue(put.closed);
    }
    @Test public void cancelledTransferClosesConnection()throws Exception{
        NetworkDisk disk=new NetworkDisk();disk.responses.add(new Connection(200,"{\"href\":\"https://upload.example/file\"}"));
        Connection put=new Connection(201,"");disk.responses.add(put);
        assertThrows(DiskClient.Cancelled.class,()->disk.upload("/photo.jpg",3,()->new ByteArrayInputStream(new byte[]{1,2,3}),false,
                (done,total)->{if(done>0)disk.cancel.cancel();}));assertTrue(put.closed);
    }
    @Test public void unreadableSourceIsNotRetriedAsNetworkError()throws Exception{
        NetworkDisk disk=new NetworkDisk();disk.responses.add(new Connection(200,"{\"href\":\"https://upload.example/file\"}"));
        Connection put=new Connection(201,"");disk.responses.add(put);
        assertThrows(DiskClient.SourceError.class,()->disk.upload("/photo.jpg",3,()->{throw new java.io.FileNotFoundException("gone");},false,(a,b)->{}));
        assertTrue(put.closed);assertEquals(2,disk.requests.size());
    }
    @Test public void changedSourceSizeIsRejectedWithoutRetry()throws Exception{
        for(int actual:List.of(2,4)){
            NetworkDisk disk=new NetworkDisk();disk.responses.add(new Connection(200,"{\"href\":\"https://upload.example/file\"}"));
            disk.responses.add(new Connection(201,""));
            assertThrows(DiskClient.SourceError.class,()->disk.upload("/photo.jpg",3,()->new ByteArrayInputStream(new byte[actual]),false,(a,b)->{}));
            assertEquals(2,disk.requests.size());
        }
    }
    @Test public void cancellationDoesNotPreventReleasingOurRegistryLock()throws Exception{
        NetworkDisk cleanup=new NetworkDisk();cleanup.responses.add(new Connection(204,""));
        DiskClient disk=new DiskClient("test-token"){@Override DiskClient cleanupClient(){return cleanup;}};
        disk.cancel.cancel();Thread.currentThread().interrupt();
        try{
            disk.releaseLock("/Shared/registry.txt.lock");
            assertTrue(Thread.currentThread().isInterrupted());assertTrue(disk.cancel.cancelledForUi());
            assertEquals(1,cleanup.requests.size());assertTrue(cleanup.requests.get(0).startsWith("DELETE "));
        }finally{Thread.interrupted();}
    }

}
