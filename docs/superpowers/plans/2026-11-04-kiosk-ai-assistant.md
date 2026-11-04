# Kiosk AI Assistant Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a store-configured kiosk assistant that answers typed or spoken questions and reads safe answers with Supertonic 3, falling back to the owner when uncertain.

**Architecture:** Persist one validated assistant configuration per store, answer through a deterministic knowledge matcher first, and optionally call the OpenAI Responses API behind a small provider boundary. The Android kiosk calls one authenticated endpoint, automatically speaks successful answers, and reuses the existing durable inquiry flow on fallback.

**Tech Stack:** FastAPI, Pydantic, SQLite, React/TypeScript, Android Java, Android speech recognition, existing ONNX Supertonic 3.

**Spec:** `docs/superpowers/specs/2026-11-04-kiosk-ai-assistant-design.md`

## Global Constraints

- Never persist or return `OPENAI_API_KEY`; read it only from the server environment.
- AI answers must be grounded only in the saved store configuration.
- Unknown, malformed, unsafe, timed-out, or provider-failed requests return `needs_owner`.
- Typed input must work when Android speech recognition is unavailable.
- Preserve the existing device-key store isolation and durable owner-reply flow.

## Review Focus

- Another store's knowledge must never be returned for a valid device key.
- Empty knowledge, blank questions, oversized values, and more than 20 FAQs must be rejected or safely forwarded.
- Prompt-injection text in a customer question must not replace server instructions.
- Provider timeouts, non-JSON responses, and missing output text must fall back without crashing.
- Android denial/unavailability of microphone recognition must leave typed questioning usable.

---

### Task 1: Store assistant configuration contract and persistence

**Files:**
- Modify: `owner-app/server/keeper/db.py`
- Modify: `owner-app/server/keeper/schemas.py`
- Modify: `owner-app/server/keeper/repository.py`
- Modify: `owner-app/server/keeper/main.py`
- Modify: `owner-app/contract/keeper.schema.json`
- Test: `owner-app/server/tests/test_owner_features.py`
- Test: `owner-app/server/tests/test_contract.py`

**Interfaces:**
- Produces: `StoreAssistantConfig`, `repository.get/save_assistant_config`, `PUT /api/store/assistant`, and `dashboard.store.assistant`.

- [ ] Write failing persistence, validation, store-isolation, and dashboard-contract tests.
- [ ] Run the targeted tests and confirm failures are due to absent assistant configuration.
- [ ] Add the migration, models, repository functions, route, and contract fields.
- [ ] Run the targeted tests and the full server suite.

### Task 2: Grounded answer engine and authenticated kiosk endpoint

**Files:**
- Create: `owner-app/server/keeper/assistant.py`
- Modify: `owner-app/server/keeper/schemas.py`
- Modify: `owner-app/server/keeper/main.py`
- Test: `owner-app/server/tests/test_assistant.py`

**Interfaces:**
- Consumes: `StoreAssistantConfig` and repository config lookup.
- Produces: `answer_question(config, question, provider) -> AssistantResult`, `OpenAIResponsesProvider`, and `POST /ingest/assistant/answer`.

- [ ] Write failing tests for structured fields, FAQ matching, unknown questions, injection text, provider output parsing, provider failure, authentication, and store isolation.
- [ ] Run the targeted tests and confirm the intended RED failures.
- [ ] Implement the deterministic matcher, code-managed prompt builder, stdlib Responses API provider, and endpoint.
- [ ] Run targeted and full server tests.

### Task 3: Owner AI store-information editor

**Files:**
- Modify: `owner-app/src/domain/types.ts`
- Modify: `owner-app/src/api/types.ts`
- Modify: `owner-app/src/api/httpApi.ts`
- Modify: `owner-app/src/hooks/useDashboard.ts`
- Modify: `owner-app/src/OwnerApp.tsx`
- Modify: `owner-app/src/pages/SettingsPage.tsx`
- Modify: `owner-app/src/design.css`
- Modify: `owner-app/src/test/fixtures.ts`
- Test: `owner-app/src/pages/pages.test.tsx`
- Test: `owner-app/src/App.server.test.tsx`

**Interfaces:**
- Consumes: dashboard `store.assistant` and `PUT /api/store/assistant`.
- Produces: `AI 매장 안내` form and optimistic `updateAssistantConfig` action.

- [ ] Write failing page and real HTTP-boundary tests for loading, editing, FAQ add/remove, validation, save, and rollback.
- [ ] Run the targeted Vitest tests and confirm the intended failures.
- [ ] Implement types, API method, dashboard action, responsive form, and accessible controls.
- [ ] Run targeted tests, full frontend tests, and production build.

### Task 4: Android typed/voice assistant and automatic Supertonic playback

**Files:**
- Create: `kiosk-android/app/src/main/java/io/keeper/kiosk/AssistantReply.java`
- Modify: `kiosk-android/app/src/main/java/io/keeper/kiosk/KeeperApiClient.java`
- Modify: `kiosk-android/app/src/main/java/io/keeper/kiosk/MainActivity.java`
- Modify: `kiosk-android/app/src/main/AndroidManifest.xml`
- Test: `kiosk-android/app/src/test/java/io/keeper/kiosk/AssistantReplyTest.java`

**Interfaces:**
- Consumes: `POST /ingest/assistant/answer`, Android speech recognition, and existing `speak/replay/stop` methods.
- Produces: `KeeperApiClient.askAssistant`, typed and voice question UI, answer screen, and durable owner fallback.

- [ ] Write failing parser/state tests for answered and needs-owner responses, including malformed payload rejection.
- [ ] Run the Android unit test and confirm RED.
- [ ] Implement the response class and API method.
- [ ] Add the assistant screens, native speech recognizer availability/permission handling, automatic TTS, replay/stop, and existing inquiry fallback.
- [ ] Run Android unit tests, lint/compile checks available in the project, and `assembleDebug`.

### Task 5: End-to-end verification and operator documentation

**Files:**
- Modify: `docs/ANDROID_KIOSK.md`
- Modify: `docs/LOCAL_DEMO.md`
- Modify: `owner-app/README.md`

**Interfaces:**
- Consumes: all previous tasks.
- Produces: reproducible local setup for knowledge-only and optional OpenAI modes.

- [ ] Document assistant configuration, `OPENAI_API_KEY`, optional `OPENAI_MODEL`, privacy boundary, and fallback behavior.
- [ ] Run all server, frontend, and Android tests plus production/APK builds.
- [ ] Restart the local demo server on the preserved `.demo` database, configure sample store knowledge, and verify a known and unknown question through the real endpoint.
- [ ] If a tablet is connected, install the APK and verify typed answer, voice input availability, automatic TTS, replay, stop, and owner fallback; otherwise report device-only checks as pending.
- [ ] Scan the diff and tracked files for credentials, generated media, APKs, and model artifacts before committing.
