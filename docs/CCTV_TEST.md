# CCTV 녹화 영상 테스트

## 지원 형식과 정확한 범위

서버는 MP4, MOV, M4V, WebM 등록과 인증된 재생을 지원합니다. 분석 CLI는 OpenCV가 읽을 수 있는 로컬 영상 파일을 샘플링하고, 사람 탐지 → 확인 프레임·크기 보정 추적 → ROI 안정 전환 → ffmpeg 실제 클립 생성 → API 등록 순서로 처리합니다. 실제 CCTV에는 OpenCV Zoo YOLOX를 권장하며, 모델을 지정하지 않으면 가벼운 내장 HOG로 대체합니다.

이 파이프라인은 사람 이동과 영상 근거를 제공할 뿐 결제나 절도를 판정하지 않습니다. 모든 이벤트는 `영상 확인 필요` 요청이며 확정 판정이 아닙니다.

## 역할 분리

| 구성 | 역할 |
| --- | --- |
| OpenCV | 영상 입출력, 프레임 처리, 좌표 변환, 박스·관절·연결선·문 ROI·라벨 그리기, 분석 영상 생성 |
| YOLOX (OpenCV Zoo, `--model`) | 사람 박스만 검출. 관절은 출력하지 않음 |
| RTMPose (`--pose-model`) | YOLOX 박스마다 COCO 17 관절 추출(top-down). 관절은 그 박스가 매칭된 Human ID에만 연결 |
| `CentroidTracker` | Human ID, 체류 시간, 결제 상태를 입장부터 퇴장까지 유지 |

Pose 모델이 없으면 관절 없이 분석하며 가짜 관절을 만들지 않습니다. 쓰러짐·눕기는 관절이 있으면 몸통 축 각도·좌우 어깨/골반 높이 차·관절 수직 분포(선택: 바닥 ROI)를 조합하고, 관절을 얻지 못한 사람만 박스 비율을 낮은 신뢰도(최대 0.5) fallback으로 씁니다. 단일 프레임으로는 확정하지 않습니다(`lying_seconds`, `lying_min_observations`).

## Pose 모델 (RTMPose)

- 출처: OpenMMLab MMPose RTMPose `rtmpose-m_simcc-body7_pt-body7_420e-256x192` (기본) / `rtmpose-t_...` (경량), `download.openmmlab.com`의 `onnx_sdk` 배포 ZIP
- 라이선스: MMPose 코드·가중치 Apache-2.0. body7 학습 데이터(COCO, AIC, CrowdPose, MPII 등)의 이용 조건은 상용 배포 전에 별도 검토
- 입력: `1x3x256x192` float32, 박스를 1.25배 패딩·종횡비 3:4로 맞춘 affine crop, RGB, mean `[123.675,116.28,103.53]` / std `[58.395,57.12,57.375]`
- 출력: `simcc_x (1,17,384)`, `simcc_y (1,17,512)`, split ratio 2. argmax/2로 crop 좌표를 얻고 crop→원본 역변환. 점수는 두 축 최댓값 중 작은 값
- 후처리: 점수 `min_keypoint_score`(기본 0.3) 미만 관절은 표시·판단에서 제외. 확신 관절의 60% 이상이 자기 박스 밖이면 이웃 사람 관절로 보고 버림
- 실행: `onnxruntime`(CPU) 우선, 없으면 OpenCV DNN. 모델은 Git 밖 `.demo/models/rtmpose-m/end2end.onnx`

```bash
./scripts/download-pose-model.sh      # rtmpose-m, 압축 약 51MB
./scripts/download-pose-model.sh t    # rtmpose-t, 압축 약 13MB
pip install -r owner-app/server/requirements-analysis.txt
```

## 냉장고·냉동고 문 상태

COCO YOLOX는 냉장고 문을 검출하지 못하므로 카메라별 보정 파일(`--appliances`)을 씁니다. 기기 전체 ROI와 문·뚜껑별 ROI(`[x1,y1,x2,y2]`), 닫힘 기준(`closedReference` 이미지 또는 `closedReferenceAtSeconds`), 완전 개방 기준(`fullyOpenScore`), 열림/닫힘 임계값(히스테리시스), 사람 가림 비율(`occlusionRatio`)을 지정합니다. 예시는 `demo/store-event-detection/03-door-appliances.json`입니다.

개방률은 닫힘 기준 대비 밝기·에지 변화의 이동 평균을 `fullyOpenScore`로 정규화한 **보정 기준 대비 추정치**이며 물리적인 문 각도가 아닙니다. 사람 박스가 문 ROI를 `occlusionRatio` 이상 가리면 `판단 불가`입니다.

이 기능은 카메라와 기기 위치가 고정된 CCTV 전용입니다. 손으로 촬영했거나 줌·팬·흔들림이 있는
영상에서는 닫힌 문도 열림으로 오인할 수 있으므로 결과를 폐기하고, 실제 설치 위치에서 닫힘 기준과
ROI를 다시 보정해야 합니다.

## 결제 연결

결제 여부는 영상에서 추정하지 않습니다. `--payments`의 외부 키오스크 이벤트(`eventId` + `atSeconds`, 또는 `occurredAt` + 최상위 `videoStartedAt`) 시점에 `--kiosk-zone` ROI 안의 추적 대상이 정확히 한 명일 때만 연결하고, 후보가 없거나 여러 명이면 연결하지 않습니다(`payment_links`에 사유 기록). 연결된 사람은 퇴장까지 초록색이고, 출입구 ROI에서 사라지면 `결제 완료 후 퇴장` 또는 `결제 확인 필요`로 보고합니다.

## 실시간 분석 (RTSP·USB·파일)

`keeper.live_analysis`는 카메라 한 대당 프로세스 하나로 실행합니다. 캡처, 추론, 업로드는 스레드로 분리되어 있습니다. 추론 큐가 차면 가장 오래된 프레임을 버리므로, 추론이 느려도 캡처와 링 버퍼 기록은 멈추지 않습니다.

```bash
cd owner-app/server
export KEEPER_DEVICE_KEY='발급된-기기-키'   # 명령줄·로그에 남지 않도록 환경 변수 사용
export KEEPER_PAYMENT_KEY='결제-수신-전용-키'
.venv/bin/python -m keeper.live_analysis \
  --source 'rtsp://user:pass@192.168.0.10:554/stream1' \
  --camera-id cam-01 --camera-name '계산대' --camera-location '매장' \
  --server http://127.0.0.1:8000 \
  --roi ../../demo/store-event-detection/05-payment-roi.json --kiosk-zone 키오스크 \
  --behavior-config ../../demo/store-event-detection/06-entrance-behavior.json \
  --model ../../.demo/models/object_detection_yolox_2022nov.onnx \
  --pose-model ../../.demo/models/rtmpose-m/end2end.onnx \
  --payment-listen 0.0.0.0:8765 --inference-fps 3
```

- **입력:** `--source`에 RTSP URL, USB 카메라 번호(`0`), 영상 파일을 지정합니다. 파일은 `--realtime`이면 원본 속도로 읽습니다.
- **연결 끊김:** 연결이 끊기면 `camera.status` disconnected를 보냅니다. 1, 2, 4, …초 간격으로 최대 30초까지 늘려 가며 다시 연결하고, 다시 연결되면 connected를 보냅니다.
- **종료:** SIGINT/SIGTERM을 받으면 남은 클립을 정리해 보내고, 임시 세그먼트를 삭제합니다.
- **링 버퍼:** 2초 길이의 mp4v 세그먼트를 디스크에 두고, 직전 구간 + 진행 중인 사건 구간만 남깁니다. 사건이 생기면 감지 10초 전부터 마지막 감지 15초 후까지를 H.264/yuv420p MP4(faststart)로 만듭니다. 구간이 겹치는 사건은 60초 안에서 클립 하나를 함께 씁니다.
- **사건 묶기:** 같은 유형과 같은 Human ID의 반복 감지는 `--cooldown-seconds`(기본 30초) 동안 사건 하나로 묶습니다. cooldown이 지난 뒤의 감지는 새 알림이 됩니다.
- **전송 순서:** 알림 이벤트를 먼저 보내고, 사건 후 구간 녹화가 끝나면 클립을 업로드한 뒤 `clip.ready`로 연결합니다. 실패하면 제한된 횟수만큼 재시도하고 로그를 남깁니다.
- **결제 연결:** POS 또는 결제 기능이 있는 키오스크가 `POST /payments`로 결제 이벤트를 보냅니다. 헤더는 `X-Device-Key`, 본문은 `{"eventId","occurredAt"}`입니다. Android 기기에서는 `http://<Mac의 Wi-Fi IP>:8765/payments`로 호출해야 하며 `127.0.0.1`은 Android 자신을 가리킵니다. 외부 기기에서 받을 때만 `0.0.0.0` 또는 매장 LAN 주소에 바인딩하고 방화벽으로 내부망에 제한하세요. 결제 시점에 키오스크 ROI에 한 명만 있을 때만 그 Human에게 연결합니다.
- 현재 Android #Keeper 앱은 안내·문의 키오스크이고 실제 결제 엔진이 없습니다. 따라서 실제 운영에서는 POS 승인 콜백이 위 엔드포인트를 호출하도록 연동해야 하며, 테스트 호출을 실결제 검증으로 해석하면 안 됩니다.
- **냉장고 문(`--appliances`):** 고정 CCTV에서만 쓰세요. 화면 전체가 첫 프레임 대비 이동하면 문 상태를 판단 불가로 처리합니다.
- **ffmpeg:** H.264 클립 인코딩에 필요합니다. PATH에서 찾거나, `KEEPER_FFMPEG`로 실행 파일 경로를 지정합니다.
- **로그 보안:** RTSP 비밀번호와 쿼리 토큰은 로그에서 `***`로 가립니다. 기기 키는 로그에 남기지 않습니다.

## CCTV 훼손·가림

### 점주 앱 LIVE 시청

실시간 분석 작업자는 최근 JPEG 프레임 한 장만 서버로 전송합니다. 점주 앱 CCTV 탭은
인증된 `/api/cameras/{cameraId}/live-frame`을 순차 조회하여 현재 화면을 표시합니다.
프레임은 매장별로 격리되며 3초 이상 갱신되지 않으면 LIVE 상태를 해제합니다.
이 경량 시연 중계는 오디오를 포함하지 않으며 HLS/WebRTC 중계와 별개입니다.

신경망 추론 사이의 박스·관절은 Lucas–Kanade optical flow로 현재 프레임에 맞춰 이동합니다.
역방향 추적이 맞지 않는 관절과 1초 이상 오래된 추론은 숨깁니다. 행동 판정에는 원래 모델의
관측만 사용하며, 화면 보간 좌표를 추가 감지 근거로 쓰지 않습니다.

화면 전체 변화와 사람 검출 단절만으로는 잘못 촬영된 영상과 실제 훼손을 구분할 수 없어 자동 감지는 기본 비활성화입니다(`camera_tampering_enabled: false`). 이벤트 계약은 다른 연동을 위해 유지합니다.

## ROI 파일

픽셀 좌표의 다각형을 시계 방향 또는 반시계 방향으로 작성합니다.

```json
{
  "zones": [
    {"name": "입구 진열대", "polygon": [[0, 0], [640, 0], [640, 1080], [0, 1080]]},
    {"name": "냉동고 구역", "polygon": [[640, 0], [1920, 0], [1920, 1080], [640, 1080]]}
  ]
}
```

영상 해상도에 맞춰 좌표를 조정합니다. 카메라가 흔들리거나 사람이 너무 작으면 탐지하지 못할 수 있으므로 고정 카메라·밝은 영상·전신이 보이는 구도를 권장합니다.

## 실제 파일 분석

서버를 시작하고 `.demo/credentials.json`의 기기 키를 사용합니다. 실제 영상 분석 전 약 35MB의 Apache-2.0 YOLOX 모델을 Git 밖의 `.demo/models`에 내려받습니다.

```bash
./scripts/download-yolox-model.sh
```

```bash
cd owner-app/server
.venv/bin/python -m keeper.video_analysis /absolute/path/store.mp4 \
  --roi /absolute/path/roi.json \
  --server http://127.0.0.1:8000 \
  --device-key '발급된-기기-키' \
  --camera-id cam-01 \
  --camera-name '입구 카메라' \
  --camera-location '출입구' \
  --model ../../.demo/models/object_detection_yolox_2022nov.onnx \
  --report ../../.demo/analysis-report.json
```

전환이 있으면 원본 앞뒤 구간을 H.264 MP4로 자르고, 보호된 기기 업로드 API에 저장한 뒤 `clip.ready.mediaId`로 연결합니다. 점주 앱 CCTV/알림 상세의 `<video controls>`에서 인증된 Blob URL로 재생합니다.

## 재현 가능한 생성 영상 검증

외부 저작물이 아닌 직접 생성한 MP4로 전체 파일·API 연결을 확인합니다.

```bash
./scripts/start-demo.sh
./scripts/check-demo.sh --full
```

이 검증은 밝은 사각형 fixture용 결정적 detector를 사용해 ROI/추적/클립/API 배선을 검증합니다. 실제 매장 사람 탐지 정확도를 검증한 것으로 해석하면 안 됩니다. YOLOX 어댑터·HOG 자체와 실제 VideoCapture/ffmpeg는 별도 자동 테스트를 통과합니다.

## 라이선스

- `opencv-python-headless`: Apache-2.0
- OpenCV Zoo YOLOX-S 모델과 참조 구현: Apache-2.0
- RTMPose(MMPose) ONNX 모델: Apache-2.0 (학습 데이터 조건 별도 확인)
- `onnxruntime`: MIT, `Pillow`: MIT-CMU(HPND) — `requirements-analysis.txt`
- 현재 Homebrew `ffmpeg` formula: GPL-3.0-or-later(포함 codec에 따라 배포 조건 확인 필요)
- 실제 매장 CCTV 영상: 저장소에 커밋하지 않고 촬영·사용 권한을 확인

RTSP·USB·파일 입력과 사건 클립 알림은 지원합니다. 점주 앱의 저지연 실시간 시청용 HLS/WebRTC 중계는 이번 범위에 포함되지 않습니다.
