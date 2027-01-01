package ru.pavel9876543.yadiskuploader;

import android.content.ContentResolver;
import android.database.Cursor;
import android.net.Uri;
import android.provider.DocumentsContract;
import android.provider.OpenableColumns;
import java.io.IOException;
import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.Locale;
import java.util.Set;

final class MediaSelection {
    static final class Item {
        final Uri uri;final String relative;final long size;
        Item(Uri uri,String relative,long size){this.uri=uri;this.relative=relative;this.size=size;}
    }
    static final class Dir{
        final String id,prefix;
        Dir(String id,String prefix){this.id=id;this.prefix=prefix;}
    }
    private static final Set<String> VIDEO_EXTENSIONS=new HashSet<>(java.util.Arrays.asList(
            ".mp4",".mov",".mkv",".avi",".m4v",".mts",".m2ts",".wmv",".webm",
            ".mpeg",".mpg",".3gp",".mxf",".ts",".3g2",".vob",".ogv",".flv",".m2v"));
    static boolean isVideo(String name){return accepts(name,VIDEO_EXTENSIONS);}
    static String uploadName(String name){return isVideo(name)?name.substring(0,name.lastIndexOf('.'))+".mp4":name;}
    static boolean accepts(String name,Set<String> ext){
        int i=name.lastIndexOf('.');
        return i>0&&ext.contains(name.substring(i).toLowerCase(Locale.ROOT));
    }
    static void validateName(String name)throws IOException{
        if(name==null||name.isEmpty()||name.equals(".")||name.equals("..")||name.contains("/")||name.contains("\\")||name.indexOf(0)>=0)
            throw new IOException("Недопустимое имя файла");
    }
    static String label(ContentResolver resolver,Uri uri){
        try(Cursor c=resolver.query(uri,new String[]{OpenableColumns.DISPLAY_NAME},null,null,null)){
            if(c!=null&&c.moveToFirst()&&!c.isNull(0))return c.getString(0);
        }catch(Exception ignored){}
        try{return DocumentsContract.getTreeDocumentId(uri).replaceFirst("^primary:","");}catch(Exception ignored){}
        String last=uri.getLastPathSegment();return last==null?"Файл":last;
    }
    static List<Item> scan(ContentResolver resolver,Uri folder,List<Uri> files,Set<String> ext,DiskClient.Cancellation cancellation)throws Exception{
        List<Item> result=new ArrayList<>();Set<String> dests=new HashSet<>();
        if(folder!=null){
            ArrayDeque<Dir> stack=new ArrayDeque<>();Set<String> visited=new HashSet<>();
            stack.push(new Dir(DocumentsContract.getTreeDocumentId(folder),""));
            while(!stack.isEmpty()){
                cancellation.check();Dir dir=stack.pop();
                if(!visited.add(dir.id))continue;
                Uri children=DocumentsContract.buildChildDocumentsUriUsingTree(folder,dir.id);
                String[] columns={DocumentsContract.Document.COLUMN_DOCUMENT_ID,DocumentsContract.Document.COLUMN_DISPLAY_NAME,
                        DocumentsContract.Document.COLUMN_MIME_TYPE,DocumentsContract.Document.COLUMN_SIZE};
                try(Cursor c=resolver.query(children,columns,null,null,null)){
                    if(c==null)throw new IOException("Нет доступа к папке");
                    while(c.moveToNext()){
                        cancellation.check();
                        String id=c.getString(0),name=c.getString(1),kind=c.getString(2);validateName(name);
                        String relative=dir.prefix+name;
                        if(DocumentsContract.Document.MIME_TYPE_DIR.equals(kind))stack.push(new Dir(id,relative+"/"));
                        else if(accepts(name,ext))add(result,dests,new Item(DocumentsContract.buildDocumentUriUsingTree(folder,id),
                                relative,c.isNull(3)?-1:c.getLong(3)));
                    }
                }
            }
        }else{
            Set<Uri> seen=new HashSet<>();
            for(Uri uri:files){
                cancellation.check();if(!seen.add(uri))continue;
                try(Cursor c=resolver.query(uri,new String[]{OpenableColumns.DISPLAY_NAME,OpenableColumns.SIZE},null,null,null)){
                    if(c==null||!c.moveToFirst())throw new IOException("Нет доступа к выбранному файлу");
                    String name=c.getString(0);validateName(name);
                    if(accepts(name,ext))add(result,dests,new Item(uri,name,c.isNull(1)?-1:c.getLong(1)));
                }
            }
        }
        if(result.isEmpty())throw new IOException("Файлы подходящего формата не найдены: "+String.join(", ",ext));
        return result;
    }
    private static void add(List<Item> list,Set<String> paths,Item item)throws IOException{
        if(!paths.add(item.relative.toLowerCase(Locale.ROOT)))throw new IOException("Совпадают имена выбранных файлов: "+item.relative);
        list.add(item);
    }
}
