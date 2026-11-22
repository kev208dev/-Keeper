package io.keeper.kiosk;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.io.IOException;

public final class AssistantReply {
  private static final ObjectMapper JSON = new ObjectMapper();

  public final String status;
  public final String answer;
  public final String source;

  private AssistantReply(String status, String answer, String source) {
    this.status = status;
    this.answer = answer;
    this.source = source;
  }

  public boolean isAnswered() {
    return "answered".equals(status);
  }

  public static AssistantReply parse(String payload) throws IOException {
    JsonNode root = JSON.readTree(payload);
    String status = text(root, "status");
    if ("needs_owner".equals(status)) return new AssistantReply(status, "", "");
    if (!"answered".equals(status)) throw new IOException("Unknown AI reply status.");
    String answer = text(root, "answer").trim();
    String source = text(root, "source");
    if (answer.isEmpty()) throw new IOException("The AI reply was empty.");
    if (!"knowledge".equals(source) && !"llm".equals(source)) {
      throw new IOException("Unknown AI reply source.");
    }
    return new AssistantReply(status, answer, source);
  }

  private static String text(JsonNode root, String name) throws IOException {
    if (root == null || !root.isObject() || !root.has(name) || !root.get(name).isTextual()) {
      throw new IOException("The AI reply format is invalid.");
    }
    return root.get(name).asText();
  }
}
