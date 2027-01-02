package ru.pavel9876543.yadiskuploader;

import org.json.JSONArray;
import org.json.JSONObject;
import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.net.URLEncoder;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.Set;
import java.util.UUID;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;

class DiskClient implements DateRegistry.Store {
    private static final String API="https://cloud-api.yandex.net/v1/disk";
    private static final int BUFFER=128*1024;
    private static final int MAX_REDIRECTS=5;
    static final class RedirectError extends IOException{RedirectError(String message){super(message);}}
    private long operationTimeoutNanos=TimeUnit.MINUTES.toNanos(5);
    static final class SourceError extends IOException{
        SourceError(String message,Throwable cause){super(message,cause);}
    }
    interface Input {InputStream open()throws Exception;}
    interface Progress {void update(long done,long total);}
    static final class Cancelled extends IOException{Cancelled(){super("Операция отменена");}}
    static final class Cancellation {
        private final AtomicBoolean cancelled=new AtomicBoolean();
        private final Set<HttpURLConnection> connections=new HashSet<>();
        synchronized void add(HttpURLConnection c)throws Cancelled{check();connections.add(c);}
        synchronized void remove(HttpURLConnection c){connections.remove(c);}
        boolean cancelledForUi(){return cancelled.get();}
        void check()throws Cancelled{if(cancelled.get()||Thread.currentThread().isInterrupted())throw new Cancelled();}
        void cancel(){
            cancelled.set(true);
            ArrayList<HttpURLConnection> copy;
            synchronized(this){copy=new ArrayList<>(connections);}
            for(HttpURLConnection connection:copy)connection.disconnect();
        }
    }
    static final class DiskError extends IOException {
        final int status;final String code;
        DiskError(int status,String code){
            super("Яндекс.Диск: "+message(status)+(code.isEmpty()?"":" ("+code+")"));this.status=status;this.code=code;
        }
        static String message(int status){
            switch(status){
                case 400:return "некорректный запрос или путь";
                case 408:return "время ожидания истекло";
                case 423:return "ресурс временно заблокирован";
                case 401:return "неверный токен";
                case 403:return "нет прав доступа";
                case 404:return "путь не найден";
                case 409:return "конфликт пути";
                case 413:return "слишком большой файл";
                case 429:return "слишком много запросов";
                case 507:return "недостаточно места";
                default:return "HTTP "+status;
            }
        }
        boolean retryable(){return status==408||status==423||status==429||status>=500&&status!=507;}
    }
    static final class Meta{
        final long size;final String type;
        Meta(long size,String type){this.size=size;this.type=type;}
    }
    final String token;final Cancellation cancel;
    DiskClient(String token,Cancellation cancellation){
        if(token==null||token.trim().isEmpty()||token.contains("\n")||token.contains("\r"))throw new IllegalArgumentException("Сначала сохраните токен Яндекс.Диска");
        this.token=token.trim();this.cancel=cancellation;
    }
    DiskClient(String token){this(token,new Cancellation());}
    static String enc(String s)throws Exception{return URLEncoder.encode(s,"UTF-8");}
    static String u(String endpoint,String... params)throws Exception{
        StringBuilder result=new StringBuilder(API).append(endpoint);
        for(int i=0;i<params.length;i+=2)result.append(i==0?'?':'&').append(enc(params[i])).append('=').append(enc(params[i+1]));
        return result.toString();
    }
    static URL checkedAddress(String address,boolean auth)throws Exception{
        URL url=new URL(address);
        url.toURI();
        if(!"https".equalsIgnoreCase(url.getProtocol())||url.getHost().isEmpty()||url.getUserInfo()!=null||
                (url.getPort()!=-1&&url.getPort()!=443)||
                (auth&&!"cloud-api.yandex.net".equalsIgnoreCase(url.getHost())))throw new IOException("Недопустимый адрес Яндекс.Диска");
        return url;
    }
    HttpURLConnection connect(String address,String method,boolean auth)throws Exception{
        cancel.check();
        URL url=checkedAddress(address,auth);
        HttpURLConnection conn=(HttpURLConnection)url.openConnection();
        conn.setConnectTimeout(15000);conn.setReadTimeout(180000);conn.setInstanceFollowRedirects(false);
        conn.setRequestMethod(method);
        if(auth)conn.setRequestProperty("Authorization","OAuth "+token);
        cancel.add(conn);
        return conn;
    }
    void close(HttpURLConnection conn){cancel.remove(conn);conn.disconnect();}
    static boolean redirected(int status){return status==301||status==302||status==303||status==307||status==308;}
    String redirectAddress(String address,HttpURLConnection conn,boolean auth)throws Exception{
        String location=conn.getHeaderField("Location");
        if(location==null||location.trim().isEmpty())throw new RedirectError("Яндекс.Диск не указал адрес перенаправления");
        try{
            String next=new URL(new URL(address),location).toExternalForm();checkedAddress(next,auth);return next;
        }catch(Exception e){throw new RedirectError("Яндекс.Диск вернул недопустимый адрес перенаправления");}
    }
    HttpURLConnection get(String address,boolean auth)throws Exception{
        Set<String> visited=new HashSet<>();
        for(int hops=0;;hops++){
            cancel.check();
            URL url=checkedAddress(address,auth);
            if(!visited.add(url.toExternalForm()))throw new RedirectError("Яндекс.Диск вернул зацикленное перенаправление");
            HttpURLConnection conn=connect(address,"GET",auth);
            boolean keep=false;
            try{
                int status=conn.getResponseCode();cancel.check();
                if(!redirected(status)){keep=true;return conn;}
                if(hops>=MAX_REDIRECTS)throw new RedirectError("Слишком много перенаправлений Яндекс.Диска");
                address=redirectAddress(address,conn,auth);
            }finally{if(!keep)close(conn);}
        }
    }
    byte[] readLimit(InputStream source,int limit)throws Exception{
        try(InputStream in=source;ByteArrayOutputStream out=new ByteArrayOutputStream()){
            byte[] buf=new byte[BUFFER];int n;
            while((n=in.read(buf))!=-1){cancel.check();if(out.size()+n>limit)throw new IOException("Ответ слишком большой");out.write(buf,0,n);}
            return out.toByteArray();
        }
    }
    DiskError error(HttpURLConnection c,int status){
        String code="";
        try{
            InputStream stream=c.getErrorStream();
            if(stream!=null)code=new JSONObject(new String(readLimit(stream,16384),StandardCharsets.UTF_8)).optString("error","");
            if(!code.matches("[A-Za-z0-9_]{0,100}"))code="";
        }catch(Exception ignored){}
        return new DiskError(status,code);
    }
    JSONObject api(String method,String address,int... accepted)throws Exception{
        HttpURLConnection c="GET".equals(method)?get(address,true):connect(address,method,true);
        try{
            int status=c.getResponseCode();
            boolean ok=false;for(int a:accepted)if(status==a)ok=true;
            if(!ok)throw error(c,status);
            if(status==204)return new JSONObject();
            byte[] bytes=readLimit(c.getInputStream(),8*1024*1024);
            JSONObject result=bytes.length==0?new JSONObject():new JSONObject(new String(bytes,StandardCharsets.UTF_8));
            if(status==202&&!operationLink(result.optString("href","")))
                throw new IOException("Яндекс.Диск не вернул адрес фоновой операции");
            return result;
        }finally{close(c);}
    }
    interface Attempt<T>{T run()throws Exception;}
    <T>T retry(Attempt<T> work)throws Exception{
        for(int attempt=0;;attempt++){
            cancel.check();
            try{return work.run();}
            catch(Cancelled e){throw e;}
            catch(IOException e){
                cancel.check();
                if(attempt>=2||e instanceof SourceError||e instanceof RedirectError||e instanceof DiskError&&!((DiskError)e).retryable())throw e;
                for(int waited=0;waited<(attempt+1)*8;waited++){cancel.check();Thread.sleep(250);}
            }
        }
    }
    boolean checkToken()throws Exception{api("GET",API,200);return true;}
    Meta meta(String path)throws Exception{
        return retry(()->{
            try{JSONObject data=api("GET",u("/resources","path",path,"fields","size,type"),200);
                return new Meta(data.optLong("size",-1),data.optString("type"));}
            catch(DiskError e){if(e.status==404)return null;throw e;}
        });
    }
    @Override public boolean mkdirUnique(String path)throws Exception{
        try{api("PUT",u("/resources","path",path),201);return true;}
        catch(DiskError e){if(e.status==409){
            Meta m=meta(path);if(m!=null&&"dir".equals(m.type))return false;
        }throw e;}
    }
    @Override public long lockAgeSeconds(String path)throws Exception{
        try{
            JSONObject data=api("GET",u("/resources","path",path,"fields","type,modified"),200);
            if(!"dir".equals(data.optString("type")))return -1;
            try{return java.time.Duration.between(java.time.OffsetDateTime.parse(data.getString("modified")).toInstant(),java.time.Instant.now()).getSeconds();}
            catch(Exception e){return -1;}
        }catch(DiskError e){if(e.status==404)return -2;throw e;}
    }
    @Override public void requireDir(String path)throws Exception{
        Meta value=meta(path);
        if(value==null)throw new IOException("Папка для файла приписок не найдена на Яндекс.Диске: "+path+". Создайте её вручную или исправьте app.date_suffixes_path в JSON.");
        if(!"dir".equals(value.type))throw new IOException("Вместо папки для приписок найден файл: "+path);
    }
    @Override public void ensureDir(String path)throws Exception{
        String current="";
        for(String part:path.split("/")){
            if(part.isEmpty())continue;
            current+="/"+part;
            Meta m=meta(current);
            if(m==null)mkdirUnique(current);
            else if(!"dir".equals(m.type))throw new IOException("Путь занят файлом: "+current);
        }
    }
    static boolean operationLink(String href){
        try{
            URL url=new URL(href);
            return "https".equalsIgnoreCase(url.getProtocol())&&url.getUserInfo()==null&&
                    "cloud-api.yandex.net".equalsIgnoreCase(url.getHost())&&
                    (url.getPort()==-1||url.getPort()==443)&&url.getPath().startsWith("/v1/disk/operations/")&&
                    url.getPath().length()>"/v1/disk/operations/".length();
        }catch(Exception e){return false;}
    }
    private void waitOperation(JSONObject result)throws Exception{
        String href=result.optString("href","");
        if(href.isEmpty())return;
        if(!operationLink(href))return; // A synchronous 201 can contain a resource link.
        long started=System.nanoTime();
        while(System.nanoTime()-started<operationTimeoutNanos){
            cancel.check();
            JSONObject data=retry(()->api("GET",href,200));
            String status=data.optString("status");
            if("success".equals(status))return;
            if("failed".equals(status))throw new IOException("Операция на Яндекс.Диске завершилась ошибкой");
            if(!"in-progress".equals(status))throw new IOException("Неизвестный статус операции Яндекс.Диска");
            Thread.sleep(1000);
        }
        throw new IOException("Яндекс.Диск ещё выполняет операцию. Проверьте папку позднее.");
    }
    @Override public void remove(String path)throws Exception{
        try{waitOperation(api("DELETE",u("/resources","path",path,"permanently","true"),204,202));}
        catch(DiskError e){if(e.status!=404)throw e;}
    }
    DiskClient cleanupClient(){
        DiskClient cleanup=new DiskClient(token){
            @Override HttpURLConnection connect(String address,String method,boolean auth)throws Exception{
                HttpURLConnection c=super.connect(address,method,auth);c.setReadTimeout(15000);return c;
            }
        };
        cleanup.operationTimeoutNanos=TimeUnit.SECONDS.toNanos(15);
        return cleanup;
    }
    @Override public void releaseLock(String path)throws Exception{
        // Release only our successfully acquired lock, even if the user's main operation was cancelled.
        boolean interrupted=Thread.interrupted();
        try{cleanupClient().remove(path);}finally{if(interrupted)Thread.currentThread().interrupt();}
    }
    @Override public void move(String source,String target)throws Exception{
        if(meta(target)!=null)throw new IOException("Путь назначения уже существует");
        waitOperation(api("POST",u("/resources/move","from",source,"path",target,"overwrite","false","force_async","false"),201,202));
    }
    @Override public Map<String,String> list(String path)throws Exception{
        Map<String,String> entries=new LinkedHashMap<>();
        for(int offset=0;;offset+=200){
            final int page=offset;
            JSONObject data;
            try{data=retry(()->api("GET",u("/resources","path",path,"limit","200","offset",String.valueOf(page)),200));}
            catch(DiskError e){if(e.status==404)return entries;throw e;}
            JSONObject embedded=data.optJSONObject("_embedded");
            if(embedded==null)throw new IOException("Путь не является папкой: "+path);
            JSONArray items=embedded.getJSONArray("items");
            for(int i=0;i<items.length();i++){JSONObject item=items.getJSONObject(i);entries.put(item.getString("name"),item.getString("type"));}
            if(items.length()<200)break;
        }
        return entries;
    }
    String link(String path,boolean upload,boolean overwrite)throws Exception{
        JSONObject answer=upload?api("GET",u("/resources/upload","path",path,"overwrite",String.valueOf(overwrite)),200):
                api("GET",u("/resources/download","path",path),200);
        return answer.getString("href");
    }
    InputStream openSource(Input input)throws Exception{
        try{
            InputStream source=input.open();
            if(source==null)throw new SourceError("Исходный файл недоступен. Выберите его заново.",null);
            return source;
        }catch(SecurityException|java.io.FileNotFoundException e){throw new SourceError(UserErrors.message(e),e);}
    }
    boolean upload(String path,long size,Input input,boolean overwrite,Progress progress)throws Exception{
        return retry(()->{
            if(!overwrite){
                Meta old=meta(path);
                if(old!=null){if("file".equals(old.type))return false;throw new IOException("Путь занят папкой: "+path);}
            }
            String href;
            try{href=link(path,true,overwrite);}catch(DiskError e){if(!overwrite&&e.status==409){Meta current=meta(path);if(current!=null&&"file".equals(current.type))return false;}throw e;}
            Set<String> visited=new HashSet<>();
            for(int hops=0;;hops++){
                cancel.check();checkedAddress(href,false);
                if(!visited.add(href))throw new RedirectError("Яндекс.Диск вернул зацикленное перенаправление загрузки");
                HttpURLConnection connection=connect(href,"PUT",false);
                try{
                    connection.setDoOutput(true);connection.setRequestProperty("Content-Type","application/octet-stream");
                    if(size>=0)connection.setFixedLengthStreamingMode(size);else connection.setChunkedStreamingMode(BUFFER);
                    long done=0;progress.update(0,size);
                    try(InputStream in=openSource(input);OutputStream out=connection.getOutputStream()){
                        byte[] buf=new byte[BUFFER];int n;
                        while((n=in.read(buf))!=-1){
                            cancel.check();
                            if(size>=0&&n>size-done)throw new SourceError("Размер исходного файла изменился. Выберите файл заново.",null);
                            out.write(buf,0,n);done+=n;progress.update(done,size);
                        }
                        if(size>=0&&done!=size)throw new SourceError("Исходный файл прочитан не полностью или его размер изменился. Выберите файл заново.",null);
                    }
                    cancel.check();
                    int status=connection.getResponseCode();
                    if(redirected(status)){
                        if(status==303)throw new RedirectError("Яндекс.Диск предложил сменить метод загрузки. Сохранение файла не подтверждено");
                        if(hops>=MAX_REDIRECTS)throw new RedirectError("Слишком много перенаправлений загрузки Яндекс.Диска");
                        href=redirectAddress(href,connection,false);continue;
                    }
                    if(status!=201&&status!=200&&status!=202){
                        if(!overwrite&&status==409){Meta current=meta(path);if(current!=null&&"file".equals(current.type))return false;}
                        throw error(connection,status);
                    }
                    return true;
                }finally{close(connection);}
            }
        });
    }
    boolean uploadVideo(String path,long size,Input input,Progress progress)throws Exception{
        return uploadVideoTarget(MediaSelection.uploadName(path),size,input,progress);
    }
    private boolean uploadVideoTarget(String path,long size,Input input,Progress progress)throws Exception{
        cancel.check();
        Meta old=meta(path);
        if(old!=null){
            if("file".equals(old.type))return false;
            throw new IOException("Путь занят папкой: "+path);
        }
        // A distinct extensionless name cannot overwrite an existing extensionless original.
        String temporary=path.substring(0,path.lastIndexOf('/')+1)+"__yadisk_video_"+UUID.randomUUID();
        if(meta(temporary)!=null)throw new IOException("Временный путь уже занят: "+temporary);
        try{
            final long[] sent={-1};
            // Retries may replace only this upload's unique temporary file, never the final target.
            if(!upload(temporary,size,input,true,(done,total)->{sent[0]=done;progress.update(done,total);}))
                throw new IOException("Не удалось загрузить временный файл");
            long expected=size>=0?size:sent[0];
            if(expected<0||sent[0]!=expected)throw new IOException("Неполная загрузка видео");
            verifyVideo(temporary,expected);
            cancel.check();
            // Reconcile a lost move response before retrying: never upload the video twice.
            retry(()->{
                if(meta(temporary)==null){verifyVideo(path,expected);return null;}
                move(temporary,path);return null;
            });
            verifyVideo(path,expected);
            return true;
        }catch(Cancelled e){throw e;}
        catch(Exception e){
            cancel.check();
            throw new IOException("Видео не завершено. Временный файл без расширения: "+temporary+". "+
                    (e.getMessage()==null?"Ошибка загрузки или переименования":e.getMessage()),e);
        }
    }
    void verifyVideo(String path,long expected)throws Exception{
        retry(()->{
            Meta value=meta(path);
            if(value==null||!"file".equals(value.type)||value.size!=expected)
                throw new IOException("Не удалось подтвердить размер видео на Яндекс.Диске: "+path);
            return null;
        });
    }
    @Override public void write(String path,byte[] content)throws Exception{
        upload(path,content.length,()->new ByteArrayInputStream(content),true,(done,total)->{});
    }
    @Override public void writeFile(String path,File file)throws Exception{
        upload(path,file.length(),()->new java.io.FileInputStream(file),true,(done,total)->{});
    }
    void download(String path,OutputStream output,long size,Progress progress)throws Exception{
        String href=link(path,false,false);
        HttpURLConnection conn=get(href,false);
        try{
            int status=conn.getResponseCode();
            if(status!=200)throw error(conn,status);
            try(InputStream in=conn.getInputStream()){
                byte[] buf=new byte[BUFFER];int n;long done=0;
                progress.update(0,size);
                while((n=in.read(buf))!=-1){
                    cancel.check();done+=n;
                    if(size>=0&&done>size)throw new IOException("Размер скачивания превышает заявленный");
                    output.write(buf,0,n);progress.update(done,size);
                }
                if(size>=0&&done!=size)throw new IOException("Неполное скачивание файла");
            }
        }finally{close(conn);}
    }
    @Override public byte[] read(String path,int max)throws Exception{
        Meta m=meta(path);if(m==null)return null;
        if(!"file".equals(m.type)||m.size<0||m.size>max)throw new IOException("Некорректный размер файла: "+path);
        return retry(()->{
            try(ByteArrayOutputStream out=new ByteArrayOutputStream((int)m.size)){
                download(path,out,m.size,(done,total)->{});return out.toByteArray();
            }
        });
    }
    static final class MissingFile extends IOException{MissingFile(String path){super(path);}}
    void downloadTo(String path,File file,Progress progress)throws Exception{
        Meta m=meta(path);if(m==null||!"file".equals(m.type))throw new MissingFile(path);
        if(m.size<=0)throw new IOException("Файл обновления пуст");
        if(file.getParentFile().getUsableSpace()<m.size)throw new IOException("Недостаточно места для скачивания");
        retry(()->{try(FileOutputStream out=new FileOutputStream(file)){download(path,out,m.size,progress);}return null;});
    }
}
