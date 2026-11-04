package io.keeper.kiosk;

import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertNotNull;
import static org.junit.Assert.assertNull;
import static org.junit.Assert.assertTrue;

import org.junit.Test;

public class AssistantRequestGuardTest {
  @Test
  public void rejectsDuplicateSubmissionUntilCurrentRequestFinishes() {
    AssistantRequestGuard guard = new AssistantRequestGuard();
    guard.openPage();

    AssistantRequestGuard.Token first = guard.begin();

    assertNotNull(first);
    assertNull(guard.begin());
    assertTrue(guard.finish(first));
    assertNotNull(guard.begin());
  }

  @Test
  public void navigationInvalidatesNetworkAndSpeechCallbacks() {
    AssistantRequestGuard guard = new AssistantRequestGuard();
    long assistantPage = guard.openPage();
    AssistantRequestGuard.Token request = guard.begin();
    guard.openPage();

    assertFalse(guard.finish(request));
    assertFalse(guard.isCurrentPage(assistantPage));
  }
}
