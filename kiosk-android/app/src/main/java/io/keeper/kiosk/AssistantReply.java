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
    if (!"answered".equals(status)) throw new IOException("알 수 없는 AI 답변 상태입니다.");
    String answer = text(root, "answer").trim();
    String source = text(root, "source");
    if (answer.isEmpty()) throw new IOException("AI 답변 내용이 비어 있습니다.");
    if (!"knowledge".equals(source) && !"llm".equals(source)) {
      throw new IOException("알 수 없는 AI 답변 출처입니다.");
    }
    return new AssistantReply(status, answer, source);
  }

  private static String text(JsonNode root, String name) throws IOException {
    if (root == null || !root.isObject() || !root.has(name) || !root.get(name).isTextual()) {
      throw new IOException("AI 답변 형식이 올바르지 않습니다.");
    }
    return root.get(name).asText();
  }
}
