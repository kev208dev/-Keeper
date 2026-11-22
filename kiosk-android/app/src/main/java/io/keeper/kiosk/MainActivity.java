package io.keeper.kiosk;

import android.Manifest;
import android.app.Activity;
import android.app.AlertDialog;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.content.res.ColorStateList;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.text.InputType;
import android.view.Gravity;
import android.view.View;
import android.view.WindowManager;
import android.widget.ArrayAdapter;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ImageView;
import android.widget.ScrollView;
import android.widget.SeekBar;
import android.widget.Spinner;
import android.widget.TextView;
import android.speech.RecognitionListener;
import android.speech.RecognizerIntent;
import android.speech.SpeechRecognizer;
import io.keeper.tts.KeeperTtsEngine;
import java.io.File;
import java.io.IOException;
import java.time.OffsetDateTime;
import java.util.List;
import java.util.Locale;
import java.util.Set;
import java.util.UUID;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

public final class MainActivity extends Activity {
  private static final int INK = Color.rgb(28, 43, 36);
  private static final int GREEN = Color.rgb(31, 111, 79);
  private static final int PALE = Color.rgb(244, 247, 242);
  private static final int NAVY = Color.rgb(23, 34, 59);
  private static final int MUTED = Color.rgb(117, 132, 124);
  private static final int PALE_GREEN = Color.rgb(234, 246, 239);
  private static final int BORDER = Color.rgb(222, 232, 225);
  private static final long POLL_MS = 5_000;
  private static final int MICROPHONE_PERMISSION_REQUEST = 901;

  private final ExecutorService network = Executors.newSingleThreadExecutor();
  private final Handler main = new Handler(Looper.getMainLooper());
  private final AssistantRequestGuard assistantRequests = new AssistantRequestGuard();
  private KioskPreferences preferences;
  private KioskSession session;
  private KeeperTtsEngine tts;
  private boolean destroyed;
  private boolean ttsReady;
  private String ttsState = "Preparing offline voice model";
  private TextView connectionView;
  private TextView waitingView;
  private SpeechRecognizer speechRecognizer;
  private EditText speechQuestion;
  private TextView speechState;
  private Button speechSubmit;
  private long speechPage;
  private final Runnable poll = this::pollReplies;

  @Override
  public void onCreate(Bundle state) {
    super.onCreate(state);
    getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
    preferences = new KioskPreferences(this);
    session = new KioskSession(preferences, () -> "inquiry-" + UUID.randomUUID());
    tts = KeeperTtsEngine.get(this);
    enterImmersiveMode();
    initializeTts();
    if (session.pendingInquiry() == null) showHome();
    else showWaiting(session.pendingInquiry(), "Checking delivery status.");
    main.post(poll);
  }

  @Override
  public void onWindowFocusChanged(boolean hasFocus) {
    super.onWindowFocusChanged(hasFocus);
    if (hasFocus) enterImmersiveMode();
  }

  @Override
  protected void onDestroy() {
    destroyed = true;
    main.removeCallbacksAndMessages(null);
    tts.stop();
    if (speechRecognizer != null) speechRecognizer.destroy();
    network.shutdownNow();
    super.onDestroy();
  }

  private void enterImmersiveMode() {
    getWindow()
        .getDecorView()
        .setSystemUiVisibility(
            View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY
                | View.SYSTEM_UI_FLAG_FULLSCREEN
                | View.SYSTEM_UI_FLAG_HIDE_NAVIGATION
                | View.SYSTEM_UI_FLAG_LAYOUT_FULLSCREEN
                | View.SYSTEM_UI_FLAG_LAYOUT_HIDE_NAVIGATION
                | View.SYSTEM_UI_FLAG_LAYOUT_STABLE);
  }

  private void initializeTts() {
    tts.initialize(
        new KeeperTtsEngine.Listener() {
          @Override
          public void onReady() {
            ttsReady = true;
            ttsState = "Offline voice guidance ready";
          }

          @Override
          public void onState(String message) {
            ttsState = message;
          }

          @Override
          public void onError(String message, Throwable error) {
            ttsReady = false;
            ttsState = message;
          }
        });
  }

  private void showHome() {
    assistantRequests.openPage();
    connectionView = null;
    android.webkit.WebView web = new android.webkit.WebView(this);
    web.setBackgroundColor(Color.rgb(248, 250, 253));
    web.getSettings().setJavaScriptEnabled(true);
    web.getSettings().setAllowFileAccess(true);
    web.getSettings().setAllowContentAccess(false);
    web.getSettings().setAllowFileAccessFromFileURLs(false);
    web.getSettings().setAllowUniversalAccessFromFileURLs(false);
    web.setWebViewClient(new android.webkit.WebViewClient() {
      @Override
      public boolean shouldOverrideUrlLoading(android.webkit.WebView view,
          android.webkit.WebResourceRequest request) {
        return true;
      }
    });
    web.addJavascriptInterface(new Object() {
      @android.webkit.JavascriptInterface
      public void pay(String eventId) {
        if (eventId == null || !eventId.matches("demo-payment-[a-f0-9]{32}")) return;
        network.execute(() -> {
          boolean sent = false;
          try {
            client().sendDemoPayment(eventId);
            sent = true;
          } catch (IOException ignored) {
            // The kiosk keeps the cart and event ID for a retry.
          }
          boolean accepted = sent;
          ui(() -> web.evaluateJavascript("finishCheckout(" + accepted + ")", null));
        });
      }

      @android.webkit.JavascriptInterface
      public void open(String action) {
        ui(() -> {
          switch (action) {
            case "assistant":
            case "location": showAssistant(); break;
            case "inquiry": showInquiry(); break;
            case "voice": showVoiceGuide(); break;
            case "settings": showSettings(); break;
            default: break;
          }
        });
      }
    }, "Keeper");
    setContentView(web);
    web.loadUrl("file:///android_asset/kiosk/index.html");
    enterImmersiveMode();
  }


  private void showAssistant() {
    LinearLayout box = page();
    addHeader(box, "AI Store Assistant", this::showHome);
    box.addView(text("Speak or type a question", 24));
    gap(box, 18);
    EditText question = new EditText(this);
    question.setTextSize(20);
    question.setTextColor(INK);
    question.setHint("Example: What are the opening hours?");
    question.setGravity(Gravity.TOP);
    question.setMinLines(3);
    question.setMaxLines(5);
    question.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_MULTI_LINE);
    box.addView(question, wide(130));
    gap(box, 14);
    TextView state = text("Answers come from saved store information.", 16);
    state.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
    box.addView(state);
    gap(box, 14);
    Button voice = secondaryButton("Ask by Voice");
    voice.setOnClickListener(view -> requestSpeech(question, state));
    box.addView(voice, wide(60));
    gap(box, 12);
    Button ask = primaryButton("Send Question");
    ask.setOnClickListener(view -> submitAssistantQuestion(question, state, ask));
    box.addView(ask, wide(68));
    speechQuestion = question;
    speechState = state;
    speechSubmit = ask;
    setPage(box);
  }

  private void submitAssistantQuestion(EditText question, TextView state, Button submit) {
    String value = question.getText().toString().trim();
    if (value.isEmpty()) {
      question.setError("Enter a question.");
      return;
    }
    if (value.length() > 500) {
      question.setError("Use up to 500 characters.");
      return;
    }
    AssistantRequestGuard.Token request = assistantRequests.begin();
    if (request == null) return;
    question.setEnabled(false);
    submit.setEnabled(false);
    state.setText("Looking for an answer...");
    network.execute(
        () -> {
          try {
            AssistantReply reply = client().askAssistant(value);
            ui(
                () -> {
                  if (!assistantRequests.finish(request)) return;
                  if (reply.isAnswered()) showAssistantAnswer(value, reply);
                  else forwardAssistantQuestion(value);
                });
          } catch (IOException error) {
            ui(
                () -> {
                  if (!assistantRequests.finish(request)) return;
                  forwardAssistantQuestion(value);
                });
          }
        });
  }

  private void forwardAssistantQuestion(String question) {
    PendingInquiry inquiry;
    synchronized (session) {
      inquiry =
          session.beginOrResume(
              "Store Assistance Request", question, OffsetDateTime.now().toString());
    }
    showWaiting(inquiry, "The question needs the store owner. Forwarding it now.");
    sendInquiry(inquiry);
  }

  private void showAssistantAnswer(String question, AssistantReply reply) {
    LinearLayout box = page();
    addHeader(box, "AI Answer", this::showHome);
    box.addView(text("Question", 15));
    gap(box, 6);
    box.addView(text(question, 19));
    gap(box, 20);
    TextView answer = text(reply.answer, 27);
    answer.setPadding(dp(24), dp(24), dp(24), dp(24));
    answer.setBackgroundColor(Color.WHITE);
    answer.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_ASSERTIVE);
    box.addView(answer, wide(-2));
    gap(box, 16);
    TextView state = text(ttsState, 15);
    box.addView(state);
    gap(box, 12);
    Button replay = primaryButton("Replay");
    replay.setEnabled(ttsReady);
    replay.setOnClickListener(view -> speak(reply.answer, state));
    box.addView(replay, wide(64));
    gap(box, 12);
    Button stop = secondaryButton("Stop Audio");
    stop.setOnClickListener(
        view -> {
          tts.stop();
          state.setText("Audio stopped.");
        });
    box.addView(stop, wide(58));
    gap(box, 12);
    Button another = secondaryButton("Ask Another Question");
    another.setOnClickListener(view -> showAssistant());
    box.addView(another, wide(58));
    setPage(box);
    speak(reply.answer, state);
  }

  private void requestSpeech(EditText question, TextView state) {
    speechQuestion = question;
    speechState = state;
    speechPage = assistantRequests.currentPage();
    if (!SpeechRecognizer.isRecognitionAvailable(this)) {
      state.setText("Voice recognition is unavailable. Type your question.");
      return;
    }
    if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
      state.setText("Allow microphone access to ask by voice.");
      requestPermissions(new String[] {Manifest.permission.RECORD_AUDIO}, MICROPHONE_PERMISSION_REQUEST);
      return;
    }
    beginSpeechRecognition();
  }

  @Override
  public void onRequestPermissionsResult(int requestCode, String[] permissions, int[] grantResults) {
    super.onRequestPermissionsResult(requestCode, permissions, grantResults);
    if (requestCode != MICROPHONE_PERMISSION_REQUEST || speechState == null) return;
    if (grantResults.length > 0 && grantResults[0] == PackageManager.PERMISSION_GRANTED) {
      beginSpeechRecognition();
    } else {
      speechState.setText("Microphone access is unavailable. Type your question.");
    }
  }

  private void beginSpeechRecognition() {
    if (speechQuestion == null || speechState == null) return;
    if (speechRecognizer == null) {
      speechRecognizer = SpeechRecognizer.createSpeechRecognizer(this);
      speechRecognizer.setRecognitionListener(speechListener());
    }
    Intent intent = new Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH);
    intent.putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM);
    intent.putExtra(RecognizerIntent.EXTRA_LANGUAGE, "en-US");
    intent.putExtra(RecognizerIntent.EXTRA_MAX_RESULTS, 1);
    speechState.setText("Listening. Say your question.");
    speechRecognizer.startListening(intent);
  }

  private RecognitionListener speechListener() {
    return new RecognitionListener() {
      @Override public void onReadyForSpeech(Bundle params) { if (speechState != null) speechState.setText("Speak Now"); }
      @Override public void onBeginningOfSpeech() { if (speechState != null) speechState.setText("Listening to your question..."); }
      @Override public void onRmsChanged(float rmsdB) {}
      @Override public void onBufferReceived(byte[] buffer) {}
      @Override public void onEndOfSpeech() { if (speechState != null) speechState.setText("Processing your question..."); }
      @Override public void onError(int error) { if (speechState != null) speechState.setText("Voice recognition failed. Try again or type your question."); }
      @Override public void onPartialResults(Bundle partialResults) {}
      @Override public void onEvent(int eventType, Bundle params) {}

      @Override
      public void onResults(Bundle results) {
        if (speechQuestion == null
            || speechState == null
            || speechSubmit == null
            || !assistantRequests.isCurrentPage(speechPage)) return;
        List<String> matches = results.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION);
        if (matches == null || matches.isEmpty() || matches.get(0).trim().isEmpty()) {
          speechState.setText("Voice recognition failed. Type your question.");
          return;
        }
        speechQuestion.setText(matches.get(0));
        submitAssistantQuestion(speechQuestion, speechState, speechSubmit);
      }
    };
  }

  private void showInquiry() {
    LinearLayout box = page();
    addHeader(box, "Get Help", this::showHome);
    box.addView(text("Inquiry Type", 16));
    Spinner categories = new Spinner(this);
    String[] labels = {"Payment Issue", "Access Issue", "Product Question", "Other Help"};
    categories.setAdapter(new ArrayAdapter<>(this, android.R.layout.simple_spinner_dropdown_item, labels));
    box.addView(categories, wide(58));
    gap(box, 18);
    box.addView(text("Briefly describe the issue", 16));
    EditText message = new EditText(this);
    message.setTextSize(20);
    message.setTextColor(INK);
    message.setHint("Example: I paid, but the door is locked.");
    message.setGravity(Gravity.TOP);
    message.setMinLines(4);
    message.setMaxLines(6);
    message.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_MULTI_LINE);
    box.addView(message, wide(150));
    gap(box, 20);
    Button send = primaryButton("Send to Store Owner");
    send.setOnClickListener(
        view -> {
          String body = message.getText().toString().trim();
          if (body.isEmpty()) {
            message.setError("Describe the issue.");
            return;
          }
          PendingInquiry inquiry;
          synchronized (session) {
            inquiry =
                session.beginOrResume(
                    labels[categories.getSelectedItemPosition()], body, OffsetDateTime.now().toString());
          }
          showWaiting(inquiry, "Sending your inquiry...");
          sendInquiry(inquiry);
        });
    box.addView(send, wide(68));
    setPage(box);
  }

  private void showWaiting(PendingInquiry inquiry, String state) {
    LinearLayout box = page();
    addHeader(box, "Inquiry Received", this::showHome);
    box.addView(text("Your inquiry was sent to the owner.", 28));
    gap(box, 16);
    box.addView(text(inquiry.category, 17));
    gap(box, 8);
    TextView message = text(inquiry.message, 22);
    message.setPadding(dp(20), dp(20), dp(20), dp(20));
    message.setBackgroundColor(Color.WHITE);
    box.addView(message, wide(-2));
    gap(box, 24);
    waitingView = text(state, 17);
    waitingView.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_ASSERTIVE);
    box.addView(waitingView);
    gap(box, 18);
    Button retry = secondaryButton("Try Sending Again");
    retry.setOnClickListener(
        view -> {
          waitingView.setText("Retrying the original inquiry...");
          sendInquiry(inquiry);
        });
    box.addView(retry, wide(60));
    setPage(box);
  }

  private void sendInquiry(PendingInquiry inquiry) {
    network.execute(
        () -> {
          try {
            String result = client().sendInquiry(inquiry);
            ui(
                () -> {
                  if (waitingView != null) {
                    waitingView.setText(
                        "duplicate".equals(result)
                            ? "Your inquiry was already received. Waiting for a reply."
                            : "Inquiry received. Waiting for the owner to reply.");
                  }
                });
          } catch (IOException error) {
            ui(() -> updateWaiting("Send failed. Check your settings and try again.\n" + error.getMessage()));
          }
        });
  }

  private void showReply(ReplyMessage reply) {
    LinearLayout box = page();
    box.addView(text("New Reply from the Store Owner", 30));
    gap(box, 20);
    TextView body = text(reply.body, 26);
    body.setPadding(dp(24), dp(24), dp(24), dp(24));
    body.setBackgroundColor(Color.WHITE);
    body.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_ASSERTIVE);
    box.addView(body, wide(-2));
    gap(box, 10);
    box.addView(text(formatTime(reply.sentAt), 14));
    gap(box, 24);
    TextView speech = text(ttsState, 15);
    box.addView(speech);
    gap(box, 12);
    Button listen = primaryButton("Listen to Reply");
    listen.setEnabled(ttsReady);
    listen.setOnClickListener(view -> speak(reply.body, speech));
    box.addView(listen, wide(64));
    gap(box, 12);
    Button home = secondaryButton("Return to Start");
    home.setOnClickListener(view -> showHome());
    box.addView(home, wide(60));
    setPage(box);

    // setContentView 뒤의 UI 프레임에서만 delivered ACK를 큐에 넣는다.
    getWindow()
        .getDecorView()
        .post(
            () -> {
              synchronized (session) {
                session.onReplyRendered(reply.id);
              }
              acknowledge(reply.id);
            });
  }

  private void showVoiceGuide() {
    LinearLayout box = page();
    addHeader(box, "Voice Guidance", this::showHome);
    TextView sentence =
        text(
            "Welcome. This is the Keeper store assistant. Tap Get Help if you need assistance.",
            25);
    sentence.setPadding(dp(20), dp(20), dp(20), dp(20));
    sentence.setBackgroundColor(Color.WHITE);
    box.addView(sentence, wide(-2));
    gap(box, 20);
    TextView state = text(ttsState, 16);
    state.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
    box.addView(state);
    gap(box, 18);
    Button play = primaryButton("Play Guide");
    play.setEnabled(ttsReady);
    play.setOnClickListener(view -> speak(sentence.getText().toString(), state));
    box.addView(play, wide(64));
    gap(box, 12);
    Button replay = secondaryButton("Replay");
    replay.setEnabled(ttsReady);
    replay.setOnClickListener(view -> tts.replay(preferences.volume(), ttsListener(state)));
    box.addView(replay, wide(58));
    gap(box, 12);
    Button stop = secondaryButton("Stop Playback");
    stop.setOnClickListener(
        view -> {
          tts.stop();
          state.setText("Audio stopped.");
        });
    box.addView(stop, wide(58));
    setPage(box);
  }

  private void speak(String sentence, TextView state) {
    if (!ttsReady) {
      state.setText(ttsState);
      return;
    }
    tts.speak(
        sentence,
        preferences.voice(),
        preferences.speed(),
        preferences.volume(),
        ttsListener(state));
  }

  private KeeperTtsEngine.Listener ttsListener(TextView state) {
    return new KeeperTtsEngine.Listener() {
      @Override
      public void onState(String message) {
        ttsState = message;
        state.setText(message);
      }

      @Override
      public void onComplete(File audio) {
        state.setText("Audio ready. Starting playback.");
      }

      @Override
      public void onError(String message, Throwable error) {
        ttsState = message;
        state.setText(message + " " + String.valueOf(error.getMessage()));
      }
    };
  }

  private void showSettings() {
    LinearLayout box = page();
    addHeader(box, "Developer Settings", this::showHome);
    box.addView(text("Server Address", 15));
    EditText server = input(preferences.serverUrl(), "Example: http://192.168.0.10:8000");
    server.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
    box.addView(server, wide(56));
    gap(box, 14);
    box.addView(text("Device Key", 15));
    EditText key = input(preferences.deviceKey(), "Device key issued by the Owner App");
    key.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_PASSWORD);
    box.addView(key, wide(56));
    gap(box, 18);
    TextView testState = text("Device ID: " + preferences.deviceId(), 13);
    testState.setTextIsSelectable(true);
    box.addView(testState);
    gap(box, 12);
    Button test = secondaryButton("Test Connection");
    test.setOnClickListener(
        view -> {
          testState.setText("Checking server connection...");
          network.execute(
              () -> {
                try {
                  new KeeperApiClient(
                          server.getText().toString(), key.getText().toString(), preferences.deviceId())
                      .heartbeat();
                  ui(() -> testState.setText("Connected · Device ID: " + preferences.deviceId()));
                } catch (IOException error) {
                  ui(() -> testState.setText("Connection failed · " + error.getMessage()));
                }
              });
        });
    box.addView(test, wide(58));
    gap(box, 22);
    box.addView(text("Voice", 15));
    Spinner voice = new Spinner(this);
    String[] voices = {"F1", "F2", "F3", "F4", "F5", "M1", "M2", "M3", "M4", "M5"};
    voice.setAdapter(new ArrayAdapter<>(this, android.R.layout.simple_spinner_dropdown_item, voices));
    for (int index = 0; index < voices.length; index++) {
      if (voices[index].equals(preferences.voice())) voice.setSelection(index);
    }
    box.addView(voice, wide(54));
    gap(box, 12);
    TextView speedLabel = text(String.format(Locale.US, "Speech speed %.1fx", preferences.speed()), 15);
    box.addView(speedLabel);
    SeekBar speed = new SeekBar(this);
    speed.setMax(4);
    speed.setProgress(Math.round((preferences.speed() - 0.8f) * 5));
    speed.setOnSeekBarChangeListener(seekListener(value -> speedLabel.setText(String.format(Locale.US, "Speech speed %.1fx", 0.8f + value * 0.2f))));
    box.addView(speed, wide(50));
    TextView volumeLabel = text("Volume " + Math.round(preferences.volume() * 100) + "%", 15);
    box.addView(volumeLabel);
    SeekBar volume = new SeekBar(this);
    volume.setMax(10);
    volume.setProgress(Math.round(preferences.volume() * 10));
    volume.setOnSeekBarChangeListener(seekListener(value -> volumeLabel.setText("Volume " + value * 10 + "%")));
    box.addView(volume, wide(50));
    gap(box, 18);
    Button save = primaryButton("Save Settings");
    save.setOnClickListener(
        view -> {
          preferences.saveConnection(server.getText().toString(), key.getText().toString());
          preferences.saveVoice(
              voices[voice.getSelectedItemPosition()], 0.8f + speed.getProgress() * 0.2f, volume.getProgress() / 10f);
          showHome();
        });
    box.addView(save, wide(64));
    gap(box, 22);
    box.addView(text("App version 1.0.0-demo · Android 8.0 or later\n" + ttsState, 13));
    setPage(box);
  }

  private SeekBar.OnSeekBarChangeListener seekListener(IntConsumer changed) {
    return new SeekBar.OnSeekBarChangeListener() {
      @Override
      public void onProgressChanged(SeekBar seekBar, int progress, boolean fromUser) {
        changed.accept(progress);
      }

      @Override
      public void onStartTrackingTouch(SeekBar seekBar) {}

      @Override
      public void onStopTrackingTouch(SeekBar seekBar) {}
    };
  }

  private interface IntConsumer {
    void accept(int value);
  }

  private void pollReplies() {
    if (destroyed) return;
    if (!preferences.isConfigured()) {
      updateConnection("Set up the connection first.");
      main.postDelayed(poll, POLL_MS);
      return;
    }
    network.execute(
        () -> {
          try {
            retryAcknowledgements();
            KeeperApiClient client = client();
            syncVoice(client);
            List<ReplyMessage> replies = client.pullReplies();
            ui(() -> updateConnection("Connected · Checking for replies"));
            for (ReplyMessage reply : replies) handleReply(reply);
          } catch (IOException error) {
            ui(() -> updateConnection("Check the server connection."));
          } finally {
            if (!destroyed) main.postDelayed(poll, POLL_MS);
          }
        });
  }

  private void handleReply(ReplyMessage reply) {
    KioskSession.ReplyAction action;
    synchronized (session) {
      action = session.onReplyReceived(reply.id, reply.inquiryId);
    }
    if (action == KioskSession.ReplyAction.ACK_ONLY) acknowledgeNow(reply.id);
    else if (action == KioskSession.ReplyAction.DISPLAY) ui(() -> showReply(reply));
  }

  private void retryAcknowledgements() {
    Set<String> pending;
    synchronized (session) {
      pending = session.pendingAcknowledgements();
    }
    for (String replyId : pending) acknowledgeNow(replyId);
  }

  private void syncVoice(KeeperApiClient client) {
    try {
      String current = preferences.voice();
      String selected = KioskVoice.select(current, client.pullVoice());
      if (!selected.equals(current)) {
        preferences.saveVoice(selected, preferences.speed(), preferences.volume());
      }
    } catch (IOException ignored) {
      // 이전 서버와 연결돼도 문의·답변 동기화는 계속한다.
    }
  }

  private void acknowledge(String replyId) {
    network.execute(() -> acknowledgeNow(replyId));
  }

  private void acknowledgeNow(String replyId) {
    try {
      client().acknowledgeReply(replyId);
      synchronized (session) {
        session.onReplyAcknowledged(replyId);
      }
    } catch (IOException error) {
      // ACK는 세션에 남아 다음 poll에서 같은 답변 ID로 다시 시도한다.
    }
  }

  private KeeperApiClient client() {
    return new KeeperApiClient(preferences.serverUrl(), preferences.deviceKey(), preferences.deviceId());
  }

  private void updateConnection(String message) {
    if (connectionView != null) connectionView.setText(message);
  }

  private void updateWaiting(String message) {
    if (waitingView != null) waitingView.setText(message);
  }

  private String connectionSummary() {
    return preferences.isConfigured() ? "Checking server connection..." : "Set the server address and device key in Developer Settings.";
  }

  private String formatTime(String value) {
    if (value == null || value.isEmpty()) return "";
    return "Sent at " + value.replace('T', ' ').replace("+09:00", "");
  }

  private void ui(Runnable action) {
    main.post(
        () -> {
          if (!destroyed && !isFinishing()) action.run();
        });
  }

  private LinearLayout page() {
    LinearLayout box = new LinearLayout(this);
    box.setOrientation(LinearLayout.VERTICAL);
    box.setPadding(dp(44), dp(34), dp(44), dp(34));
    box.setGravity(Gravity.CENTER_HORIZONTAL);
    return box;
  }

  private void setPage(LinearLayout box) {
    assistantRequests.openPage();
    ScrollView scroll = new ScrollView(this);
    scroll.setFillViewport(true);
    scroll.setBackgroundColor(PALE);
    scroll.addView(box, new ScrollView.LayoutParams(-1, -2));
    setContentView(scroll);
    enterImmersiveMode();
  }

  private void setHomePage(LinearLayout box) {
    assistantRequests.openPage();
    setContentView(box);
    enterImmersiveMode();
  }

  private TextView statusPill(String label, boolean active) {
    TextView pill = text(label, 15);
    pill.setTextColor(active ? GREEN : MUTED);
    pill.setTypeface(Typeface.DEFAULT, Typeface.BOLD);
    pill.setGravity(Gravity.CENTER);
    pill.setPadding(dp(18), 0, dp(18), 0);
    pill.setBackground(roundedBackground(active ? PALE_GREEN : Color.WHITE, BORDER, 24));
    return pill;
  }

  private Button homeCard(String label, boolean primary) {
    Button button = new Button(this);
    button.setText(label);
    button.setTextSize(20);
    button.setTextColor(primary ? Color.WHITE : NAVY);
    button.setTypeface(Typeface.DEFAULT, Typeface.BOLD);
    button.setAllCaps(false);
    button.setGravity(Gravity.START | Gravity.CENTER_VERTICAL);
    button.setPadding(dp(28), dp(22), dp(28), dp(22));
    button.setLineSpacing(dp(8), 1f);
    button.setBackground(
        roundedBackground(primary ? GREEN : Color.WHITE, primary ? GREEN : BORDER, 22));
    button.setElevation(dp(primary ? 8 : 3));
    return button;
  }

  private LinearLayout.LayoutParams homeCardParams(int start, int end) {
    LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(0, -1, 1);
    params.setMargins(dp(start), 0, dp(end), 0);
    return params;
  }

  private GradientDrawable roundedBackground(int fill, int stroke, int radius) {
    GradientDrawable background = new GradientDrawable();
    background.setColor(fill);
    background.setCornerRadius(dp(radius));
    background.setStroke(dp(1), stroke);
    return background;
  }

  private void addHeader(LinearLayout box, String title, Runnable back) {
    LinearLayout row = new LinearLayout(this);
    row.setGravity(Gravity.CENTER_VERTICAL);
    Button button = secondaryButton("← Back to Start");
    button.setOnClickListener(view -> back.run());
    row.addView(button, new LinearLayout.LayoutParams(dp(145), dp(54)));
    TextView heading = text(title, 27);
    heading.setGravity(Gravity.CENTER);
    row.addView(heading, new LinearLayout.LayoutParams(0, dp(58), 1));
    View balance = new View(this);
    row.addView(balance, new LinearLayout.LayoutParams(dp(145), dp(1)));
    box.addView(row, wide(62));
    gap(box, 24);
  }

  private TextView text(String value, int size) {
    TextView text = new TextView(this);
    text.setText(value);
    text.setTextSize(size);
    text.setTextColor(INK);
    return text;
  }

  private EditText input(String value, String hint) {
    EditText input = new EditText(this);
    input.setText(value);
    input.setHint(hint);
    input.setTextSize(17);
    input.setTextColor(INK);
    input.setSingleLine(true);
    return input;
  }

  private Button primaryButton(String label) {
    Button button = new Button(this);
    button.setText(label);
    button.setTextSize(19);
    button.setTextColor(Color.WHITE);
    button.setAllCaps(false);
    button.setBackgroundTintList(ColorStateList.valueOf(GREEN));
    return button;
  }

  private Button secondaryButton(String label) {
    Button button = new Button(this);
    button.setText(label);
    button.setTextSize(17);
    button.setTextColor(INK);
    button.setAllCaps(false);
    button.setBackgroundTintList(ColorStateList.valueOf(Color.WHITE));
    return button;
  }

  private LinearLayout.LayoutParams wide(int height) {
    return new LinearLayout.LayoutParams(-1, height < 0 ? height : dp(height));
  }

  private void gap(LinearLayout box, int height) {
    box.addView(new View(this), new LinearLayout.LayoutParams(1, dp(height)));
  }

  private int dp(int value) {
    return Math.round(value * getResources().getDisplayMetrics().density);
  }
}
