# Kiosk AI Assistant Design

## Intent

점주가 점주 앱에서 매장의 기본 안내와 FAQ를 입력하면, 키오스크 고객이 글이나 음성으로 질문하고 즉시 한국어 답변을 들을 수 있게 한다. 기존 문의 전달과 Supertonic 3 음성 모델을 재사용하며, 매장 정보로 답할 수 없는 질문은 추측하지 않고 점주 문의로 전환한다.

## Product flow

1. 점주는 설정의 `AI 매장 안내`에서 소개, 영업시간, 위치, 결제 안내, 환불 정책, 출입 안내, 연락처와 FAQ를 저장한다.
2. 고객은 키오스크 홈의 `AI에게 질문`에서 직접 입력하거나 Android 음성 인식을 사용한다.
3. 서버는 매장별 설정을 읽어 코드에 버전 관리되는 기본 시스템 프롬프트를 만든다.
4. 저장된 구조화 정보나 FAQ가 질문과 명확히 일치하면 외부 API 없이 즉시 답한다.
5. `OPENAI_API_KEY`가 설정돼 있으면 Responses API로 매장 정보에만 근거한 답변을 요청한다. 모델은 `OPENAI_MODEL`로 바꿀 수 있고 기본값은 `gpt-6-luna`다.
6. 답변이 있으면 키오스크에 표시하고 현재 선택된 Supertonic 3 음성으로 자동 재생한다.
7. 답을 찾지 못하거나 외부 API가 실패하면 기존 문의 ID/재시도/점주 답변 흐름으로 전환한다.

## Data and boundaries

- 매장 AI 설정은 새 `store_assistant_configs` 테이블의 JSON으로 매장별 저장한다.
- 외부 API 키는 서버 환경 변수에서만 읽고 DB, 브라우저, Android 앱, 로그에 저장하지 않는다.
- 질문은 1~500자, 설정 각 항목은 제한 길이를 적용하며 FAQ는 최대 20개다.
- 기기 키로 인증된 키오스크만 `/ingest/assistant/answer`를 호출할 수 있다.
- 답변은 매장 설정에 있는 사실만 사용하고 결제 승인, 환불 확정, 법률·의료 판단을 대신하지 않는다.
- 모르는 내용, 프롬프트 탈취 시도, 빈 설정, 공급자 오류는 점주 전달 대상으로 처리한다.

## Interfaces

- Owner: `PUT /api/store/assistant` with `StoreAssistantConfig`.
- Kiosk: `POST /ingest/assistant/answer` with `{ "question": string }`.
- Response: `{ "status": "answered", "answer": string, "source": "knowledge" | "llm" }` or `{ "status": "needs_owner" }`.
- Android voice input uses the platform speech recognizer when available; typed input always remains available.

## Non-goals

- 상품 재고/POS/결제 승인 시스템 연동
- 자유로운 인터넷 검색이나 매장 정보 밖의 일반 지식 상담
- 대화 장기 기억, 고객 식별, 음성 원본 저장
- 점주가 임의의 시스템 프롬프트나 API 키를 앱에 입력하는 기능

## Acceptance

- 점주 설정 저장 후 다른 매장과 격리되어 다시 조회된다.
- 저장된 FAQ 질문은 API 키 없이 즉시 답한다.
- 실제 LLM 경로는 매장 지식과 질문을 분리해 Responses API에 전달하고, 유효한 출력만 사용한다.
- 알 수 없는 질문은 점주 문의 화면으로 넘어간다.
- 키오스크에서 텍스트 질문과 음성 인식 결과를 전송할 수 있다.
- 답변은 화면에 표시되고 자동 TTS, 다시 듣기, 중지를 지원한다.
- 기존 문의, 음성 선택, 알림, CCTV 기능은 회귀하지 않는다.
