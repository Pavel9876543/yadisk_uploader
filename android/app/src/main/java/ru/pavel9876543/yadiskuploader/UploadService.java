package ru.pavel9876543.yadiskuploader;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.ClipData;
import android.content.Context;
import android.content.Intent;
import android.net.Uri;
import android.os.Build;
import android.os.IBinder;
import android.os.Handler;
import android.os.Looper;
import android.os.PowerManager;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.Set;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

public final class UploadService extends Service {
    static final String CHANNEL="uploads", ACTION_CANCEL="ru.pavel9876543.yadiskuploader.CANCEL";
    static final int NOTICE=101;
    static final class State{
        final boolean busy;final String title,detail;final int percent;
        State(boolean busy,String title,String detail,int percent){this.busy=busy;this.title=title;this.detail=detail;this.percent=percent;}
    }
    static volatile State state=new State(false,"Ожидание","Готов к загрузке",0);
    private final ExecutorService executor=Executors.newSingleThreadExecutor();
    private DiskClient.Cancellation cancellation;
    private PowerManager.WakeLock wakeLock;
    private volatile boolean running;
    private int latestStartId;
    private boolean destroyed;
    private final Handler mainHandler=new Handler(Looper.getMainLooper());
    static synchronized void start(Context context,Uri folder,ArrayList<Uri> files,
                                   String remote,Set<String> extensions){
        if(state.busy)throw new IllegalStateException("Загрузка уже выполняется");
        Intent i=new Intent(context,UploadService.class);
        i.putExtra("folder",folder);i.putParcelableArrayListExtra("files",files);i.putExtra("remote",remote);
        i.putStringArrayListExtra("extensions",new ArrayList<>(extensions));
        i.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION | Intent.FLAG_GRANT_PREFIX_URI_PERMISSION);
        if(folder!=null)i.setClipData(ClipData.newRawUri("folder",folder));
        else if(!files.isEmpty()){
            ClipData clip=ClipData.newRawUri("files",files.get(0));
            for(int x=1;x<files.size();x++)clip.addItem(new ClipData.Item(files.get(x)));
            i.setClipData(clip);
        }
        state=new State(true,"Подготовка",remote,-1);
        try{context.startForegroundService(i);}catch(RuntimeException e){state=new State(false,"Ошибка",e.getMessage(),0);throw e;}
    }
    @Override public void onCreate(){
        super.onCreate();
        NotificationManager manager=getSystemService(NotificationManager.class);
        manager.createNotificationChannel(new NotificationChannel(CHANNEL,"Загрузка на Яндекс.Диск",NotificationManager.IMPORTANCE_LOW));
    }
    Notification notification(State s){
        Intent open=new Intent(this,MainActivity.class).addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP);
        PendingIntent content=PendingIntent.getActivity(this,0,open,PendingIntent.FLAG_IMMUTABLE|PendingIntent.FLAG_UPDATE_CURRENT);
        PendingIntent cancel=PendingIntent.getService(this,1,new Intent(this,UploadService.class).setAction(ACTION_CANCEL),
                PendingIntent.FLAG_IMMUTABLE|PendingIntent.FLAG_UPDATE_CURRENT);
        Notification.Builder builder=new Notification.Builder(this,CHANNEL).setSmallIcon(android.R.drawable.stat_sys_upload)
                .setContentTitle(s.title).setContentText(s.detail).setOnlyAlertOnce(true).setOngoing(s.busy)
                .setContentIntent(content).setStyle(new Notification.BigTextStyle().bigText(s.detail));
        if(s.busy)builder.setProgress(100,Math.max(0,s.percent),s.percent<0)
                .addAction(new Notification.Action.Builder(android.R.drawable.ic_menu_close_clear_cancel,"Отменить",cancel).build());
        else builder.setAutoCancel(true);
        return builder.build();
    }
    void publish(State s){
        state=s;try{getSystemService(NotificationManager.class).notify(NOTICE,notification(s));}catch(SecurityException ignored){}
    }
    @Override public int onStartCommand(Intent intent,int flags,int startId){
        latestStartId=startId;
        if(intent==null){stopSelf();return START_NOT_STICKY;}
        if(ACTION_CANCEL.equals(intent.getAction())){
            if(cancellation!=null){DiskClient.Cancellation c=cancellation;new Thread(c::cancel).start();}
            if(running)publish(new State(true,"Отмена…","Ожидание завершения сетевых операций",-1));
            else stopSelf();
            return START_NOT_STICKY;
        }
        if(running)return START_NOT_STICKY;
        running=true;cancellation=new DiskClient.Cancellation();
        try{startForeground(NOTICE,notification(state));}
        catch(RuntimeException e){running=false;state=new State(false,"Не удалось начать загрузку",e.getMessage(),0);stopSelf(startId);return START_NOT_STICKY;}
        try{
            PowerManager power=getSystemService(PowerManager.class);
            wakeLock=power.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK,"YadiskUploader:upload");
            wakeLock.setReferenceCounted(false);wakeLock.acquire();
        }catch(Exception ignored){}
        final Uri folder=intent.getParcelableExtra("folder");
        final ArrayList<Uri> files=intent.getParcelableArrayListExtra("files");
        final String remote=intent.getStringExtra("remote");
        final ArrayList<String> extensions=intent.getStringArrayListExtra("extensions");
        executor.execute(()->{
            State finalState;
            try{
                DiskClient disk=new DiskClient(MainActivity.token(this),cancellation);
                List<MediaSelection.Item> items=MediaSelection.scan(getContentResolver(),folder,files==null?new ArrayList<>():files,
                        new HashSet<>(extensions),cancellation);
                publish(new State(true,"Загрузка",items.size()+" файлов",-1));
                UploadEngine.Result result=UploadEngine.upload(getContentResolver(),disk,remote,items,(done,total,count,all)->{
                    if(cancellation.cancelledForUi())return;
                    int percent=total>0?(int)Math.min(99,done*100.0/total):-1;
                    publish(new State(true,"Загрузка",count+"/"+all+" · "+formatSize(done)+(total>=0?" / "+formatSize(total):""),percent));
                });
                String detail="Загружено: "+result.uploaded+" · Пропущено: "+result.skipped;
                if(result.errors.isEmpty())finalState=new State(false,"Загрузка завершена",detail,100);
                else finalState=new State(false,"Есть ошибки",detail+" · Ошибок: "+result.errors.size()+"\n"+String.join("\n",result.errors.subList(0,Math.min(10,result.errors.size()))),0);
            }catch(Exception e){
                if(cancellation.cancelledForUi())finalState=new State(false,"Загрузка отменена","Завершённые файлы сохранены; незавершённое видео может остаться без расширения",0);
                else finalState=new State(false,"Загрузка не завершена",e.getMessage()==null?"Неизвестная ошибка":e.getMessage(),0);
            }
            State resultState=finalState;
            mainHandler.post(()->{
                if(destroyed)return;
                releaseWakeLock();
                running=false;
                stopForeground(STOP_FOREGROUND_DETACH);
                publish(resultState);
                stopSelfResult(latestStartId);
            });
        });
        return START_NOT_STICKY;
    }
    static String formatSize(long value){
        double size=value;String[] units={"Б","КБ","МБ","ГБ","ТБ"};int n=0;
        while(size>=1024&&n<units.length-1){size/=1024;n++;}
        return String.format(java.util.Locale.ROOT,"%.1f %s",size,units[n]);
    }
    void cancel(){
        if(cancellation!=null){DiskClient.Cancellation c=cancellation;new Thread(c::cancel).start();}
        if(state.busy)publish(new State(true,"Отмена…","Ожидание завершения сетевых операций",-1));
    }
    private void releaseWakeLock(){if(wakeLock!=null&&wakeLock.isHeld())wakeLock.release();}
    @Override public void onDestroy(){
        destroyed=true;
        if(running){
            cancel();
            publish(new State(false,"Загрузка прервана","Уже отправленные файлы сохранены",0));
        }
        releaseWakeLock();executor.shutdownNow();super.onDestroy();
    }
    @Override public void onTimeout(int startId,int fgsType){
        cancel();stopForeground(STOP_FOREGROUND_REMOVE);stopSelf();
    }
    @Override public IBinder onBind(Intent intent){return null;}
}
