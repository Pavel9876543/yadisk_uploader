package ru.pavel9876543.yadiskuploader;

import java.nio.charset.StandardCharsets;
import java.time.LocalDate;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.TreeMap;
import java.util.regex.Pattern;

final class DateRegistry {
    static final int MAX_BYTES=8*1024*1024;
    interface Store {
        byte[] read(String path,int max)throws Exception;
        void write(String path,byte[] content)throws Exception;
        void ensureDir(String path)throws Exception;
        void requireDir(String path)throws Exception;
        boolean mkdirUnique(String path)throws Exception;
        void remove(String path)throws Exception;
        default void releaseLock(String path)throws Exception{remove(path);}
        default long lockAgeSeconds(String path)throws Exception{return -1;}
        Map<String,String> list(String path)throws Exception;
        void move(String source,String target)throws Exception;
    }
    static class Match {
        final String source,target;final boolean conflict;
        Match(String source,String target,boolean conflict){this.source=source;this.target=target;this.conflict=conflict;}
        boolean equalsMatch(Match other){return source.equals(other.source)&&target.equals(other.target)&&conflict==other.conflict;}
    }
    static class Report {
        final String suffix;final List<Match> matches;final List<String> missing;
        Report(String suffix,List<Match> matches,List<String> missing){this.suffix=suffix;this.matches=matches;this.missing=missing;}
    }
    static class Plan {
        final String parent,target;final Pattern pattern;
        Plan(String parent,String target,Pattern pattern){this.parent=parent;this.target=target;this.pattern=pattern;}
    }
    final AppConfig config;final Store store;final String path;
    DateRegistry(AppConfig config,Store store){
        this.config=config;this.store=store;this.path=config.registryPath;
    }
    static Map<LocalDate,String> parse(byte[] raw)throws Exception{
        if(raw.length>MAX_BYTES)throw new IllegalArgumentException("Файл приписок слишком большой");
        String text=StandardCharsets.UTF_8.newDecoder().decode(java.nio.ByteBuffer.wrap(raw)).toString();
        if(text.startsWith("\uFEFF"))text=text.substring(1);
        Map<LocalDate,String> records=new TreeMap<>();
        for(String line:text.split("\\R")){
            if(line.trim().isEmpty())continue;
            if(line.length()<12||line.charAt(10)!=' ')throw new IllegalArgumentException("Некорректная строка файла приписок");
            LocalDate day=LocalDate.parse(line.substring(0,10),AppConfig.DATE);
            String suffix=AppConfig.validateSuffix(line.substring(11));
            if(suffix.isEmpty()||records.put(day,suffix)!=null)throw new IllegalArgumentException("Пустая приписка или повторяющаяся дата");
        }
        return records;
    }
    static byte[] encode(Map<LocalDate,String> values){
        StringBuilder text=new StringBuilder();
        new TreeMap<>(values).forEach((day,suffix)->text.append(AppConfig.DATE.format(day)).append(' ')
                .append(AppConfig.validateSuffix(suffix)).append('\n'));
        byte[] bytes=text.toString().getBytes(StandardCharsets.UTF_8);
        if(bytes.length>MAX_BYTES)throw new IllegalArgumentException("Файл приписок слишком большой");
        return bytes;
    }
    String parent(){String parent=path.substring(0,path.lastIndexOf('/'));return parent.isEmpty()?"/":parent;}
    Map<LocalDate,String> read()throws Exception{
        store.requireDir(parent());
        byte[] raw=store.read(path,MAX_BYTES);
        if(raw==null)return new TreeMap<>();
        try{return parse(raw);}
        catch(Exception e){throw new IllegalArgumentException("Некорректный файл приписок: "+path+". "+(e.getMessage()==null?"Проверьте UTF-8, даты и записи":e.getMessage()),e);}
    }
    String lookup(LocalDate day)throws Exception{return read().get(day);}
    void save(LocalDate day,String suffix)throws Exception{
        suffix=AppConfig.validateSuffix(suffix);
        store.requireDir(parent());
        String lock=path+".lock";
        if(!store.mkdirUnique(lock))throw new IllegalStateException("Файл приписок заблокирован текущей или незавершённой операцией. Если другие устройства закончили работу, в настройках нажмите «Снять зависшую блокировку». Путь: "+lock);
        Exception failure=null;
        try{
            Map<LocalDate,String> data=read();
            if(suffix.isEmpty())data.remove(day);else data.put(day,suffix);
            byte[] expected=encode(data);
            store.write(path,expected);
            byte[] saved=store.read(path,MAX_BYTES);
            if(!java.util.Arrays.equals(expected,saved))throw new IllegalStateException("Не удалось подтвердить сохранение файла приписок. Проверьте файл и повторите попытку: "+path);
        }catch(Exception e){failure=e;throw e;}finally{
            try{store.releaseLock(lock);}catch(Exception e){
                String warning="Не удалось снять блокировку файла приписок: "+lock+". Проверьте её после завершения всех операций.";
                if(failure==null)throw new IllegalStateException("Запись сохранена. "+warning,e);
                failure.addSuppressed(new IllegalStateException(warning,e));
            }
        }
    }
    boolean releaseStaleLock()throws Exception{
        String lock=path+".lock";long age=store.lockAgeSeconds(lock);
        if(age==-2)return false;
        if(age<900)throw new IllegalStateException("Блокировка создана менее 15 минут назад или её возраст неизвестен. Дождитесь завершения работы других устройств и повторите позже.");
        if(!store.list(lock).isEmpty())throw new IllegalStateException("В блокировке есть данные; автоматическое удаление запрещено.");
        if(store.lockAgeSeconds(lock)<900)throw new IllegalStateException("Блокировка изменилась. Дождитесь завершения работы других устройств.");
        store.releaseLock(lock);return true;
    }
    static List<Plan> plans(List<AppConfig.Destination> destinations,LocalDate day,String suffix){
        Map<String,Plan> result=new LinkedHashMap<>();
        String marker="__YADISK_DATE_SLOT__",base=AppConfig.DATE.format(day);
        for(AppConfig.Destination dest:destinations){
            String[] parts=AppConfig.format(dest.template,day,marker).replaceAll("^/+|/+$","").split("/");
            String parent="";
            for(String segment:parts){
                if(segment.contains(marker)){
                    String p=parent.isEmpty()?"/":parent;
                    String target=segment.replace(marker,base+(suffix.isEmpty()?"":" "+suffix));
                    String[] pieces=segment.split(Pattern.quote(marker),-1);
                    StringBuilder regex=new StringBuilder();
                    for(int i=0;i<pieces.length;i++){
                        if(i>0)regex.append(Pattern.quote(base)).append("(?: .+)?");
                        regex.append(Pattern.quote(pieces[i]));
                    }
                    result.putIfAbsent(p+"\n"+target,new Plan(p,target,Pattern.compile(regex.toString())));
                    break;
                }
                parent+="/"+segment;
            }
        }
        return new ArrayList<>(result.values());
    }
    Report inspect(LocalDate day)throws Exception{
        String suffix=read().getOrDefault(day,"");
        List<Match> matches=new ArrayList<>();List<String> missing=new ArrayList<>();
        Map<String,Map<String,String>> cache=new LinkedHashMap<>();
        for(Plan plan:plans(config.destinations,day,suffix)){
            if(!cache.containsKey(plan.parent))cache.put(plan.parent,store.list(plan.parent));
            Map<String,String> names=cache.get(plan.parent);boolean found=false;
            for(Map.Entry<String,String> entry:names.entrySet()){
                String name=entry.getKey();
                if(!"dir".equals(entry.getValue())||!plan.pattern.matcher(name).matches())continue;
                found=true;matches.add(new Match(join(plan.parent,name),join(plan.parent,plan.target),
                        !name.equals(plan.target)&&names.containsKey(plan.target)));
            }
            if(!found)missing.add(join(plan.parent,plan.target));
        }
        return new Report(suffix,matches,missing);
    }
    void rename(LocalDate day,Match selected)throws Exception{
        boolean valid=false;
        for(Match item:inspect(day).matches)if(item.equalsMatch(selected)&&!item.conflict&&!item.source.equals(item.target))valid=true;
        if(!valid)throw new IllegalStateException("Папка или приписка изменились. Проверьте дату заново.");
        store.move(selected.source,selected.target);
    }
    static String join(String parent,String name){return parent.replaceAll("/+$","")+"/"+name;}
}
