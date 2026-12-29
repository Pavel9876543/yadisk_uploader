package ru.pavel9876543.yadiskuploader;

import org.junit.Test;
import static org.junit.Assert.*;

public class SignerIdentityTest {
    final byte[][] old={{1}},fresh={{2}};
    @Test public void sameKeyCanUpdate(){assertTrue(SignerIdentity.matches(old,old,null));}
    @Test public void differentKeyCannotUpdate(){assertFalse(SignerIdentity.matches(old,fresh,null));}
    @Test public void missingSignerIsRejected(){assertFalse(SignerIdentity.matches(old,null,null));assertFalse(SignerIdentity.matches(new byte[0][],fresh,null));}
    @Test public void androidVerifiedRotationHistoryIsAccepted(){assertTrue(SignerIdentity.matches(old,fresh,new byte[][]{{1},{2}}));}
    @Test public void multipleSignersMustMatchAsACompleteSet(){
        assertTrue(SignerIdentity.matches(new byte[][]{{1},{2}},new byte[][]{{2},{1}},null));
        assertFalse(SignerIdentity.matches(new byte[][]{{1},{2}},old,new byte[][]{{1},{2}}));
    }
}
