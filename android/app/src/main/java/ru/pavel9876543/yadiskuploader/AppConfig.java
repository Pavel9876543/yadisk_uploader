package ru.pavel9876543.yadiskuploader;

import org.json.JSONArray;
import org.json.JSONObject;
import java.time.LocalDate;
import java.time.format.DateTimeFormatter;
import java.time.format.ResolverStyle;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;

final class AppConfig {
    static final DateTimeFormatter DATE = DateTimeFormatter.ofPattern("uuuu.MM.dd", Locale.ROOT)
            .withResolverStyle(ResolverStyle.STRICT);

    static final class Destination {
        final String id, label, template;
        final Set<String> extensions;
        Destination(String id, String label, String template, Set<String> extensions) {
            this.id=id; this.label=label; this.template=template; this.extensions=extensions;
        }
        String resolve(LocalDate day, String suffix) {
            String name=DATE.format(day)+(suffix.isEmpty()?"":" "+validateSuffix(suffix));
            return format(template, day, name);
        }
        boolean accepts(String name) {
            int dot=name.lastIndexOf('.');
            return dot>0 && extensions.contains(name.substring(dot).toLowerCase(Locale.ROOT));
        }
    }
    static final class Option {
        final String label; final Question next; final Destination destination;
        Option(String label, Question next, Destination destination) {
            this.label=label; this.next=next; this.destination=destination;
        }
    }
    static final class Question {
        final String question; final List<Option> options;
        Question(String question, List<Option> options) {this.question=question;this.options=options;}
    }
    final String name, version, updatePath, registryPath;
    final String windowsArchivePath,windowsVersionPath,androidApkPath,androidVersionPath,settingsPath;
    final Question root;
    final List<Destination> destinations;
    final List<String> presets;
    final boolean askSuffix;

    private AppConfig(String name, String version, String updatePath, String registryPath,
                      String windowsArchivePath,String windowsVersionPath,String androidApkPath,String androidVersionPath,String settingsPath,Question root,
                      List<Destination> destinations, List<String> presets, boolean askSuffix) {
        this.name=name;this.version=version;this.updatePath=updatePath;this.registryPath=registryPath;this.root=root;
        this.windowsArchivePath=windowsArchivePath;this.windowsVersionPath=windowsVersionPath;
        this.androidApkPath=androidApkPath;this.androidVersionPath=androidVersionPath;
        this.settingsPath=settingsPath;
        this.destinations=destinations;this.presets=presets;this.askSuffix=askSuffix;
    }
    static AppConfig parse(String json) throws Exception {
        JSONObject data=new JSONObject(json);
        JSONObject app=data.getJSONObject("app");
        String name=text(app,"name"), version=text(app,"version"), path=text(app,"update_path");
        if (!validName(name) || name.toLowerCase(Locale.ROOT).endsWith(".exe") || name.length()>100)
            throw new IllegalArgumentException("Недопустимое app.name");
        if (!version.matches("[A-Za-z0-9][A-Za-z0-9.+_-]{0,79}")) throw new IllegalArgumentException("Недопустимая версия");
        checkPath(path);
        String registryPath=app.has("date_suffixes_path")?text(app,"date_suffixes_path"):
                path.replaceAll("/+$","")+"/"+name+"_date_suffixes.txt";
        checkPath(registryPath);
        String registryName=registryPath.substring(registryPath.lastIndexOf('/')+1);
        if(registryName.length()<=4||!registryName.toLowerCase(Locale.ROOT).endsWith(".txt"))
            throw new IllegalArgumentException("app.date_suffixes_path: укажите полный путь к текстовому файлу .txt");
        Map<String,Destination> destinations=new LinkedHashMap<>();
        Question root=parseQuestion(data,destinations);
        List<String> presets=new ArrayList<>();
        JSONArray values=data.optJSONArray("date_suffixes");
        if (data.has("date_suffixes") && values==null) throw new IllegalArgumentException("date_suffixes должен быть массивом");
        if(values!=null) for(int i=0;i<values.length();i++){
            Object v=values.get(i);if(!(v instanceof String))throw new IllegalArgumentException("Приписка должна быть строкой");
            String suffix=validateSuffix((String)v);if(!suffix.isEmpty()&&!presets.contains(suffix))presets.add(suffix);
        }
        Object flag=data.has("ask_date_suffix")?data.get("ask_date_suffix"):false;
        if(!(flag instanceof Boolean))throw new IllegalArgumentException("ask_date_suffix должен быть true или false");
        String base=path.replaceAll("/+$","")+"/"+name;
        return new AppConfig(name,version,path.replaceAll("/+$",""),registryPath,
                updateFile(app,"windows_archive_path",base+".zip",".zip"),
                updateFile(app,"windows_version_path",base+"_version.txt",".txt"),
                updateFile(app,"android_apk_path",base+"_android.apk",".apk"),
                updateFile(app,"android_version_path",base+"_android_version.txt",".txt"),
                updateFile(app,"settings_path",registryPath.substring(0,registryPath.lastIndexOf('/')+1)+name+"_settings.json",".json"),
                root,new ArrayList<>(destinations.values()),presets,(Boolean)flag);
    }
    private static String updateFile(JSONObject app,String key,String fallback,String extension)throws Exception{
        String path=app.has(key)?text(app,key):fallback;
        checkPath(path);String name=path.substring(path.lastIndexOf('/')+1);
        if(!validName(name)||name.length()<=extension.length()||!name.toLowerCase(Locale.ROOT).endsWith(extension))
            throw new IllegalArgumentException("app."+key+": укажите полный путь к файлу "+extension);
        return path;
    }
    private static Question parseQuestion(JSONObject node,Map<String,Destination> destinations)throws Exception {
        String question=text(node,"question");
        JSONArray items=node.getJSONArray("options");
        if(items.length()==0)throw new IllegalArgumentException("У вопроса нет вариантов: "+question);
        List<Option> options=new ArrayList<>();Set<String> labels=new LinkedHashSet<>();
        for(int i=0;i<items.length();i++){
            JSONObject option=items.getJSONObject(i);
            String label=text(option,"label");
            if(!labels.add(label))throw new IllegalArgumentException("Повторяющийся вариант: "+label);
            if(option.has("options")||option.has("question")){
                if(option.has("id")||option.has("extensions")||option.has("yadisk_path"))
                    throw new IllegalArgumentException("Промежуточный вопрос не должен содержать параметры загрузки");
                options.add(new Option(label,parseQuestion(option,destinations),null));
            }else{
                String id=text(option,"id"), template=normalizeTemplate(text(option,"yadisk_path"));
                if(destinations.containsKey(id))throw new IllegalArgumentException("Повторяется id: "+id);
                checkPath(template);format(template,LocalDate.now(),"2000.01.01");
                JSONArray ext=option.getJSONArray("extensions");
                Set<String> extensions=new LinkedHashSet<>();
                for(int j=0;j<ext.length();j++){
                    Object v=ext.get(j);if(!(v instanceof String))throw new IllegalArgumentException("Расширение должно быть строкой");
                    String normalized="."+((String)v).trim().toLowerCase(Locale.ROOT).replaceFirst("^\\.+","");
                    if(!normalized.matches("\\.[\\p{L}\\p{N}]+"))throw new IllegalArgumentException("Неверное расширение: "+v);
                    extensions.add(normalized);
                }
                if(extensions.isEmpty())throw new IllegalArgumentException("Укажите расширения: "+label);
                Destination dest=new Destination(id,label,template,extensions);
                destinations.put(id,dest);options.add(new Option(label,null,dest));
            }
        }
        return new Question(question,options);
    }
    static String normalizeTemplate(String template) {
        return template.replace("<data>","{date}").replace("<date>","{date}").replace("{data}","{date}")
                .replace("<year>","{year}").replace("<R>","{R}");
    }
    static String format(String template, LocalDate day,String dateValue) {
        StringBuilder result=new StringBuilder();
        for(int i=0;i<template.length();){
            char c=template.charAt(i++);
            if(c=='{'){
                if(i<template.length()&&template.charAt(i)=='{'){result.append('{');i++;continue;}
                int end=template.indexOf('}',i);if(end<0)throw new IllegalArgumentException("Некорректный тег пути");
                String tag=template.substring(i,end);i=end+1;
                if(tag.equals("date"))result.append(dateValue);
                else if(tag.equals("year"))result.append(String.format(Locale.ROOT,"%04d",day.getYear()));
                else if(tag.equals("R"))result.append(String.format(Locale.ROOT,"%04d",LocalDate.now().getYear()));
                else throw new IllegalArgumentException("Неизвестный тег: "+tag);
            }else if(c=='}'){
                if(i<template.length()&&template.charAt(i)=='}'){result.append('}');i++;}
                else throw new IllegalArgumentException("Некорректный тег пути");
            }else result.append(c);
        }
        return result.toString();
    }
    static String text(JSONObject obj,String key)throws Exception {
        Object value=obj.get(key);
        if(!(value instanceof String)||((String)value).trim().isEmpty())throw new IllegalArgumentException("Не заполнено: "+key);
        return ((String)value).trim();
    }
    static void checkPath(String path){
        if(path==null||!path.startsWith("/") || path.contains("\\"))throw new IllegalArgumentException("Путь должен начинаться с /");
        for(int i=0;i<path.length();i++)if(Character.isISOControl(path.charAt(i)))throw new IllegalArgumentException("Путь содержит недопустимые управляющие символы");
        for(String part:path.split("/"))if(part.equals(".")||part.equals(".."))throw new IllegalArgumentException("Некорректный путь");
    }
    static String validateSuffix(String s){
        s=s.trim();
        if(s.equals(".")||s.equals(".."))throw new IllegalArgumentException("Недопустимая приписка");
        for(int i=0;i<s.length();i++)if(s.charAt(i)<32||"/\\<>:\"|?*".indexOf(s.charAt(i))>=0)
            throw new IllegalArgumentException("Приписка содержит запрещённые символы");
        return s;
    }
    static boolean validName(String s){
        if(s.isEmpty()||s.equals(".")||s.equals("..")||s.endsWith(".")||s.endsWith(" "))return false;
        for(int i=0;i<s.length();i++)if(s.charAt(i)<32||"/\\<>:\"|?*".indexOf(s.charAt(i))>=0)return false;
        return !s.split("\\.",2)[0].trim().toUpperCase(Locale.ROOT).matches("CON|PRN|AUX|NUL|CONIN\\$|CONOUT\\$|COM[1-9]|LPT[1-9]");
    }
}
