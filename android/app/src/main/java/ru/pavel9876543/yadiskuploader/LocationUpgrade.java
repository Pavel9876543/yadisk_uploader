package ru.pavel9876543.yadiskuploader;

import org.json.JSONObject;

/** Only the specifically superseded defaults are migrated; custom locations stay intact. */
final class LocationUpgrade {
    static String migrate(String raw,String bundledRaw)throws Exception{
        JSONObject root=new JSONObject(raw),bundled=new JSONObject(bundledRaw);
        JSONObject app=root.getJSONObject("app"),defaults=bundled.getJSONObject("app");
        String old=app.optString("version");
        if((!old.equals("1.1.3")&&!old.equals("1.1.4"))||(!defaults.optString("version").equals("1.1.5")&&!defaults.optString("version").equals("1.1.6")))return raw;
        String[][] replaced={
            {"android_apk_path","/Медиатека/Софт/Windows/YadiskUploader_android.apk"},
            {"android_version_path","/Медиатека/Софт/Windows/YadiskUploader_android_версия.txt"},
            {"date_suffixes_path","/Программы/YadiskUploader/YadiskUploader_date_suffixes.txt"},
            {"date_suffixes_path","/Медиатека/Программный_данные/YadiskUploader_date_suffixes.txt"}
        };
        boolean changed=false;
        if(!app.has("settings_path")&&defaults.has("settings_path")){app.put("settings_path",defaults.getString("settings_path"));changed=true;}
        for(String[] item:replaced)if(app.optString(item[0]).equals(item[1])){
            app.put(item[0],defaults.getString(item[0]));changed=true;
        }
        return changed?root.toString(2):raw;
    }
}
