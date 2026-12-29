package ru.pavel9876543.yadiskuploader;

import android.content.ClipData;
import android.content.ComponentName;
import android.content.Context;
import android.content.ContextWrapper;
import android.content.Intent;
import android.net.Uri;
import org.junit.After;
import org.junit.Test;
import org.junit.runner.RunWith;
import org.robolectric.RobolectricTestRunner;
import org.robolectric.RuntimeEnvironment;
import org.robolectric.annotation.Config;
import java.util.ArrayList;
import java.util.List;
import java.util.Set;
import static org.junit.Assert.*;

@RunWith(RobolectricTestRunner.class)
@Config(sdk=28,manifest=Config.NONE)
public class UriAccessTest {
    final Uri photo1=Uri.parse("content://com.android.providers.media.documents/document/image%3A1000020146");
    final Uri photo2=Uri.parse("content://com.android.providers.media.documents/document/image%3A1000020147");
    Context context(){return RuntimeEnvironment.getApplication();}
    ArrayList<Uri> photos(){return new ArrayList<>(List.of(photo1,photo2));}
    @After public void resetState(){UploadService.state=new UploadService.State(false,"Ожидание","",0);}

    @Test public void individualPhotosReceiveExactReadGrantsOnly(){
        Intent intent=UriAccess.uploadIntent(context(),null,photos(),"/Photos",Set.of(".jpg"));
        assertEquals(0,intent.getFlags()&Intent.FLAG_GRANT_PREFIX_URI_PERMISSION);
        assertEquals(0,intent.getFlags()&Intent.FLAG_GRANT_WRITE_URI_PERMISSION);
        assertEquals(0,intent.getFlags()&Intent.FLAG_GRANT_PERSISTABLE_URI_PERMISSION);
        assertTrue((intent.getFlags()&Intent.FLAG_GRANT_READ_URI_PERMISSION)!=0);
        assertEquals(2,intent.getClipData().getItemCount());
        assertEquals(photo1,intent.getClipData().getItemAt(0).getUri());
        assertEquals(photo2,intent.getClipData().getItemAt(1).getUri());
        assertEquals(photos(),intent.getParcelableArrayListExtra("files"));
    }
    @Test public void systemPickerResultPreservesAllPhotosWithoutDuplicates(){
        Intent picked=new Intent().setData(photo1);
        ClipData clip=ClipData.newRawUri("photos",photo1);clip.addItem(new ClipData.Item(photo2));picked.setClipData(clip);
        assertEquals(photos(),UriAccess.pickedFiles(picked));
    }
    @Test public void treeFolderCanBeForwardedWithoutRequestingBroaderGrants(){
        Uri tree=Uri.parse("content://com.android.externalstorage.documents/tree/primary%3ADCIM");
        Intent intent=UriAccess.uploadIntent(context(),tree,new ArrayList<>(),"/Photos",Set.of(".jpg"));
        assertEquals(tree,intent.getClipData().getItemAt(0).getUri());
        assertEquals(Intent.FLAG_GRANT_READ_URI_PERMISSION,intent.getFlags());
    }
    @Test public void sourceValidationRejectsEmptyOrInvalidPickerResults(){
        assertThrows(IllegalArgumentException.class,()->UriAccess.pickedFiles(new Intent()));
        assertThrows(IllegalArgumentException.class,()->UriAccess.pickedFiles(new Intent().setData(Uri.parse("file:///private/photo.jpg"))));
        assertThrows(IllegalArgumentException.class,()->UriAccess.uploadIntent(context(),null,new ArrayList<>(),"/Photos",Set.of(".jpg")));
        assertThrows(IllegalArgumentException.class,()->UriAccess.uploadIntent(context(),null,photos(),"relative",Set.of(".jpg")));
        assertThrows(IllegalArgumentException.class,()->UriAccess.uploadIntent(context(),photo1,new ArrayList<>(),"/Photos",Set.of(".jpg")));
    }
    @Test public void serviceStartFailureResetsBusyStateAndOffersReselection(){
        Context denied=new ContextWrapper(context()){
            @Override public ComponentName startForegroundService(Intent intent){throw new SecurityException("UID denied access to content URI");}
        };
        assertThrows(SecurityException.class,()->UploadService.start(denied,null,photos(),"/Photos",Set.of(".jpg")));
        assertFalse(UploadService.state.busy);assertTrue(UploadService.state.detail.contains("Выберите источник заново"));
    }
    @Test public void photoUploadStartsWithOnlyTheGrantedAccess(){
        Context granted=new ContextWrapper(context()){
            @Override public ComponentName startForegroundService(Intent intent){
                assertEquals(0,intent.getFlags()&Intent.FLAG_GRANT_PREFIX_URI_PERMISSION);
                assertEquals(2,intent.getClipData().getItemCount());
                return new ComponentName(this,UploadService.class);
            }
        };
        UploadService.start(granted,null,photos(),"/Photos",Set.of(".jpg"));assertTrue(UploadService.state.busy);
    }
    @Test public void temporaryGrantIsNotMistakenForPersistableAccess(){
        assertFalse(UriAccess.persist(context().getContentResolver(),photo1,Intent.FLAG_GRANT_READ_URI_PERMISSION));
        assertTrue(context().getContentResolver().getPersistedUriPermissions().isEmpty());
    }
}
