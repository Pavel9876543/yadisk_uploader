package ru.pavel9876543.yadiskuploader;

import android.content.Context;
import android.graphics.Typeface;
import android.text.Editable;
import android.text.TextWatcher;
import android.text.InputType;
import android.widget.Button;
import android.widget.CheckBox;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.TextView;
import org.json.JSONArray;
import org.json.JSONObject;
import java.util.UUID;
import java.util.function.Consumer;

/** Form edits a copy of the complete document, including unknown fields. */
final class ConfigurationForm extends LinearLayout {
    final JSONObject document;
    final Consumer<String> changed,save;
    Button saveButton;
    final TextView status;
    static final String[][] APP_FIELDS={
        {"name","Название программы"},{"update_path","Общая папка обновлений"},
        {"windows_archive_path","ZIP для Windows"},{"windows_version_path","Файл версии Windows"},
        {"android_apk_path","APK для Android"},{"android_version_path","Файл версии Android"},
        {"date_suffixes_path","Общий файл приписок"},{"settings_path","JSON настроек на Яндекс.Диске"}};

    ConfigurationForm(Context context,String raw,Consumer<String> changed,Consumer<String> save)throws Exception{
        super(context);setOrientation(VERTICAL);document=new JSONObject(raw);this.changed=changed;this.save=save;
        status=new TextView(context);build();
    }
    void notifyDraft(){changed.accept(document.toString());}
    void title(LinearLayout parent,String value){
        TextView view=new TextView(getContext());view.setText(value);view.setTextSize(17);view.setTypeface(null,Typeface.BOLD);
        view.setPadding(0,20,0,8);parent.addView(view);
    }
    void note(LinearLayout parent,String value){TextView v=new TextView(getContext());v.setText(value);v.setTextSize(13);parent.addView(v);}
    EditText field(LinearLayout parent,String label,String value,String tag,Consumer<String> update){
        note(parent,label);EditText v=new EditText(getContext());v.setSingleLine(!tag.equals("date_suffixes"));
        if(tag.equals("date_suffixes")){v.setMinLines(3);v.setInputType(InputType.TYPE_CLASS_TEXT|InputType.TYPE_TEXT_FLAG_MULTI_LINE);}
        v.setText(value);v.setTag(tag);
        v.setTextSize(14);parent.addView(v,new LayoutParams(-1,-2));
        v.addTextChangedListener(new TextWatcher(){
            public void beforeTextChanged(CharSequence s,int start,int count,int after){}
            public void onTextChanged(CharSequence s,int start,int before,int count){update.accept(s.toString());notifyDraft();}
            public void afterTextChanged(Editable e){}
        });return v;
    }
    Button button(LinearLayout parent,String text,Runnable action){
        Button v=new Button(getContext());v.setText(text);v.setAllCaps(false);v.setOnClickListener(w->action.run());
        parent.addView(v,new LayoutParams(-1,-2));return v;
    }
    static void put(JSONObject node,String key,Object value){try{node.put(key,value);}catch(Exception e){throw new IllegalArgumentException(e);}}
    void textField(LinearLayout parent,JSONObject node,String key,String label,String tag,boolean optional){
        field(parent,label,node.optString(key,""),tag,value->{
            if(optional&&value.trim().isEmpty())node.remove(key);else put(node,key,value);
        });
    }
    void build(){
        removeAllViews();
        note(this,"Редкие настройки. Изменения применяются после сохранения. Токен и локальные папки остаются прежними.");
        saveButton=button(this,"Сохранить конфигурацию",this::saveDraft);saveButton.setTag("save_configuration");
        addView(status);
        JSONObject app=document.optJSONObject("app");
        if(app!=null){
            title(this,"Программа и обновления");note(this,"Установленная версия: "+app.optString("version"));
            for(String[] item:APP_FIELDS)textField(this,app,item[0],item[1],"app."+item[0],!item[0].equals("name")&&!item[0].equals("update_path"));
        }
        title(this,"Приписки к датам");
        CheckBox ask=new CheckBox(getContext());ask.setText("Спрашивать приписку при отправке");ask.setTag("ask_date_suffix");
        ask.setChecked(document.optBoolean("ask_date_suffix",false));
        ask.setOnCheckedChangeListener((v,checked)->{put(document,"ask_date_suffix",checked);notifyDraft();});addView(ask);
        JSONArray presets=document.optJSONArray("date_suffixes");StringBuilder values=new StringBuilder();
        if(presets!=null)for(int i=0;i<presets.length();i++){if(i>0)values.append('\n');values.append(presets.optString(i));}
        EditText suffix=field(this,"Готовые приписки — по одной в строке",values.toString(),"date_suffixes",value->{
            JSONArray list=new JSONArray();for(String line:value.split("\\R"))if(!line.trim().isEmpty())list.put(line.trim());put(document,"date_suffixes",list);
        });
        title(this,"Вопросы, категории и пути загрузки");note(this,"В путях можно использовать {year}, {date}, {R}.");
        question(this,document,"root");
    }
    void question(LinearLayout parent,JSONObject node,String tag){
        textField(parent,node,"question","Вопрос",tag+".question",false);
        JSONArray options=node.optJSONArray("options");if(options==null)return;
        for(int i=0;i<options.length();i++){
            JSONObject item=options.optJSONObject(i);if(item==null)continue;final int index=i;
            LinearLayout body=new LinearLayout(getContext());body.setOrientation(VERTICAL);body.setPadding(18,8,0,14);parent.addView(body);
            String id=item.optString("id",tag+"."+i);
            title(body,item.optString("label","Новая категория"));textField(body,item,"label","Название варианта",id+".label",false);
            if(item.has("options"))question(body,item,tag+"."+i);
            else{
                textField(body,item,"yadisk_path","Путь на Яндекс.Диске",id+".yadisk_path",false);
                JSONArray ext=item.optJSONArray("extensions");StringBuilder text=new StringBuilder();
                if(ext!=null)for(int n=0;n<ext.length();n++){if(n>0)text.append(", ");text.append(ext.optString(n));}
                field(body,"Расширения через запятую",text.toString(),id+".extensions",value->{
                    JSONArray list=new JSONArray();for(String part:value.trim().split("[,;\\s]+"))if(!part.isEmpty())list.put(part);put(item,"extensions",list);
                });
            }
            button(body,"Выше",()->move(options,index,-1));button(body,"Ниже",()->move(options,index,1));
            button(body,"Удалить",()->{options.remove(index);notifyDraft();build();});
        }
        button(parent,"+ Категория файлов",()->add(node,false));button(parent,"+ Раздел с вопросом",()->add(node,true));
    }
    void add(JSONObject node,boolean question){
        JSONObject item=new JSONObject();put(item,"label",question?"Новый раздел":"Новая категория");
        if(question){put(item,"question","Выберите вариант");put(item,"options",new JSONArray());}
        else{put(item,"id","category_"+UUID.randomUUID().toString().substring(0,8));put(item,"yadisk_path","/Архив/{date}");put(item,"extensions",new JSONArray().put(".jpg"));}
        node.optJSONArray("options").put(item);notifyDraft();build();
    }
    void move(JSONArray list,int from,int step){
        int to=from+step;if(to<0||to>=list.length())return;
        try{Object old=list.get(from);list.put(from,list.get(to));list.put(to,old);}catch(Exception e){throw new IllegalArgumentException(e);}
        notifyDraft();build();
    }
    void saveDraft(){
        try{AppConfig.parse(document.toString());save.accept(document.toString());status.setText("Конфигурация проверена.");}
        catch(Exception e){status.setText(e.getMessage()==null?"Проверьте заполненные поля":e.getMessage());}
    }
}
