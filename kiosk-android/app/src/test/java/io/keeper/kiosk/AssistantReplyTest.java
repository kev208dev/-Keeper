package io.keeper.kiosk;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertTrue;
import static org.junit.Assert.fail;

import java.io.IOException;
import org.junit.Test;

public class AssistantReplyTest {
  @Test
  public void parsesKnowledgeAnswer() throws Exception {
    AssistantReply reply =
        AssistantReply.parse(
            "{\"status\":\"answered\",\"answer\":\"매일 24시간입니다.\",\"source\":\"knowledge\"}");

    assertTrue(reply.isAnswered());
    assertEquals("매일 24시간입니다.", reply.answer);
    assertEquals("knowledge", reply.source);
  }

  @Test
  public void parsesOwnerFallback() throws Exception {
    AssistantReply reply = AssistantReply.parse("{\"status\":\"needs_owner\"}");

    assertFalse(reply.isAnswered());
    assertEquals("needs_owner", reply.status);
  }

  @Test
  public void parsesLlmAnswer() throws Exception {
    AssistantReply reply =
        AssistantReply.parse(
            "{\"status\":\"answered\",\"answer\":\"카드 결제가 가능합니다.\",\"source\":\"llm\"}");

    assertTrue(reply.isAnswered());
    assertEquals("llm", reply.source);
  }

  @Test
  public void rejectsMalformedPayloads() throws Exception {
    String[] malformed = {
      "{}",
      "{\"status\":\"answered\",\"answer\":\"\",\"source\":\"knowledge\"}",
      "{\"status\":\"answered\",\"answer\":\"답변\",\"source\":\"internet\"}",
      "{\"status\":\"unknown\"}"
    };

    for (String payload : malformed) {
      try {
        AssistantReply.parse(payload);
        fail("Expected malformed payload to be rejected: " + payload);
      } catch (IOException expected) {
        // Expected.
      }
    }
  }
}
