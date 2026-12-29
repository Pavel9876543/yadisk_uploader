package ru.pavel9876543.yadiskuploader;

import org.junit.Test;
import java.io.FileNotFoundException;
import java.io.IOException;
import java.net.SocketTimeoutException;
import java.net.UnknownHostException;
import javax.net.ssl.SSLHandshakeException;
import static org.junit.Assert.*;

public class UserErrorsTest {
    @Test public void permissionErrorExplainsHowToRestoreAccess(){
        String message=UserErrors.message(new SecurityException("UID 10405 prefix permission content://private/file"));
        assertTrue(message.contains("Выберите источник заново"));assertFalse(message.contains("10405"));assertFalse(message.contains("content://"));
    }
    @Test public void wrappedSourceErrorsRemainActionable(){
        assertTrue(UserErrors.message(new IOException("upload failed",new FileNotFoundException("gone"))).contains("удалён"));
        assertTrue(UserErrors.message(new IOException("failed",new SecurityException("denied"))).contains("Нет доступа"));
    }
    @Test public void connectivityTimeoutAndCertificateErrorsAreDistinct(){
        assertTrue(UserErrors.message(new UnknownHostException()).contains("VPN"));
        assertTrue(UserErrors.message(new SocketTimeoutException()).contains("вовремя"));
        assertTrue(UserErrors.message(new SSLHandshakeException("TLS")).contains("дату и время"));
    }
    @Test public void cleanupErrorsDoNotHidePrimaryFailure(){
        IOException error=new IOException("Недостаточно места");error.addSuppressed(new IOException("Блокировка не снята"));
        String message=UserErrors.message(error);assertTrue(message.contains("Недостаточно места"));assertTrue(message.contains("Блокировка не снята"));
    }
    @Test public void diskApiErrorsRetainTheirSpecificMeaning(){
        assertTrue(UserErrors.message(new DiskClient.DiskError(507,"")).contains("недостаточно места"));
        assertTrue(UserErrors.message(new DiskClient.DiskError(401,"")).contains("неверный токен"));
        assertTrue(UserErrors.message(new DiskClient.Cancelled()).contains("отменена"));
    }
    @Test public void cancellationRetainsLockCleanupWarning(){
        IOException error=new IOException("Connection closed");error.addSuppressed(new IOException("Не снята блокировка /Shared/dates.txt.lock"));
        String message=UserErrors.message(error,true);assertTrue(message.contains("отменена"));assertTrue(message.contains("dates.txt.lock"));
    }

}
