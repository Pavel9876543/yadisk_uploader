package ru.pavel9876543.yadiskuploader;

import android.content.Context;
import android.content.SharedPreferences;
import android.widget.EditText;
import android.widget.CheckBox;
import org.json.JSONObject;
import org.junit.Test;
import org.junit.After;
import org.junit.runner.RunWith;
import org.robolectric.Robolectric;
import org.robolectric.RobolectricTestRunner;
import org.robolectric.RuntimeEnvironment;
import org.robolectric.annotation.Config;
import java.lang.reflect.Field;
import java.util.concurrent.atomic.AtomicReference;
import static org.junit.Assert.*;

@RunWith(RobolectricTestRunner.class)
@Config(sdk=28,manifest=Config.NONE)
public class ConfigurationFormTest {
    String raw()throws Exception{
        JSONObject data=new JSONObject(DateRegistryTest.JSON);
        data.getJSONObject("app").put("date_suffixes_path","/Общие/Приписки.txt")
                .put("android_apk_path","/Софт/Android.apk").put("android_version_path","/Софт/Версия.txt");
        data.put("future",new JSONObject().put("keep",42));return data.toString();
    }
    EditText field(ConfigurationForm form,String tag){return (EditText)form.findViewWithTag(tag);}
    @After public void cleanup(){UploadService.state=new UploadService.State(false,"Ожидание","",0);}

    @Test public void openingAndNoopSaveKeepEveryExistingValue()throws Exception{
        AtomicReference<String> saved=new AtomicReference<>();String source=raw();
        ConfigurationForm form=new ConfigurationForm(RuntimeEnvironment.getApplication(),source,s->{},saved::set);
        assertNull(saved.get());form.saveButton.performClick();
        assertEquals(new JSONObject(source).toString(),new JSONObject(saved.get()).toString());
        assertEquals("/Общие/Приписки.txt",field(form,"app.date_suffixes_path").getText().toString());
    }
    @Test public void formChangesPathsRoutesFormatsAndPresets()throws Exception{
        AtomicReference<String> saved=new AtomicReference<>();
        ConfigurationForm form=new ConfigurationForm(RuntimeEnvironment.getApplication(),raw(),s->{},saved::set);
        field(form,"app.date_suffixes_path").setText("/Новые/Приписки.txt");
        field(form,"photo.yadisk_path").setText("/Архив/{date}/Фото");
        field(form,"photo.extensions").setText(".jpg, .png");
        field(form,"date_suffixes").setText("Пасха\nЖатва");
        ((CheckBox)form.findViewWithTag("ask_date_suffix")).setChecked(true);
        form.saveButton.performClick();AppConfig result=AppConfig.parse(saved.get());
        assertEquals("/Новые/Приписки.txt",result.registryPath);assertTrue(result.askSuffix);
        assertEquals(2,result.presets.size());assertEquals("Пасха",result.presets.get(0));
        assertEquals("/Архив/{date}/Фото",result.destinations.get(0).template);
        assertTrue(result.destinations.get(0).extensions.contains(".png"));
        assertEquals(42,new JSONObject(saved.get()).getJSONObject("future").getInt("keep"));
    }
    @Test public void invalidChangesDoNotReachPersistence()throws Exception{
        AtomicReference<String> saved=new AtomicReference<>();
        ConfigurationForm form=new ConfigurationForm(RuntimeEnvironment.getApplication(),raw(),s->{},saved::set);
        field(form,"app.date_suffixes_path").setText("relative.txt");form.saveButton.performClick();
        assertNull(saved.get());assertFalse(form.status.getText().toString().isEmpty());
    }
    @Test public void categoryOperationsKeepExistingIdentifiers()throws Exception{
        ConfigurationForm form=new ConfigurationForm(RuntimeEnvironment.getApplication(),raw(),s->{},s->{});
        form.add(form.document,false);String id=form.document.getJSONArray("options").getJSONObject(2).getString("id");
        form.move(form.document.getJSONArray("options"),2,-1);
        assertEquals(id,form.document.getJSONArray("options").getJSONObject(1).getString("id"));
        assertEquals("photo",form.document.getJSONArray("options").getJSONObject(0).getJSONArray("options").getJSONObject(0).getString("id"));
        form.document.getJSONArray("options").remove(1);AppConfig.parse(form.document.toString());
    }
    static void set(MainActivity activity,String name,Object value)throws Exception{
        Field field=MainActivity.class.getDeclaredField(name);field.setAccessible(true);field.set(activity,value);
    }
    @Test public void savingActivityConfigurationKeepsTokenFoldersAndBackup()throws Exception{
        var controller=Robolectric.buildActivity(MainActivity.class).create();MainActivity activity=controller.get();
        try{
            SharedPreferences prefs=activity.getSharedPreferences("yadisk_private",Context.MODE_PRIVATE);
            String original=raw();prefs.edit().putString("token","preserved-token").putString("folder.photo","content://saved-folder").commit();
            set(activity,"bundledJson",original);set(activity,"configJson",original);set(activity,"installedVersion","1.1.4");
            JSONObject changed=new JSONObject(original);changed.getJSONObject("app").put("date_suffixes_path","/Другие/Приписки.txt");
            activity.saveConfig(changed.toString());
            assertEquals("preserved-token",prefs.getString("token",""));assertEquals("content://saved-folder",prefs.getString("folder.photo",""));
            assertEquals(original,prefs.getString("config_json_backup",""));
            AppConfig saved=AppConfig.parse(prefs.getString("config_json",""));assertEquals("/Другие/Приписки.txt",saved.registryPath);
            assertEquals("1.1.4",saved.version);
        }finally{controller.destroy();}
    }
}
