package io.keeper.kiosk;

import static org.junit.Assert.assertEquals;

import org.junit.Test;

public class KioskVoiceTest {
  @Test
  public void remoteVoiceAcceptsOnlyBundledModels() {
    assertEquals("M4", KioskVoice.select("F1", "M4"));
    assertEquals("F1", KioskVoice.select("F1", "unknown"));
    assertEquals("F1", KioskVoice.select("F1", ""));
  }
}
