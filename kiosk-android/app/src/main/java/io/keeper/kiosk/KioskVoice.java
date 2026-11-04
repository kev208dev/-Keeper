package io.keeper.kiosk;

import java.util.Set;

final class KioskVoice {
  private static final Set<String> BUNDLED =
      Set.of("F1", "F2", "F3", "F4", "F5", "M1", "M2", "M3", "M4", "M5");

  private KioskVoice() {}

  static String select(String current, String remote) {
    return BUNDLED.contains(remote) ? remote : current;
  }
}
