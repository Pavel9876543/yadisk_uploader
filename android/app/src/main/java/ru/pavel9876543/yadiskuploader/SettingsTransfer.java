package ru.pavel9876543.yadiskuploader;

import android.content.SharedPreferences;
import org.json.JSONObject;
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.util.Iterator;

final class SettingsTransfer {
    static final int MAX_BYTES=2*1024*1024;
    static final String FORMAT="YadiskUploader.settings";
    static final class Parsed {
        final JSONObject configuration,platforms;
        Parsed(JSONObject configuration,JSONObject platforms){this.configuration=configuration;this.platforms=platforms;}
    }
    static Parsed parse(String raw)throws Exception{
        if(raw.getBytes(StandardCharsets.UTF_8).length>MAX_BYTES)throw new IOException("JSON настроек слишком большой");
        JSONObject data=new JSONObject(raw);
        if(!data.has("format")){AppConfig.parse(raw);return new Parsed(data,null);}
        if(!FORMAT.equals(data.optString("format"))||!(data.opt("schema_version") instanceof Integer)||data.getInt("schema_version")!=1)
            throw new IllegalArgumentException("Неподдерживаемый формат экспорта настроек");
        JSONObject configuration=data.getJSONObject("configuration"),platforms=data.getJSONObject("platforms");
        AppConfig.parse(configuration.toString());
        for(Iterator<String> it=platforms.keys();it.hasNext();){
            String platform=it.next();JSONObject profile=platforms.getJSONObject(platform);
            Object token=profile.get("token");
            if(!(token instanceof String)||((String)token).length()>16384||((String)token).chars().anyMatch(c->c<32))
                throw new IllegalArgumentException("Некорректный токен в JSON");
            JSONObject paths=profile.getJSONObject("local_paths");
            for(Iterator<String> keys=paths.keys();keys.hasNext();){
                Object value=paths.get(keys.next());
                if(!(value instanceof String)||((String)value).contains("\0"))throw new IllegalArgumentException("Некорректная локальная папка в JSON");
                if(platform.equals("android")&&!((String)value).isEmpty())UriAccess.validate(android.net.Uri.parse((String)value));
            }
        }
        return new Parsed(configuration,platforms);
    }
    static String export(SharedPreferences prefs,String config)throws Exception{
        JSONObject platforms=new JSONObject(prefs.getString("platform_settings","{}"));
        JSONObject profile=platforms.optJSONObject("android");if(profile==null)profile=new JSONObject();
        JSONObject paths=new JSONObject();
        for(java.util.Map.Entry<String,?> entry:prefs.getAll().entrySet())
            if(entry.getKey().startsWith("folder.")&&entry.getValue() instanceof String)paths.put(entry.getKey().substring(7),entry.getValue());
        profile.put("token",prefs.getString("token","")).put("local_paths",paths);platforms.put("android",profile);
        String raw=new JSONObject().put("format",FORMAT).put("schema_version",1)
                .put("configuration",new JSONObject(config)).put("platforms",platforms).toString(2);
        parse(raw);return raw;
    }
    static void apply(SharedPreferences prefs,Parsed data,String normalized,String previous)throws Exception{
        AppConfig.parse(normalized);
        java.util.Map<String,?> snapshot=prefs.getAll();
        SharedPreferences.Editor edit=prefs.edit().putString("config_json_backup",previous).putString("config_json",normalized);
        if(data.platforms!=null){
            JSONObject profile=data.platforms.optJSONObject("android");
            if(profile!=null){
                for(String key:prefs.getAll().keySet())if(key.startsWith("folder."))edit.remove(key);
                JSONObject paths=profile.getJSONObject("local_paths");
                for(Iterator<String> keys=paths.keys();keys.hasNext();){String key=keys.next(),value=paths.getString(key);if(!value.isEmpty())edit.putString("folder."+key,value);}
                edit.putString("token",profile.getString("token"));
            }else{
                JSONObject foreign=data.platforms.optJSONObject("windows");if(foreign!=null&&!foreign.getString("token").isEmpty())edit.putString("token",foreign.getString("token"));
            }
            edit.putString("platform_settings",data.platforms.toString());
        }
        if(!edit.commit()){
            SharedPreferences.Editor restore=prefs.edit().clear();
            for(java.util.Map.Entry<String,?> entry:snapshot.entrySet()){
                String key=entry.getKey();Object value=entry.getValue();
                if(value instanceof String)restore.putString(key,(String)value);
                else if(value instanceof Boolean)restore.putBoolean(key,(Boolean)value);
                else if(value instanceof Integer)restore.putInt(key,(Integer)value);
                else if(value instanceof Long)restore.putLong(key,(Long)value);
                else if(value instanceof Float)restore.putFloat(key,(Float)value);
                else if(value instanceof java.util.Set){
                    java.util.Set<String> values=new java.util.HashSet<>();for(Object item:(java.util.Set<?>)value)values.add((String)item);
                    restore.putStringSet(key,values);
                }
            }
            boolean restored=restore.commit();
            throw new IOException(restored?"Импорт не сохранён. Предыдущие настройки восстановлены":"Не удалось записать настройки и восстановить их резервную копию");
        }
    }
    static String read(InputStream source)throws Exception{
        if(source==null)throw new IOException("JSON файл недоступен");
        try(InputStream in=source;ByteArrayOutputStream out=new ByteArrayOutputStream()){
            byte[] buffer=new byte[16384];int count;
            while((count=in.read(buffer))!=-1){if(out.size()+count>MAX_BYTES)throw new IOException("JSON настроек слишком большой");out.write(buffer,0,count);}
            String text=StandardCharsets.UTF_8.newDecoder().decode(java.nio.ByteBuffer.wrap(out.toByteArray())).toString();
            return text.startsWith("\uFEFF")?text.substring(1):text;
        }
    }
    static Parsed download(AppConfig config,DiskClient disk)throws Exception{
        byte[] raw=disk.read(config.settingsPath,MAX_BYTES);
        if(raw==null)throw new IOException("Файл настроек не найден");
        return parse(read(new ByteArrayInputStream(raw)));
    }
}
