# Android 키오스크

## 지원 범위

- Android 8.0/API 26 이상
- ARM64 또는 x86_64
- 가로 화면, 전체 화면, 손가락 터치
- 로컬 서버 문의·답변 폴링, 중복 방지, 재시도, 앱 재실행 복구
- Supertonic 3 한국어 음성의 기기 내 오프라인 생성
- 점주 앱에서 여성 F1~F5·남성 M1~M5 선택 후 연결된 키오스크에 자동 동기화
- 점주가 저장한 매장 안내를 이용한 텍스트·한국어 음성 질문, 자동 Supertonic 3 답변 재생
- 답을 확정할 수 없을 때 기존 점주 문의·답변 흐름으로 자동 전환

웹 화면을 감싼 앱이 아니라 Java 기반 네이티브 앱입니다. 서버 주소와 기기 키는 소스에 없으며 앱의 `개발자 설정`에서 저장합니다.

## 모델 준비

모델은 약 394MB라 Git에 넣지 않습니다. 저장소의 기존 TTS 테스트 릴리스 APK를 내려받아 공개 SHA-256 `1925e74e...c0da7`과 대조한 뒤 동일한 모델·라이선스·`MODEL_SOURCE.json`을 추출합니다.

```bash
./scripts/prepare-kiosk-model.sh
```

결과는 Git에서 제외되는 `tts/android/app/src/main/assets/supertonic-3`에 생깁니다. 다운로드한 릴리스는 `.demo/cache`에 보관됩니다.

## 빌드

JDK 21과 Android SDK Platform/Build Tools 35가 필요합니다. Homebrew 예시:

```bash
brew install openjdk@21 android-commandlinetools
sdkmanager "platforms;android-35" "build-tools;35.0.0" "platform-tools"
```

```bash
export JAVA_HOME=/opt/homebrew/opt/openjdk@21/libexec/openjdk.jdk/Contents/Home
export ANDROID_HOME=/opt/homebrew/share/android-commandlinetools
cd kiosk-android
./gradlew testDebugUnitTest lintDebug assembleDebug --no-daemon
```

생성물은 `kiosk-android/app/build/outputs/apk/debug/app-debug.apk`입니다. 2026-11-04 AI 매장 안내 포함 확인 빌드는 모델 포함 약 423MB였고 SHA-256은 `7d2b9c43782b04c7935e496ad8db86befd8880a59a7d88e552ce965d77c30974`입니다.

## 설치와 연결

USB 디버깅을 켠 태블릿을 연결합니다.

```bash
adb devices -l
adb install -r kiosk-android/app/build/outputs/apk/debug/app-debug.apk
adb shell am start -n io.keeper.kiosk.debug/io.keeper.kiosk.MainActivity
```

앱의 `개발자 설정`에서 다음을 입력합니다.

1. 서버: `http://<MacBook Wi-Fi IP>:8000`
2. 기기 키: `.demo/credentials.json`의 `deviceKey`
3. `연결 테스트`
4. 속도·음량 선택 후 저장

목소리는 점주 앱의 `설정 > 키오스크 음성`에서 여성 F1~F5 또는 남성 M1~M5 중 하나를 선택합니다. 저장된 값은 키오스크의 기존 폴링 주기에 맞춰 약 5초 안에 반영됩니다. 서버가 이 기능을 지원하지 않거나 일시적으로 연결되지 않아도 키오스크는 마지막으로 저장된 목소리와 문의·답변 기능을 계속 사용합니다.

## AI 매장 안내 사용

1. 점주 앱 `설정 > AI 매장 안내`에서 매장 소개, 영업시간, 위치, 결제, 환불·교환, 출입, 연락처와 FAQ를 저장합니다.
2. 키오스크 홈의 `AI에게 질문`을 누릅니다.
3. 질문을 직접 입력하거나 `음성으로 질문`을 누르고 마이크 권한을 허용합니다.
4. 저장된 내용으로 답할 수 있으면 화면에 답변이 나오고 현재 선택된 Supertonic 3 음성으로 자동 재생됩니다.
5. `다시 듣기`, `음성 중지`, `다른 질문하기`를 사용할 수 있습니다.
6. 음성 인식을 지원하지 않거나 마이크 권한을 거부해도 텍스트 입력은 계속 사용할 수 있습니다.
7. 저장된 정보로 답할 수 없는 질문은 `AI 답변이 필요한 문의`로 점주에게 전달됩니다.

Android 음성 인식은 기기의 음성 인식 서비스가 담당하며 인식 원문을 Keeper 서버에 별도로 저장하지 않습니다. 인식된 텍스트만 답변 API로 전송됩니다. 매장 안내 답변은 서버가 저장한 해당 매장 정보로 제한됩니다.

로컬 HTTP 허용은 debug manifest에만 있습니다. main/release manifest는 cleartext를 막습니다. 운영 외부망에는 HTTPS를 사용해야 합니다.

## 실기기 확인 항목

Samsung Galaxy Tab S8 Ultra Wi-Fi(SM-X900, Android 16)에서 APK 설치, 가로 전체 화면, 터치, 화면 전환, Supertonic 모델 초기화와 한국어 음성 출력을 확인했습니다. 점주 앱에서 M4를 선택했을 때 서버 저장값과 키오스크 로컬 설정이 M4로 동기화되는 것도 확인했습니다. AI 매장 안내의 텍스트 질문, 자동 TTS, 다시 듣기, 중지, 권한 거부 시 텍스트 유지, 음성 인식 서비스 호출, 모르는 질문의 점주 문의 저장과 앱 재실행 복구도 확인했습니다.

다음은 추가 확인이 필요합니다.

- M4를 포함한 10개 목소리 각각의 발음·음색 육안/청취 확인
- Wi-Fi 끊김/재연결과 백그라운드 복귀
- 실제 사람이 말한 한국어 질문의 인식 정확도와 주변 소음 환경별 확인

답변 ACK는 답변 화면을 실제로 그린 다음 큐에 들어가며, 실패하면 앱 재실행 후 같은 답변 ID로 재시도합니다.
