package ru.pavel9876543.yadiskuploader;

import android.content.ContentResolver;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.CompletionService;
import java.util.concurrent.ExecutorCompletionService;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.TimeUnit;

final class UploadEngine {
    interface Progress{void report(long done,long total,int completed,int count);}
    static final class Result{
        int uploaded,skipped;final List<String> errors=new ArrayList<>();
    }
    static final class FileResult{
        final MediaSelection.Item item;final boolean uploaded;final String error;
        FileResult(MediaSelection.Item item,boolean uploaded,String error){this.item=item;this.uploaded=uploaded;this.error=error;}
    }
    static final class Tracker{
        final long total;final int count;final Progress listener;
        final Map<MediaSelection.Item,Long> active=new HashMap<>();
        long completedBytes,last;int completed;
        Tracker(List<MediaSelection.Item> items,Progress progress){
            count=items.size();listener=progress;
            long sum=0;boolean known=true;
            for(MediaSelection.Item i:items){if(i.size<0)known=false;else sum+=i.size;}
            total=known?sum:-1;
        }
        synchronized void update(MediaSelection.Item item,long value,boolean finish){
            if(finish){completedBytes+=item.size>=0?item.size:active.getOrDefault(item,0L);active.remove(item);completed++;}
            else active.put(item,item.size>=0?Math.min(value,item.size):value);
            long now=System.nanoTime();
            if(finish||now-last>=100_000_000L){last=now;long done=completedBytes;for(long n:active.values())done+=n;
                listener.report(done,total,completed,count);}
        }
    }
    static Result upload(ContentResolver resolver,DiskClient disk,String remote,List<MediaSelection.Item> items,Progress progress)throws Exception{
        Tracker tracker=new Tracker(items,progress);
        Set<String> targets=new HashSet<>();
        for(MediaSelection.Item item:items){
            if(!MediaSelection.isVideo(item.relative))continue;
            String target=MediaSelection.uploadName(item.relative);
            if(!targets.add(target.toLowerCase(java.util.Locale.ROOT)))
                throw new java.io.IOException("Файлы получат одинаковое имя на Диске: "+target);
        }
        Set<String> created=new HashSet<>();
        for(MediaSelection.Item item:items){
            disk.cancel.check();
            String target=DateRegistry.join(remote,item.relative);
            String parent=target.substring(0,target.lastIndexOf('/'));
            if(created.add(parent))disk.ensureDir(parent.isEmpty()?"/":parent);
        }
        ExecutorService pool=Executors.newFixedThreadPool(4);
        CompletionService<FileResult> completion=new ExecutorCompletionService<>(pool);
        Set<Future<FileResult>> futures=new HashSet<>();
        Result result=new Result();int submitted=0,finished=0;boolean videoRunning=false;
        try{
            while(finished<items.size()){
                disk.cancel.check();
                while(submitted<items.size()&&submitted-finished<4){
                    if(videoRunning)break;
                    MediaSelection.Item item=items.get(submitted);
                    boolean video=MediaSelection.isVideo(item.relative);
                    // A video starts only after all prior photos finish; its rename is part of the task.
                    if(video&&!futures.isEmpty())break;
                    submitted++;videoRunning=video;
                    futures.add(completion.submit(()->{
                        try{
                            String target=DateRegistry.join(remote,item.relative);
                            DiskClient.Input input=()->resolver.openInputStream(item.uri);
                            DiskClient.Progress fileProgress=(done,total)->tracker.update(item,done,false);
                            boolean uploaded=video?disk.uploadVideo(target,item.size,input,fileProgress):
                                    disk.upload(target,item.size,input,false,fileProgress);
                            return new FileResult(item,uploaded,null);
                        }catch(DiskClient.Cancelled e){throw e;}
                        catch(Exception e){return new FileResult(item,false,UserErrors.message(e));}
                    }));
                }
                Future<FileResult> future=completion.poll(250,TimeUnit.MILLISECONDS);
                if(future==null)continue;
                futures.remove(future);FileResult outcome;
                try{outcome=future.get();}
                catch(ExecutionException e){
                    if(e.getCause() instanceof Exception)throw (Exception)e.getCause();
                    throw e;
                }
                finished++;
                if(MediaSelection.isVideo(outcome.item.relative))videoRunning=false;
                if(outcome.error!=null)result.errors.add(outcome.item.relative+": "+outcome.error);
                else if(outcome.uploaded)result.uploaded++;else result.skipped++;
                tracker.update(outcome.item,outcome.item.size,true);
            }
            disk.cancel.check();return result;
        }finally{
            for(Future<FileResult> f:futures)if(!f.isDone())f.cancel(true);
            pool.shutdownNow();
            // The caller must not start another transfer while a cancelled connection still runs.
            boolean interrupted=Thread.interrupted();
            try{
                while(true){
                    try{if(pool.awaitTermination(1,TimeUnit.SECONDS))break;}
                    catch(InterruptedException e){interrupted=true;}
                    disk.cancel.cancel();
                }
            }finally{if(interrupted)Thread.currentThread().interrupt();}
        }
    }
}
