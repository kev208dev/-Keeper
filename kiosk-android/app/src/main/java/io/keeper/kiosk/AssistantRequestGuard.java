package io.keeper.kiosk;

/** Owns assistant callbacks so navigation and duplicate taps cannot replace a newer page. */
final class AssistantRequestGuard {
  static final class Token {
    private final long page;
    private final long request;

    private Token(long page, long request) {
      this.page = page;
      this.request = request;
    }
  }

  private long page;
  private long nextRequest;
  private Token active;

  long openPage() {
    page += 1;
    active = null;
    return page;
  }

  long currentPage() {
    return page;
  }

  boolean isCurrentPage(long expected) {
    return page == expected;
  }

  Token begin() {
    if (active != null) return null;
    active = new Token(page, ++nextRequest);
    return active;
  }

  boolean finish(Token token) {
    if (token == null
        || active != token
        || token.page != page
        || token.request != active.request) return false;
    active = null;
    return true;
  }
}
