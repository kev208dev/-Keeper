package io.keeper.kiosk;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.net.URLEncoder;
import java.nio.charset.StandardCharsets;
import java.time.Instant;
import java.util.ArrayList;
import java.util.List;
import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

public final class KeeperApiClient {
  private final String baseUrl;
  private final String deviceKey;
  private final String deviceId;

  public KeeperApiClient(String baseUrl, String deviceKey, String deviceId) {
    this.baseUrl = normalizeBaseUrl(baseUrl);
    this.deviceKey = deviceKey == null ? "" : deviceKey.trim();
    this.deviceId = deviceId;
  }

  public void sendDemoPayment(String eventId) throws IOException {
    if (baseUrl.isEmpty()) throw new IOException("Set the server address.");
    URL server = new URL(baseUrl);
    if (!server.getProtocol().equals("http") || server.getHost().isEmpty()) {
      throw new IOException("The local payment demo requires an HTTP server address.");
    }
    try {
      JSONObject body = new JSONObject()
          .put("eventId", eventId)
          .put("occurredAt", Instant.now().toString());
      exchange(new URL("http", server.getHost(), 18766, "/payments"), body);
    } catch (JSONException error) {
      throw new IOException("Could not create the demo payment event.", error);
    }
  }

  public void heartbeat() throws IOException {
    request("/ingest/heartbeat", new JSONObject());
  }

  public String sendInquiry(PendingInquiry inquiry) throws IOException {
    try {
      JSONObject body =
          new JSONObject()
              .put("eventId", inquiry.eventId)
              .put("type", "inquiry.created")
              .put("occurredAt", inquiry.occurredAt)
              .put("title", inquiry.category)
              .put("note", inquiry.message)
              .put("transcript", new JSONArray().put("Customer: " + inquiry.message))
              .put("status", "forwarded")
              .put("deviceId", deviceId);
      return request("/ingest/events", body).optString("status", "accepted");
    } catch (JSONException error) {
      throw new IOException("Could not create the inquiry.", error);
    }
  }

  public List<ReplyMessage> pullReplies() throws IOException {
    JSONArray received = requestArray("/ingest/replies/pull", new JSONObject());
    List<ReplyMessage> replies = new ArrayList<>();
    for (int index = 0; index < received.length(); index++) {
      JSONObject item = received.optJSONObject(index);
      if (item == null) continue;
      replies.add(
          new ReplyMessage(
              item.optString("id"),
              item.optString("inquiryId"),
              item.optString("body"),
              item.optString("sentAt")));
    }
    return replies;
  }

  public String pullVoice() throws IOException {
    return request("/ingest/settings", new JSONObject()).optString("voice", "");
  }

  public AssistantReply askAssistant(String question) throws IOException {
    try {
      return AssistantReply.parse(
          exchange("/ingest/assistant/answer", new JSONObject().put("question", question)));
    } catch (JSONException error) {
      throw new IOException("Could not create the question.", error);
    }
  }

  public void acknowledgeReply(String replyId) throws IOException {
    String encoded = URLEncoder.encode(replyId, StandardCharsets.UTF_8.name()).replace("+", "%20");
    request("/ingest/replies/" + encoded + "/delivered", new JSONObject());
  }

  private JSONObject request(String path, JSONObject body) throws IOException {
    String response = exchange(path, body);
    if (response.isEmpty()) return new JSONObject();
    try {
      return new JSONObject(response);
    } catch (JSONException error) {
      throw new IOException("The server response was invalid.", error);
    }
  }

  private JSONArray requestArray(String path, JSONObject body) throws IOException {
    String response = exchange(path, body);
    try {
      return new JSONArray(response);
    } catch (JSONException error) {
      throw new IOException("The server response was invalid.", error);
    }
  }

  private String exchange(String path, JSONObject body) throws IOException {
    if (baseUrl.isEmpty()) throw new IOException("Set the server address.");
    return exchange(new URL(baseUrl + path), body);
  }

  private String exchange(URL url, JSONObject body) throws IOException {
    if (deviceKey.isEmpty()) throw new IOException("Set the device key.");
    HttpURLConnection connection = (HttpURLConnection) url.openConnection();
    connection.setInstanceFollowRedirects(false);
    try {
      connection.setConnectTimeout(5_000);
      connection.setReadTimeout(15_000);
      connection.setRequestMethod("POST");
      connection.setDoOutput(true);
      connection.setRequestProperty("Content-Type", "application/json; charset=utf-8");
      connection.setRequestProperty("Accept", "application/json");
      connection.setRequestProperty("X-Device-Key", deviceKey);
      connection.setRequestProperty("X-Device-Id", deviceId);
      byte[] encoded = body.toString().getBytes(StandardCharsets.UTF_8);
      connection.setFixedLengthStreamingMode(encoded.length);
      try (OutputStream output = connection.getOutputStream()) {
        output.write(encoded);
      }
      int status = connection.getResponseCode();
      String response = read(status >= 400 ? connection.getErrorStream() : connection.getInputStream());
      if (status < 200 || status >= 300) {
        String detail = response;
        try {
          detail = new JSONObject(response).optString("detail", response);
        } catch (JSONException ignored) {
          // Plain-text and empty error bodies remain useful as-is.
        }
        throw new IOException(
            detail.isEmpty() ? "Server request failed (" + status + ")" : detail + " (" + status + ")");
      }
      return response;
    } finally {
      connection.disconnect();
    }
  }

  private String read(InputStream input) throws IOException {
    if (input == null) return "";
    try (InputStream source = input; ByteArrayOutputStream output = new ByteArrayOutputStream()) {
      byte[] buffer = new byte[8192];
      int count;
      while ((count = source.read(buffer)) != -1) output.write(buffer, 0, count);
      return output.toString(StandardCharsets.UTF_8.name());
    }
  }

  private static String normalizeBaseUrl(String value) {
    String result = value == null ? "" : value.trim();
    while (result.endsWith("/")) result = result.substring(0, result.length() - 1);
    return result;
  }
}
