package ru.pavel9876543.yadiskuploader;

import java.util.Arrays;

/** Compare signing certificates already verified and returned by Android's package manager. */
final class SignerIdentity {
    static boolean matches(byte[][] installed,byte[][] incoming,byte[][] history){
        if(installed==null||incoming==null||installed.length==0||incoming.length==0)return false;
        if(installed.length==1&&incoming.length==1){
            if(Arrays.equals(installed[0],incoming[0]))return true;
            if(history!=null)for(byte[] certificate:history)if(Arrays.equals(installed[0],certificate))return true;
            return false;
        }
        if(installed.length!=incoming.length)return false;
        boolean[] used=new boolean[incoming.length];
        for(byte[] certificate:installed){
            boolean found=false;
            for(int i=0;i<incoming.length;i++)if(!used[i]&&Arrays.equals(certificate,incoming[i])){used[i]=true;found=true;break;}
            if(!found)return false;
        }
        return true;
    }
}
