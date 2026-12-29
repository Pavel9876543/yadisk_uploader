package ru.pavel9876543.yadiskuploader;

import java.io.FileNotFoundException;
import java.net.ConnectException;
import java.net.SocketException;
import java.net.SocketTimeoutException;
import java.net.UnknownHostException;
import java.util.Collections;
import java.util.IdentityHashMap;
import java.util.Set;
import javax.net.ssl.SSLException;

final class UserErrors {
    static String message(Throwable error){
        String detail=describe(error);
        if(error.getMessage()!=null&&error.getMessage().startsWith("Видео не завершено.")&&!detail.equals(error.getMessage()))
            detail=error.getMessage()+"\n"+detail;
        // A cleanup error must not hide the original failure, or be silently discarded.
        for(Throwable suppressed:error.getSuppressed())if(suppressed.getMessage()!=null)
            detail+="\n"+suppressed.getMessage();
        return detail.length()>2500?detail.substring(0,2500)+"…":detail;
    }
    static String message(Throwable error,boolean cancelled){
        if(!cancelled)return message(error);
        DiskClient.Cancelled cancellation=new DiskClient.Cancelled();
        for(Throwable suppressed:error.getSuppressed())cancellation.addSuppressed(suppressed);
        return message(cancellation);
    }
    private static String describe(Throwable error){
        Set<Throwable> seen=Collections.newSetFromMap(new IdentityHashMap<>());
        for(Throwable cause=error;cause!=null&&seen.add(cause);cause=cause.getCause()){
            if(cause instanceof DiskClient.Cancelled||cause instanceof InterruptedException)
                return "Операция отменена. Уже завершённые файлы сохранены.";
            if(cause instanceof SecurityException)
                return "Нет доступа к выбранному файлу или папке. Выберите источник заново через «Файлы…» или «Папка…» и повторите загрузку.";
            if(cause instanceof FileNotFoundException)
                return "Исходный файл недоступен: он удалён, перемещён или ещё не скачан облачным провайдером. Выберите доступный файл заново.";
            if(cause instanceof UnknownHostException||cause instanceof ConnectException)
                return "Не удалось подключиться к Яндекс.Диску. Проверьте интернет и VPN, затем повторите операцию.";
            if(cause instanceof SocketTimeoutException)
                return "Яндекс.Диск или источник файла не ответил вовремя. Проверьте соединение и повторите операцию.";
            if(cause instanceof SSLException)
                return "Не удалось установить защищённое соединение. Проверьте дату и время устройства, интернет и настройки VPN.";
            if(cause instanceof SocketException)
                return "Соединение прервано. Проверьте интернет и повторите операцию.";
        }
        String text=error.getMessage();
        if(text==null||text.trim().isEmpty())return "Не удалось выполнить операцию ("+error.getClass().getSimpleName()+"). Повторите попытку.";
        return text;
    }
}
