package ru.pavel9876543.yadiskuploader;

import android.content.Context;
import android.content.pm.PackageInfo;
import android.content.pm.PackageManager;
import android.os.Build;
import java.io.File;
import java.io.FileInputStream;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;

final class AndroidUpdate {
    static final class NotFound extends IOException {
        NotFound(){super("Приложение не найдено");}
        NotFound(Throwable cause){super("Приложение не найдено",cause);}
    }
    static final class Release{
        final String version,sha256;
        Release(String version,String sha256){this.version=version;this.sha256=sha256;}
    }
    static Release parse(byte[] raw)throws Exception{
        if(raw==null)throw new NotFound();
        String text=StandardCharsets.UTF_8.newDecoder().decode(java.nio.ByteBuffer.wrap(raw)).toString();
        if(text.startsWith("\uFEFF"))text=text.substring(1);
        List<String> lines=new ArrayList<>();
        for(String line:text.split("\\R"))if(!line.trim().isEmpty())lines.add(line.trim());
        if(lines.isEmpty()||!lines.get(0).matches("[A-Za-z0-9][A-Za-z0-9.+_-]{0,79}")||lines.size()>2)
            throw new IOException("Некорректный файл версии");
        String hash=null;
        if(lines.size()==2){if(!lines.get(1).matches("(?i)sha256=[a-f0-9]{64}"))throw new IOException("Некорректная контрольная сумма");hash=lines.get(1).substring(7).toLowerCase(Locale.ROOT);}
        return new Release(lines.get(0),hash);
    }
    static byte[][] certificates(android.content.pm.Signature[] signatures){
        if(signatures==null)return null;
        byte[][] result=new byte[signatures.length][];
        for(int i=0;i<signatures.length;i++)result[i]=signatures[i].toByteArray();
        return result;
    }
    final AppConfig config;final DiskClient disk;
    AndroidUpdate(AppConfig config,DiskClient disk){this.config=config;this.disk=disk;}
    void requireApk()throws Exception{
        DiskClient.Meta meta=disk.meta(config.androidApkPath);
        if(meta==null||!"file".equals(meta.type))throw new NotFound();
    }
    Release check()throws Exception{
        try{requireApk();return parse(disk.read(config.androidVersionPath,4096));}
        catch(DiskClient.DiskError e){if(e.status==404)throw new NotFound(e);throw e;}
    }
    static long code(PackageInfo info){return Build.VERSION.SDK_INT>=28?info.getLongVersionCode():info.versionCode;}
    File prepare(Context context,Release release,DiskClient.Progress progress)throws Exception{
        try{requireApk();}catch(DiskClient.DiskError e){if(e.status==404)throw new NotFound(e);throw e;}
        File part=new File(context.getCacheDir(),"update-part.apk"),target=new File(context.getCacheDir(),ApkProvider.APK);
        try{
            disk.downloadTo(config.androidApkPath,part,progress);
            disk.cancel.check();
            if(release.sha256!=null){
                MessageDigest digest=MessageDigest.getInstance("SHA-256");
                try(FileInputStream in=new FileInputStream(part)){
                    byte[] buf=new byte[128*1024];int n;while((n=in.read(buf))!=-1){disk.cancel.check();digest.update(buf,0,n);}
                }
                StringBuilder hex=new StringBuilder();for(byte b:digest.digest())hex.append(String.format(Locale.ROOT,"%02x",b&255));
                if(!release.sha256.equals(hex.toString()))throw new IOException("Контрольная сумма APK не совпадает");
            }
            PackageManager pm=context.getPackageManager();
            int flags=Build.VERSION.SDK_INT>=28?PackageManager.GET_SIGNING_CERTIFICATES:PackageManager.GET_SIGNATURES;
            PackageInfo incoming=pm.getPackageArchiveInfo(part.getAbsolutePath(),flags);
            PackageInfo installed=pm.getPackageInfo(context.getPackageName(),flags);
            if(incoming==null||!context.getPackageName().equals(incoming.packageName)||!release.version.equals(incoming.versionName))
                throw new IOException("Имя пакета или версия APK не соответствует обновлению");
            byte[][] installedSigners,incomingSigners,history=null;
            if(Build.VERSION.SDK_INT>=28){
                installedSigners=certificates(installed.signingInfo==null?null:installed.signingInfo.getApkContentsSigners());
                incomingSigners=certificates(incoming.signingInfo==null?null:incoming.signingInfo.getApkContentsSigners());
                if(incoming.signingInfo!=null&&!incoming.signingInfo.hasMultipleSigners())history=certificates(incoming.signingInfo.getSigningCertificateHistory());
            }else{
                installedSigners=certificates(installed.signatures);incomingSigners=certificates(incoming.signatures);
            }
            if(!SignerIdentity.matches(installedSigners,incomingSigners,history))
                throw new IOException("APK подписан другим ключом. Установить его поверх текущего приложения без удаления невозможно. Нужна сборка с прежним ключом подписи.");
            if(code(incoming)<code(installed))throw new IOException("Android не разрешает установить APK с меньшим versionCode");
            if(target.exists()&&!target.delete())throw new IOException("Не удалось заменить скачанный APK");
            if(!part.renameTo(target))throw new IOException("Не удалось сохранить APK");
            return target;
        }catch(DiskClient.MissingFile e){throw new NotFound(e);}
        catch(DiskClient.DiskError e){if(e.status==404)throw new NotFound(e);throw e;}
        finally{if(part.exists())part.delete();}
    }
}
