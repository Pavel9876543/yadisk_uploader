package ru.pavel9876543.yadiskuploader;

import android.content.ClipData;
import android.content.ContentResolver;
import android.content.Context;
import android.content.Intent;
import android.net.Uri;
import android.provider.DocumentsContract;
import java.util.ArrayList;
import java.util.LinkedHashSet;
import java.util.Set;

/** Retain and forward only the read access actually granted by the system picker. */
final class UriAccess {
    static void validate(Uri uri){
        if(uri==null||!"content".equals(uri.getScheme())||uri.getAuthority()==null)
            throw new IllegalArgumentException("Выберите файл или папку заново через системный проводник.");
    }
    static ArrayList<Uri> pickedFiles(Intent data){
        Set<Uri> result=new LinkedHashSet<>();
        ClipData clip=data.getClipData();
        if(clip!=null)for(int n=0;n<clip.getItemCount();n++){
            Uri uri=clip.getItemAt(n).getUri();validate(uri);result.add(uri);
        }
        if(data.getData()!=null){validate(data.getData());result.add(data.getData());}
        if(result.isEmpty())throw new IllegalArgumentException("Проводник не вернул выбранные файлы. Выберите их заново.");
        return new ArrayList<>(result);
    }
    static boolean persist(ContentResolver resolver,Uri uri,int grantedFlags){
        validate(uri);
        int required=Intent.FLAG_GRANT_READ_URI_PERMISSION|Intent.FLAG_GRANT_PERSISTABLE_URI_PERMISSION;
        if((grantedFlags&required)!=required)return false;
        try{resolver.takePersistableUriPermission(uri,Intent.FLAG_GRANT_READ_URI_PERMISSION);return true;}
        catch(SecurityException e){return false;} // The current temporary read grant can still be forwarded.
    }
    static Intent uploadIntent(Context context,Uri folder,ArrayList<Uri> files,String remote,Set<String> extensions){
        AppConfig.checkPath(remote);
        if(extensions==null||extensions.isEmpty())throw new IllegalArgumentException("Не указаны форматы файлов для загрузки.");
        ArrayList<Uri> selected=files==null?new ArrayList<>():new ArrayList<>(files);
        if(folder!=null){
            validate(folder);
            if(!DocumentsContract.isTreeUri(folder))throw new IllegalArgumentException("Выберите папку через кнопку «Папка…».");
            if(!selected.isEmpty())throw new IllegalArgumentException("Выберите папку или отдельные файлы.");
        }else{
            if(selected.isEmpty())throw new IllegalArgumentException("Сначала выберите файлы или папку.");
            for(Uri uri:selected)validate(uri);
        }
        Intent result=new Intent(context,UploadService.class);
        result.putExtra("folder",folder);result.putParcelableArrayListExtra("files",selected);result.putExtra("remote",remote);
        result.putStringArrayListExtra("extensions",new ArrayList<>(extensions));
        // PREFIX would require a stronger grant than ACTION_OPEN_DOCUMENT gives for individual photos.
        // Tree URIs retain access to descendants through DocumentsProvider's tree permission checks.
        result.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
        if(folder!=null)result.setClipData(ClipData.newRawUri("folder",folder));
        else{
            ClipData clip=ClipData.newRawUri("files",selected.get(0));
            for(int n=1;n<selected.size();n++)clip.addItem(new ClipData.Item(selected.get(n)));
            result.setClipData(clip);
        }
        return result;
    }
}
