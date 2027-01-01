package ru.pavel9876543.yadiskuploader;

import android.Manifest;
import android.app.Activity;
import android.app.AlertDialog;
import android.app.DatePickerDialog;
import android.content.ClipData;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.Context;
import android.content.pm.PackageManager;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.provider.Settings;
import android.text.Editable;
import android.text.InputType;
import android.text.TextWatcher;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ProgressBar;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;
import org.json.JSONObject;
import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.time.LocalDate;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.function.Consumer;

public final class MainActivity extends Activity {
    private static final String PREFS="yadisk_private";
    private static final int PICK_FOLDER=10,PICK_FILES=11,PICK_DEFAULT=12,INSTALL_PERMISSION=13,NOTIFICATIONS=14,PICK_IMPORT=15,PICK_EXPORT=16;
    private static final int BG=0xFFEAF1F3, WHITE=0xFFFFFFFF, TEXT=0xFF203746, MUTED=0xFF526879, TEAL=0xFF087F72;
    private SharedPreferences prefs;
    private AppConfig config;
    private String bundledJson,configJson,jsonDraft,configError="",installedVersion="";
    private int tab=0;
    private String defaultTargetId,pendingRemote,pendingDestinationId;
    private Uri folder;
    private ArrayList<Uri> files=new ArrayList<>();
    private boolean busy, destroyed;
    private DiskClient.Cancellation remoteCancel;
    interface DiskFactory{DiskClient create(String token,DiskClient.Cancellation cancellation);}
    DiskFactory diskFactory=DiskClient::new;
    private final ExecutorService executor=Executors.newSingleThreadExecutor();
    private final Handler handler=new Handler(Looper.getMainLooper());
    private LinearLayout outer,content,nav,fileSelectionList;
    private final List<Button> fileRemoveButtons=new ArrayList<>();
    private TextView operationLabel;
    private ProgressBar operationProgress;
    private String operationTitle="Обращение к Яндекс.Диску…";
    private int operationPercent=-1;
    private String pendingExport;
    private SettingsTransfer.Parsed resumeImport;
    private TextView header,sourceLabel,stateText,stateDetail,registryStatusView,updateStatusView;
    private ProgressBar uploadProgress,updateProgress;
    private Button send,folderButton,filesButton,clearButton,cancelUpload,updateButton,cancelRemote;
    private EditText tokenInput,registryInput,jsonInput;
    private LocalDate registryDate=LocalDate.now();
    private String registryDraft="",registryStatus="",updateStatus="";
    private int updatePercent=-2;
    private String sourceKey="", sourceText="";
    private final List<Button> actions=new ArrayList<>();
    private final Runnable tick=new Runnable(){@Override public void run(){if(destroyed)return;refresh();handler.postDelayed(this,350);}};

    static String token(Context context){return context.getSharedPreferences(PREFS,MODE_PRIVATE).getString("token","");}
    @Override public void onCreate(Bundle state){
        super.onCreate(state);
        prefs=getSharedPreferences(PREFS,MODE_PRIVATE);
        try{
            installedVersion=getPackageManager().getPackageInfo(getPackageName(),0).versionName;
            try(InputStream input=getAssets().open("config.json");ByteArrayOutputStream out=new ByteArrayOutputStream()){
                byte[] bytes=new byte[16384];int n;while((n=input.read(bytes))!=-1)out.write(bytes,0,n);
                bundledJson=new String(out.toByteArray(),StandardCharsets.UTF_8);
            }
            configJson=prefs.getString("config_json",bundledJson);
            String migrated=LocationUpgrade.migrate(configJson,bundledJson);
            if(!migrated.equals(configJson)){
                migrated=normalizeInstalledMetadata(migrated);AppConfig.parse(migrated);
                if(!prefs.edit().putString("config_json_backup",configJson).putString("config_json",migrated).commit())
                    throw new IllegalStateException("Не удалось обновить пути конфигурации. Предыдущий JSON сохранён.");
                configJson=migrated;
            }
            configJson=normalizeInstalledMetadata(configJson);
            config=AppConfig.parse(configJson);jsonDraft=configJson;
        }catch(Exception e){configError=message(e);jsonDraft=configJson!=null?configJson:"{}";}
        if(state!=null){
            tab=state.getInt("tab",0);folder=state.getParcelable("folder");
            ArrayList<Uri> saved=state.getParcelableArrayList("files");if(saved!=null)files=saved;
            defaultTargetId=state.getString("defaultId");pendingRemote=state.getString("remote");pendingDestinationId=state.getString("destination");
            registryDraft=state.getString("suffix","");registryDate=LocalDate.parse(state.getString("day",LocalDate.now().toString()));
            jsonDraft=state.getString("json",jsonDraft);
        }
        outer=new LinearLayout(this);outer.setOrientation(LinearLayout.VERTICAL);outer.setBackgroundColor(BG);
        outer.setOnApplyWindowInsetsListener((v,insets)->{
            v.setPadding(dp(14)+insets.getSystemWindowInsetLeft(),dp(12)+insets.getSystemWindowInsetTop(),
                    dp(14)+insets.getSystemWindowInsetRight(),dp(10)+insets.getSystemWindowInsetBottom());return insets;
        });
        header=new TextView(this);header.setTextSize(23);header.setTextColor(TEXT);header.setTypeface(null,Typeface.BOLD);
        outer.addView(header,new LinearLayout.LayoutParams(-1,-2));
        nav=new LinearLayout(this);nav.setOrientation(LinearLayout.HORIZONTAL);outer.addView(nav,new LinearLayout.LayoutParams(-1,-2));
        operationLabel=text("",14,MUTED);outer.addView(operationLabel);
        operationProgress=new ProgressBar(this,null,android.R.attr.progressBarStyleHorizontal);operationProgress.setMax(100);outer.addView(operationProgress,new LinearLayout.LayoutParams(-1,dp(8)));
        ScrollView scroll=new ScrollView(this);scroll.setFillViewport(true);
        content=new LinearLayout(this);content.setOrientation(LinearLayout.VERTICAL);scroll.addView(content,new ScrollView.LayoutParams(-1,-2));
        outer.addView(scroll,new LinearLayout.LayoutParams(-1,0,1));setContentView(outer);outer.requestApplyInsets();
        showTab(UploadService.state.busy?0:Math.min(2,Math.max(0,tab)));
        handler.post(tick);
    }
    private String normalizeInstalledMetadata(String raw)throws Exception{
        JSONObject root=new JSONObject(raw);JSONObject app=root.getJSONObject("app");
        if(installedVersion!=null&&!installedVersion.isEmpty())app.put("version",installedVersion);
        if(bundledJson!=null){
            JSONObject bundled=new JSONObject(bundledJson);
            if(bundled.has("android"))root.put("android",bundled.getJSONObject("android"));
        }
        return root.toString(2);
    }
    @Override protected void onSaveInstanceState(Bundle out){
        super.onSaveInstanceState(out);out.putInt("tab",tab);out.putParcelable("folder",folder);out.putParcelableArrayList("files",files);
        out.putString("defaultId",defaultTargetId);out.putString("remote",pendingRemote);out.putString("destination",pendingDestinationId);
        out.putString("suffix",registryDraft);out.putString("day",registryDate.toString());out.putString("json",jsonDraft);
    }
    int dp(float v){return Math.round(v*getResources().getDisplayMetrics().density);}
    GradientDrawable bg(int color,int radius){GradientDrawable d=new GradientDrawable();d.setColor(color);d.setCornerRadius(dp(radius));return d;}
    TextView text(String value,int size,int color){
        TextView t=new TextView(this);t.setText(value);t.setTextSize(size);t.setTextColor(color);t.setPadding(0,dp(3),0,dp(3));return t;
    }
    LinearLayout row(){LinearLayout r=new LinearLayout(this);r.setOrientation(LinearLayout.HORIZONTAL);r.setGravity(Gravity.CENTER_VERTICAL);return r;}
    Button button(String label,Runnable click,boolean primary){
        Button b=new Button(this);b.setText(label);b.setAllCaps(false);b.setTextColor(primary?WHITE:TEAL);b.setBackgroundTintList(null);
        b.setBackground(bg(primary?TEAL:0xFFE5F0EF,9));b.setPadding(dp(10),dp(8),dp(10),dp(8));b.setMinHeight(dp(44));
        b.setOnClickListener(v->click.run());return b;
    }
    void add(LinearLayout parent,View view){LinearLayout.LayoutParams p=new LinearLayout.LayoutParams(-1,-2);p.setMargins(0,dp(4),0,dp(4));parent.addView(view,p);}
    void weight(LinearLayout parent,View v){LinearLayout.LayoutParams p=new LinearLayout.LayoutParams(0,-2,1);p.setMargins(dp(2),dp(4),dp(2),dp(4));parent.addView(v,p);}
    LinearLayout card(String title){
        LinearLayout c=new LinearLayout(this);c.setOrientation(LinearLayout.VERTICAL);c.setBackground(bg(WHITE,12));c.setPadding(dp(14),dp(12),dp(14),dp(12));
        TextView h=text(title,17,TEXT);h.setTypeface(null,Typeface.BOLD);add(c,h);add(content,c);return c;
    }
    EditText input(String hint,String value){
        EditText e=new EditText(this);e.setTextColor(TEXT);e.setHintTextColor(MUTED);e.setHint(hint);e.setText(value);e.setTextSize(15);
        e.setSingleLine(true);return e;
    }
    void track(EditText e,Consumer<String> callback){e.addTextChangedListener(new TextWatcher(){
        public void beforeTextChanged(CharSequence s,int start,int count,int after){}
        public void onTextChanged(CharSequence s,int start,int before,int count){callback.accept(s.toString());}
        public void afterTextChanged(Editable e){}
    });}
    void showTab(int value){
        tab=value;content.removeAllViews();nav.removeAllViews();actions.clear();
        header.setText((config==null?"YadiskUploader":config.name)+" • "+installedVersion);
        String[] tabs={"Загрузка","Настройки","Конфигурация"};
        for(int i=0;i<tabs.length;i++){final int index=i;Button b=button(tabs[i],()->{
            if(!busy&&!UploadService.state.busy)showTab(index);
        },i==tab);b.setTextSize(12);weight(nav,b);}
        if(tab==0)buildUpload();
        else if(tab==1)buildSettings();
        else buildServiceData();
        refresh();
    }
    void buildUpload(){
        LinearLayout c=card("Источник файлов");
        sourceKey="";
        sourceLabel=text("",15,TEXT);add(c,sourceLabel);
        fileSelectionList=new LinearLayout(this);fileSelectionList.setOrientation(LinearLayout.VERTICAL);add(c,fileSelectionList);
        LinearLayout r=row();
        folderButton=button("Папка…",()->pickFolder(PICK_FOLDER,null),false);
        filesButton=button("Файлы…",this::pickFiles,false);clearButton=button("Очистить",()->{if(!busy&&!UploadService.state.busy){folder=null;files.clear();releaseUnusedPermissions();refresh();}},false);
        weight(r,folderButton);weight(r,filesButton);weight(r,clearButton);add(c,r);
        add(c,text("Если источник не выбран, используется папка по умолчанию для категории.",13,MUTED));
        send=button("Отправить",this::send,true);add(c,send);
        if(config==null)add(c,text("Ошибка JSON: "+configError,14,0xFFB42318));
        c=card("Прогресс загрузки");stateText=text("",16,TEXT);stateDetail=text("",14,MUTED);add(c,stateText);add(c,stateDetail);
        uploadProgress=new ProgressBar(this,null,android.R.attr.progressBarStyleHorizontal);uploadProgress.setMax(100);add(c,uploadProgress);
        cancelUpload=button("Отменить загрузку",()->startService(new Intent(this,UploadService.class).setAction(UploadService.ACTION_CANCEL)),false);add(c,cancelUpload);
    }
    void renderSelectedFiles(){
        fileSelectionList.removeAllViews();fileRemoveButtons.clear();
        if(folder!=null)return;
        for(Uri uri:files){
            LinearLayout row=row();TextView name=text(MediaSelection.label(getContentResolver(),uri),14,TEXT);weight(row,name);
            Button remove=button("×",()->removeSelectedFile(uri),false);remove.setContentDescription("Убрать из списка: "+name.getText());
            row.addView(remove,new LinearLayout.LayoutParams(dp(48),-2));fileRemoveButtons.add(remove);add(fileSelectionList,row);
        }
    }
    void removeSelectedFile(Uri uri){
        if(busy||UploadService.state.busy)return;
        files.remove(uri);releaseUnusedPermissions();refresh();
    }
    void buildSettings(){
        LinearLayout c;
        c=card("Обновление программы");add(c,text("Установленная версия: "+installedVersion,14,MUTED));
        updateStatusView=text(updateStatus,14,MUTED);add(c,updateStatusView);
        updateProgress=new ProgressBar(this,null,android.R.attr.progressBarStyleHorizontal);updateProgress.setMax(100);add(c,updateProgress);
        updateButton=button("Обновить",this::checkUpdate,true);add(c,updateButton);actions.add(updateButton);
        cancelRemote=button("Отменить сетевую операцию",()->{if(remoteCancel!=null){DiskClient.Cancellation current=remoteCancel;new Thread(current::cancel).start();}},false);add(c,cancelRemote);

        c=card("Яндекс.Диск");
        tokenInput=input("OAuth-токен",token(this));tokenInput.setInputType(InputType.TYPE_CLASS_TEXT|InputType.TYPE_TEXT_VARIATION_PASSWORD);add(c,tokenInput);
        LinearLayout r=row();
        Button save=button("Сохранить токен",()->{
            String token=tokenInput.getText().toString().trim();
            if(token.isEmpty()){alert("Токен","Введите токен.");return;}
            prefs.edit().putString("token",token).apply();toast("Токен сохранён");
        },true);
        Button check=button("Проверить",()->{operationTitle="Проверка токена…";remoteWithToken(tokenInput.getText().toString(),disk->disk.checkToken(),ok->toast("Соединение установлено"));},false);
        weight(r,save);weight(r,check);add(c,r);actions.add(save);actions.add(check);

        c=card("Локальные папки по умолчанию");
        if(config!=null)for(AppConfig.Destination dest:config.destinations){
            add(c,text(dest.label,14,TEXT));
            String saved=prefs.getString("folder."+dest.id,"");
            LinearLayout rr=row();
            Button choose=button(saved.isEmpty()?"Выбрать папку":MediaSelection.label(getContentResolver(),Uri.parse(saved)),()->pickFolder(PICK_DEFAULT,dest.id),false);
            Button remove=button("Очистить",()->{saveDefault(dest.id,null);showTab(1);},false);
            weight(rr,choose);rr.addView(remove);add(c,rr);actions.add(choose);actions.add(remove);
        }
        add(c,text("Папки сохраняются автоматически.",13,MUTED));

        c=card("Приписки к датам");
        if(config!=null)add(c,text("Файл на Яндекс.Диске: "+config.registryPath+"\nПапка должна существовать. Отсутствующий .txt будет создан при сохранении.",13,MUTED));
        Button dateButton=button(registryDate.format(AppConfig.DATE),()->chooseDate(registryDate,day->{
            registryDate=day;registryDraft="";registryStatus="";showTab(1);
            if(config==null)return;
            remote("Чтение приписки…",disk->new DateRegistry(config,disk).lookup(day),suffix->{registryDraft=suffix==null?"":suffix;registryStatus=suffix==null?"Записи на эту дату нет.":"Приписка найдена.";showTab(1);});
        }),false);add(c,dateButton);actions.add(dateButton);
        registryInput=input("Приписка, например Рождество",registryDraft);track(registryInput,s->registryDraft=s);add(c,registryInput);
        Button saveDate=button("Сохранить на Яндекс.Диске",this::saveRegistry,true);add(c,saveDate);actions.add(saveDate);
        Button checkFolders=button("Проверить папки на выбранную дату",this::inspectFolders,false);add(c,checkFolders);actions.add(checkFolders);
        Button recover=button("Снять зависшую блокировку",()->new AlertDialog.Builder(this).setTitle("Восстановление приписок")
                .setMessage("Убедитесь, что другие устройства завершили редактирование. Будет снята только пустая блокировка старше 15 минут; файл приписок останется прежним.")
                .setNegativeButton("Отмена",null).setPositiveButton("Снять блокировку",(d,w)->{
                    if(config!=null)remote("Снятие зависшей блокировки…",disk->new DateRegistry(config,disk).releaseStaleLock(),removed->{registryStatus=removed?"Блокировка снята. Теперь сохраните приписку.":"Блокировки нет.";showTab(1);});
                }).show(),false);add(c,recover);actions.add(recover);
        registryStatusView=text(registryStatus,13,MUTED);add(c,registryStatusView);

    }
    void buildServiceData(){
        LinearLayout c=card("Конфигурация");
        add(c,text("Полный экспорт содержит токен и локальные папки. Перед импортом рекомендуется сохранить текущие настройки.",13,MUTED));
        Button export=button("Экспорт JSON…",this::exportSettings,false);add(c,export);actions.add(export);
        Button share=button("Поделиться JSON…",this::shareSettings,false);add(c,share);actions.add(share);
        Button importButton=button("Импорт JSON…",this::importSettings,false);add(c,importButton);actions.add(importButton);
        Button remoteSettings=button("Обновить настройки через Яндекс.Диск",()->{
            if(config!=null)remote("Скачивание JSON настроек…",disk->SettingsTransfer.download(config,disk),this::confirmSettingsImport);
        },true);add(c,remoteSettings);actions.add(remoteSettings);
        try{
            ConfigurationForm form=new ConfigurationForm(this,jsonDraft,value->jsonDraft=value,this::saveConfig);
            add(c,form);actions.add(form.saveButton);
        }catch(Exception e){
            add(c,text("Не удалось открыть форму: "+message(e),14,0xFFB42318));
            jsonInput=new EditText(this);jsonInput.setText(jsonDraft);jsonInput.setMinLines(10);
            jsonInput.setInputType(InputType.TYPE_CLASS_TEXT|InputType.TYPE_TEXT_FLAG_MULTI_LINE);
            track(jsonInput,value->jsonDraft=value);add(c,jsonInput);
            Button save=button("Проверить и сохранить JSON",()->saveConfig(jsonDraft),true);add(c,save);actions.add(save);
        }
        Button discard=button("Отменить несохранённые изменения",()->{jsonDraft=configJson;showTab(2);},false);add(c,discard);actions.add(discard);
        Button reset=button("Восстановить настройки из APK",()->new AlertDialog.Builder(this).setTitle("Восстановить настройки?")
                .setMessage("Локальные изменения конфигурации будут заменены настройками из APK. Токен и папки сохранятся.")
                .setNegativeButton("Отмена",null).setPositiveButton("Восстановить",(d,w)->restoreBundled()).show(),false);add(c,reset);actions.add(reset);
    }
    void restoreBundled(){
        try{
            String normalized=normalizeInstalledMetadata(bundledJson);
            config=AppConfig.parse(normalized);configJson=normalized;jsonDraft=normalized;configError="";
            prefs.edit().remove("config_json").apply();showTab(2);toast("JSON из APK восстановлен");
        }catch(Exception e){alert("Ошибка JSON",message(e));}
    }
    void saveConfig(String raw){
        if(busy||UploadService.state.busy){alert("Конфигурация","Дождитесь завершения текущей операции.");return;}
        try{
            String normalized=normalizeInstalledMetadata(raw);AppConfig newConfig=AppConfig.parse(normalized);
            if(!prefs.edit().putString("config_json_backup",configJson).putString("config_json",normalized).commit())
                throw new IllegalStateException("Не удалось сохранить конфигурацию. Предыдущие настройки сохранены.");
            config=newConfig;configJson=normalized;jsonDraft=normalized;configError="";
            showTab(2);toast("Конфигурация сохранена");
        }catch(Exception e){alert("Ошибка JSON",message(e));}
    }
    void refresh(){
        boolean upload=UploadService.state.busy,locked=busy||upload;
        operationLabel.setVisibility(locked?View.VISIBLE:View.GONE);operationProgress.setVisibility(locked?View.VISIBLE:View.GONE);
        if(locked){
            int percent=busy?operationPercent:UploadService.state.percent;
            operationLabel.setText(busy?operationTitle:UploadService.state.title);
            operationProgress.setIndeterminate(percent<0);if(percent>=0)operationProgress.setProgress(percent);
        }
        for(int i=0;i<nav.getChildCount();i++){View v=nav.getChildAt(i);v.setEnabled(!locked);}
        for(Button b:actions)b.setEnabled(!locked);
        if(tab==0&&sourceLabel!=null){
            String key=folder!=null?"folder:"+folder:files.toString();
            if(!key.equals(sourceKey)){
                sourceKey=key;
                sourceText=folder!=null?"Папка: "+MediaSelection.label(getContentResolver(),folder):
                        files.isEmpty()?"Источник не выбран":files.size()==1?MediaSelection.label(getContentResolver(),files.get(0)):"Выбрано файлов: "+files.size();
                renderSelectedFiles();
            }
            for(Button b:fileRemoveButtons)b.setEnabled(!locked);
            sourceLabel.setText(sourceText);
            send.setEnabled(!locked&&config!=null);folderButton.setEnabled(!locked);filesButton.setEnabled(!locked);clearButton.setEnabled(!locked);
            UploadService.State s=UploadService.state;
            stateText.setText(busy?"Проверка данных на Яндекс.Диске…":s.title);stateDetail.setText(s.detail);
            uploadProgress.setIndeterminate(busy||s.percent<0);if(s.percent>=0)uploadProgress.setProgress(s.percent);
            cancelUpload.setEnabled(upload);
        }else if(tab==1&&updateProgress!=null){
            updateProgress.setVisibility(updatePercent==-2?View.GONE:View.VISIBLE);
            updateProgress.setIndeterminate(updatePercent<0);if(updatePercent>=0)updateProgress.setProgress(updatePercent);
            updateStatusView.setText(updateStatus);registryStatusView.setText(registryStatus);
            cancelRemote.setEnabled(busy&&remoteCancel!=null);
            if(config==null){updateButton.setEnabled(false);}
        }
    }

    interface Work<T>{T run(DiskClient disk)throws Exception;}
    <T>void documentWork(String title,java.util.concurrent.Callable<T> work,Consumer<T> complete){
        if(busy||UploadService.state.busy)return;
        busy=true;operationTitle=title;operationPercent=-1;refresh();
        executor.execute(()->{
            try{T result=work.call();runOnUiThread(()->{if(destroyed)return;busy=false;refresh();try{complete.accept(result);}catch(Exception e){alert("Настройки",message(e));}});}
            catch(Exception e){runOnUiThread(()->{if(destroyed)return;busy=false;refresh();alert("Настройки",message(e));});}
        });
    }
    void exportSettings(){
        if(busy||UploadService.state.busy)return;
        try{
            pendingExport=SettingsTransfer.export(prefs,configJson);
            Intent intent=new Intent(Intent.ACTION_CREATE_DOCUMENT).setType("application/json").addCategory(Intent.CATEGORY_OPENABLE)
                    .putExtra(Intent.EXTRA_TITLE,SettingsProvider.FILE);
            startActivityForResult(intent,PICK_EXPORT);
        }catch(Exception e){pendingExport=null;alert("Экспорт",message(e));}
    }
    void shareSettings(){
        if(busy||UploadService.state.busy)return;
        documentWork("Подготовка JSON для отправки…",()->{
            String raw=SettingsTransfer.export(prefs,configJson);
            File target=new File(getCacheDir(),SettingsProvider.FILE),part=new File(getCacheDir(),SettingsProvider.FILE+".tmp");
            try(java.io.FileOutputStream out=new java.io.FileOutputStream(part)){out.write(raw.getBytes(StandardCharsets.UTF_8));}
            if(target.exists()&&!target.delete())throw new java.io.IOException("Не удалось заменить экспорт");
            if(!part.renameTo(target))throw new java.io.IOException("Не удалось сохранить экспорт");
            return Uri.parse("content://"+getPackageName()+".settings/settings.json");
        },uri->{
            Intent intent=new Intent(Intent.ACTION_SEND).setType("application/json").putExtra(Intent.EXTRA_STREAM,uri)
                    .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
            intent.setClipData(ClipData.newRawUri("JSON настроек",uri));startActivity(Intent.createChooser(intent,"Поделиться настройками (содержит токен)"));
        });
    }
    void importSettings(){
        if(busy||UploadService.state.busy)return;
        try{startActivityForResult(new Intent(Intent.ACTION_OPEN_DOCUMENT).setType("application/json").addCategory(Intent.CATEGORY_OPENABLE),PICK_IMPORT);}
        catch(Exception e){alert("Импорт",message(e));}
    }
    void confirmSettingsImport(SettingsTransfer.Parsed data){
        new AlertDialog.Builder(this).setTitle("Импорт настроек")
                .setMessage("Импорт заменит текущую конфигурацию и настройки этой платформы. Рекомендуется сначала экспортировать текущие данные. Продолжить?")
                .setNegativeButton("Отмена",null)
                .setNeutralButton("Сначала экспортировать…",(d,w)->{resumeImport=data;exportSettings();})
                .setPositiveButton("Импортировать",(d,w)->applyImportedSettings(data)).show();
    }
    void applyImportedSettings(SettingsTransfer.Parsed data){
        if(busy||UploadService.state.busy)return;
        try{
            String normalized=normalizeInstalledMetadata(data.configuration.toString());AppConfig imported=AppConfig.parse(normalized);
            documentWork("Импорт настроек…",()->{SettingsTransfer.apply(prefs,data,normalized,configJson);return normalized;},raw->{
                config=imported;configJson=raw;jsonDraft=raw;configError="";showTab(2);
                toast("Настройки импортированы. Для папок на новом устройстве может потребоваться повторный выбор.");
            });
        }catch(Exception e){alert("Импорт",message(e));}
    }
    <T>void remote(Work<T> work,Consumer<T> complete){remote("Работа с Яндекс.Диском…",work,complete);}
    <T>void remote(String title,Work<T> work,Consumer<T> complete){operationTitle=title;remoteWithToken(token(this),work,complete);}
    <T>void remoteWithToken(String token,Work<T> work,Consumer<T> complete){
        if(busy||UploadService.state.busy)return;
        if(token==null||token.trim().isEmpty()){alert("Токен","Сначала сохраните токен в настройках.");return;}
        busy=true;operationPercent=-1;remoteCancel=new DiskClient.Cancellation();DiskClient.Cancellation cancellation=remoteCancel;refresh();
        executor.execute(()->{
            try{T result=work.run(diskFactory.create(token,cancellation));cancellation.check();
                runOnUiThread(()->{if(destroyed)return;busy=false;remoteCancel=null;refresh();try{complete.accept(result);}catch(Exception e){alert("Операция",message(e));}});
            }catch(Exception e){runOnUiThread(()->{if(destroyed)return;busy=false;remoteCancel=null;updatePercent=-2;refresh();
                if(tab==1){updateStatus="";registryStatus="";refresh();}
                alert("Яндекс.Диск",UserErrors.message(e,cancellation.cancelledForUi()));});}
        });
    }
    void chooseDate(LocalDate initial,Consumer<LocalDate> result){
        DatePickerDialog dialog=new DatePickerDialog(this,(view,y,m,d)->result.accept(LocalDate.of(y,m+1,d)),
                initial.getYear(),initial.getMonthValue()-1,initial.getDayOfMonth());
        dialog.setTitle("Выберите дату");dialog.show();
    }
    void chooseQuestion(AppConfig.Question q,Consumer<AppConfig.Destination> complete){
        String[] labels=q.options.stream().map(o->o.label).toArray(String[]::new);
        new AlertDialog.Builder(this).setTitle(q.question).setItems(labels,(d,w)->{
            AppConfig.Option option=q.options.get(w);if(option.next!=null)chooseQuestion(option.next,complete);else complete.accept(option.destination);
        }).setNegativeButton("Отмена",null).show();
    }
    void send(){
        if(config==null||busy||UploadService.state.busy)return;
        if(token(this).isEmpty()){showTab(1);alert("Токен","Сначала сохраните токен.");return;}
        chooseQuestion(config.root,destination->chooseDate(LocalDate.now(),day->
                remote("Проверка приписки перед загрузкой…",disk->new DateRegistry(config,disk).lookup(day),saved->{
                    if(saved!=null)sendResolved(destination,day,saved);
                    else if(config.askSuffix)chooseSuffix(suffix->sendResolved(destination,day,suffix));
                    else sendResolved(destination,day,"");
                })));
    }
    void chooseSuffix(Consumer<String> result){
        ArrayList<String> items=new ArrayList<>();items.add("Без приписки");items.addAll(config.presets);items.add("Свой вариант…");
        new AlertDialog.Builder(this).setTitle("Приписка к дате").setItems(items.toArray(new String[0]),(dialog,index)->{
            if(index==0)result.accept("");
            else if(index==items.size()-1){
                EditText edit=input("Приписка","");new AlertDialog.Builder(this).setTitle("Введите приписку").setView(edit)
                        .setNegativeButton("Отмена",null).setPositiveButton("ОК",(d,w)->{try{result.accept(AppConfig.validateSuffix(edit.getText().toString()));}
                            catch(Exception e){alert("Приписка",message(e));}}).show();
            }else result.accept(items.get(index));
        }).setNegativeButton("Отмена",null).show();
    }
    void sendResolved(AppConfig.Destination dest,LocalDate day,String suffix){
        String remote=dest.resolve(day,suffix);
        if(folder!=null||!files.isEmpty()){startUpload(dest,remote,folder,new ArrayList<>(files));return;}
        String saved=prefs.getString("folder."+dest.id,"");
        if(!saved.isEmpty()){
            Uri uri=Uri.parse(saved);
            boolean readable=getContentResolver().getPersistedUriPermissions().stream().anyMatch(p->p.isReadPermission()&&p.getUri().equals(uri));
            if(readable){startUpload(dest,remote,uri,new ArrayList<>());return;}
            toast("Сохранённая папка недоступна. Выберите источник заново.");
        }
        new AlertDialog.Builder(this).setTitle("Выберите источник").setItems(new String[]{"Папка","Отдельные файлы"},(d,w)->{
            pendingRemote=remote;pendingDestinationId=dest.id;if(w==0)pickFolder(PICK_FOLDER,null);else pickFiles();
        }).setNegativeButton("Отмена",null).show();
    }
    void startUpload(AppConfig.Destination dest,String remote,Uri folder,ArrayList<Uri> files){
        try{
            if(Build.VERSION.SDK_INT>=33&&checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS)!=PackageManager.PERMISSION_GRANTED)
                requestPermissions(new String[]{Manifest.permission.POST_NOTIFICATIONS},NOTIFICATIONS);
            UploadService.start(this,folder,files,remote,dest.extensions);showTab(0);
        }catch(Exception e){alert("Загрузка",message(e));}
    }
    void pickFolder(int request,String destId){
        defaultTargetId=destId;
        Intent intent=new Intent(Intent.ACTION_OPEN_DOCUMENT_TREE);intent.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION|
                Intent.FLAG_GRANT_PERSISTABLE_URI_PERMISSION|Intent.FLAG_GRANT_PREFIX_URI_PERMISSION);
        try{startActivityForResult(intent,request);}catch(Exception e){alert("Выбор папки",message(e));}
    }
    void pickFiles(){
        Intent intent=new Intent(Intent.ACTION_OPEN_DOCUMENT);intent.setType("*/*");intent.addCategory(Intent.CATEGORY_OPENABLE);
        intent.putExtra(Intent.EXTRA_ALLOW_MULTIPLE,true);
        intent.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION|Intent.FLAG_GRANT_PERSISTABLE_URI_PERMISSION);
        try{startActivityForResult(intent,PICK_FILES);}catch(Exception e){alert("Выбор файлов",message(e));}
    }
    void saveDefault(String id,Uri uri){
        if(uri==null)prefs.edit().remove("folder."+id).apply();
        else prefs.edit().putString("folder."+id,uri.toString()).apply();
        releaseUnusedPermissions();
    }
    void releaseUnusedPermissions(){
        if(UploadService.state.busy)return;
        java.util.Set<String> used=new java.util.HashSet<>();
        if(folder!=null)used.add(folder.toString());
        for(Uri value:files)used.add(value.toString());
        for(java.util.Map.Entry<String,?> entry:prefs.getAll().entrySet())
            if(entry.getKey().startsWith("folder.")&&entry.getValue() instanceof String)used.add((String)entry.getValue());
        for(android.content.UriPermission permission:getContentResolver().getPersistedUriPermissions())
            if(permission.isReadPermission()&&!used.contains(permission.getUri().toString()))
                try{getContentResolver().releasePersistableUriPermission(permission.getUri(),Intent.FLAG_GRANT_READ_URI_PERMISSION);}
                catch(SecurityException ignored){}
    }
    @Override protected void onActivityResult(int request,int result,Intent data){
        super.onActivityResult(request,result,data);
        if(request==PICK_EXPORT){
            String raw=pendingExport;pendingExport=null;SettingsTransfer.Parsed resume=resumeImport;resumeImport=null;
            if(result!=RESULT_OK||data==null||data.getData()==null||raw==null)return;
            Uri uri=data.getData();documentWork("Экспорт настроек…",()->{
                try(java.io.OutputStream out=getContentResolver().openOutputStream(uri,"wt")){
                    if(out==null)throw new java.io.IOException("Файл для экспорта недоступен");out.write(raw.getBytes(StandardCharsets.UTF_8));
                }return true;
            },ok->{toast("Все настройки сохранены в JSON");if(resume!=null)confirmSettingsImport(resume);});return;
        }
        if(request==PICK_IMPORT){
            if(result==RESULT_OK&&data!=null&&data.getData()!=null){Uri uri=data.getData();
                documentWork("Чтение и проверка JSON…",()->SettingsTransfer.parse(SettingsTransfer.read(getContentResolver().openInputStream(uri))),this::confirmSettingsImport);
            }return;
        }
        if(request==INSTALL_PERMISSION){if(getPackageManager().canRequestPackageInstalls())openInstaller();else toast("Разрешение на установку не предоставлено");return;}
        if(request!=PICK_FOLDER&&request!=PICK_FILES&&request!=PICK_DEFAULT)return;
        if(result!=RESULT_OK||data==null){pendingDestinationId=null;pendingRemote=null;defaultTargetId=null;return;}
        try{
            if(request==PICK_DEFAULT){
                Uri uri=data.getData();UriAccess.validate(uri);
                if(defaultTargetId==null)throw new IllegalArgumentException("Категория папки не выбрана. Повторите выбор.");
                if(!UriAccess.persist(getContentResolver(),uri,data.getFlags()))
                    throw new SecurityException("Проводник не разрешил постоянный доступ к папке");
                saveDefault(defaultTargetId,uri);defaultTargetId=null;showTab(1);return;
            }
            if(request==PICK_FOLDER){
                Uri selected=data.getData();UriAccess.validate(selected);
                if(!android.provider.DocumentsContract.isTreeUri(selected))throw new IllegalArgumentException("Проводник не вернул папку. Повторите выбор.");
                UriAccess.persist(getContentResolver(),selected,data.getFlags());folder=selected;files.clear();
            }else{
                ArrayList<Uri> selected=UriAccess.pickedFiles(data);
                for(Uri uri:selected)UriAccess.persist(getContentResolver(),uri,data.getFlags());
                folder=null;for(Uri uri:selected)if(!files.contains(uri))files.add(uri);
            }
            releaseUnusedPermissions();
            if(pendingDestinationId!=null&&pendingRemote!=null){
                AppConfig.Destination dest=null;
                if(config!=null)for(AppConfig.Destination d:config.destinations)if(d.id.equals(pendingDestinationId))dest=d;
                String remote=pendingRemote;pendingDestinationId=null;pendingRemote=null;
                if(dest==null)throw new IllegalArgumentException("Категория загрузки изменилась. Нажмите «Отправить» заново.");
                startUpload(dest,remote,folder,new ArrayList<>(files));
            }else refresh();
        }catch(Exception e){
            pendingDestinationId=null;pendingRemote=null;defaultTargetId=null;
            refresh();alert("Выбор источника",message(e));
        }
    }

    void saveRegistry(){
        if(config==null){alert("JSON",configError);return;}
        try{
            String suffix=AppConfig.validateSuffix(registryDraft);LocalDate date=registryDate;
            remote("Чтение текущей приписки…",disk->new DateRegistry(config,disk).lookup(date),previous->confirmRegistryChange(date,previous,suffix));
        }catch(Exception e){alert("Приписка",message(e));}
    }
    void confirmRegistryChange(LocalDate day,String previous,String suffix){
        Runnable save=()->remote("Сохранение приписки…",disk->{new DateRegistry(config,disk,getCacheDir()).save(day,suffix,previous);return true;},ok->{
            registryStatus=suffix.isEmpty()?"Приписка удалена.":"Приписка сохранена на Яндекс.Диске.";refresh();});
        if(previous!=null)new AlertDialog.Builder(this).setTitle("Изменить приписку?")
                .setMessage("Дата: "+AppConfig.DATE.format(day)+"\nСейчас: «"+previous+"»\nНовая приписка: «"+(suffix.isEmpty()?"удалить приписку":suffix)+"»\n\nДействительно хотите изменить приписку?")
                .setNegativeButton("Отмена",(d,w)->{registryStatus="Изменение приписки отменено.";refresh();})
                .setPositiveButton("OK",(d,w)->save.run()).show();
        else if(suffix.isEmpty()){registryStatus="На эту дату приписки нет.";refresh();}else save.run();
    }
    void inspectFolders(){
        if(config==null){alert("JSON",configError);return;}
        LocalDate day=registryDate;remote("Проверка папок…",disk->new DateRegistry(config,disk).inspect(day),report->showReport(day,report));
    }
    void showReport(LocalDate day,DateRegistry.Report report){
        registryDraft=report.suffix;if(registryInput!=null)registryInput.setText(report.suffix);
        ArrayList<DateRegistry.Match> candidates=new ArrayList<>();
        StringBuilder text=new StringBuilder("Сохранённая приписка: ").append(report.suffix.isEmpty()?"нет":report.suffix);
        for(DateRegistry.Match match:report.matches){
            text.append("\n\n").append(match.source);
            if(match.source.equals(match.target))text.append(" — совпадает");
            else if(match.conflict)text.append(" — конфликт, путь назначения занят");
            else{candidates.add(match);text.append("\n→ ").append(match.target);}
        }
        for(String missing:report.missing)text.append("\n\nНе найдена: ").append(missing);
        if(report.matches.isEmpty()&&report.missing.isEmpty())text.append("\nВ маршрутах нет тега <date>.");
        registryStatus=text.toString();refresh();
        AlertDialog.Builder dialog=new AlertDialog.Builder(this).setTitle("Проверка папок").setMessage(text.toString()).setNegativeButton("Закрыть",null);
        if(!candidates.isEmpty())dialog.setPositiveButton("Переименовать…",(d,w)->chooseRename(day,candidates));
        dialog.show();
    }
    void chooseRename(LocalDate day,List<DateRegistry.Match> matches){
        String[] labels=matches.stream().map(m->m.source+" → "+m.target).toArray(String[]::new);
        new AlertDialog.Builder(this).setTitle("Выберите папку").setItems(labels,(dialog,index)->{
            DateRegistry.Match item=matches.get(index);
            new AlertDialog.Builder(this).setTitle("Переименовать папку?").setMessage(item.source+"\n→ "+item.target)
                    .setNegativeButton("Отмена",null).setPositiveButton("Переименовать",(d,w)->
                            remote("Переименование папки…",disk->{new DateRegistry(config,disk).rename(day,item);return true;},ok->{toast("Папка переименована");inspectFolders();})).show();
        }).setNegativeButton("Отмена",null).show();
    }
    void checkUpdate(){
        if(config==null)return;
        if(token(this).isEmpty()){alert("Токен","Сначала сохраните токен.");return;}
        updateStatus="Проверка версии на Яндекс.Диске…";updatePercent=-1;
        remote("Проверка обновлений…",disk->new AndroidUpdate(config,disk).check(),release->{
            if(installedVersion.equals(release.version)){updateStatus="Установлена актуальная версия.";updatePercent=100;refresh();return;}
            updateStatus="Доступна версия "+release.version;updatePercent=-2;refresh();
            new AlertDialog.Builder(this).setTitle("Обновление").setMessage("Версия "+release.version+". Скачать APK и открыть системный установщик?")
                    .setNegativeButton("Отмена",null).setPositiveButton("Скачать",(d,w)->downloadUpdate(release)).show();
        });
    }
    void downloadUpdate(AndroidUpdate.Release release){
        updateStatus="Скачивание APK…";updatePercent=-1;refresh();
        final long[] last={0};
        remote("Скачивание и проверка APK…",disk->new AndroidUpdate(config,disk).prepare(this,release,(done,total)->{
            long now=System.nanoTime();if(done!=total&&now-last[0]<100_000_000L)return;last[0]=now;
            runOnUiThread(()->{if(!destroyed){updatePercent=total>0?(int)Math.min(100,done*100.0/total):-1;operationPercent=updatePercent;refresh();}});
        }),file->{updatePercent=100;updateStatus="APK скачан и проверен.";refresh();installUpdate();});
    }
    void installUpdate(){
        if(!getPackageManager().canRequestPackageInstalls()){
            new AlertDialog.Builder(this).setTitle("Разрешение на установку")
                    .setMessage("Разрешите установку APK из этого приложения в системных настройках.")
                    .setNegativeButton("Позже",null).setPositiveButton("Настройки",(d,w)->{
                        try{startActivityForResult(new Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,Uri.parse("package:"+getPackageName())),INSTALL_PERMISSION);}
                        catch(Exception e){alert("Установка",message(e));}
                    }).show();
        }else openInstaller();
    }
    void openInstaller(){
        try{
            if(!new File(getCacheDir(),ApkProvider.APK).isFile())throw new IllegalStateException("Сначала скачайте обновление.");
            Uri uri=Uri.parse("content://"+getPackageName()+".updates/update.apk");
            Intent intent=new Intent(Intent.ACTION_VIEW);intent.setDataAndType(uri,"application/vnd.android.package-archive");
            intent.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);intent.setClipData(ClipData.newRawUri("APK",uri));
            startActivity(intent);
        }catch(Exception e){alert("Установка APK",message(e));}
    }
    static String message(Throwable e){return UserErrors.message(e);}
    void alert(String title,String message){new AlertDialog.Builder(this).setTitle(title).setMessage(message).setPositiveButton("ОК",null).show();}
    void toast(String msg){Toast.makeText(this,msg,Toast.LENGTH_SHORT).show();}
    @Override protected void onDestroy(){
        destroyed=true;handler.removeCallbacks(tick);
        if(remoteCancel!=null){DiskClient.Cancellation current=remoteCancel;new Thread(current::cancel).start();}
        executor.shutdownNow();super.onDestroy();
    }
}
