# 매점 시연 영상 감지 프로필

`outputs/event-clips`의 시연 클립을 YOLOX 사람 감지, RTMPose 관절, 설명 가능한 후처리 규칙으로
분석하기 위한 ROI와 임계값이다. 모든 좌표는 1920x1080 기준 예시이며 실제 영상에서 다시 보정해야 한다.

- 01 기물 파손: 사람이 `진열대` ROI를 건드린 뒤 ROI 외형이 상호작용 전과 달라진 상태가 지속되면
  `기물 파손 의심`(alert.product_damage, target=property). 진열대→출입구 이동만으로 도난을
  분류하던 규칙은 제거했다. 결제 없이 나간 사람은 `결제 확인 필요`로만 표시한다.
- 02 촬영 오류: 잘못 촬영된 영상이다. CCTV 훼손·가림 자동 감지는 기본 비활성화이며
  이 프로필은 `camera_tampering_enabled: false`를 명시한다. 이 장면은 시연 결과에서 제외한다.
- 03 문 열기: `03-door-appliances.json`의 기기·문별 ROI를 닫힘 기준(closedReference 또는
  closedReferenceAtSeconds)과 비교해 개방률 추정치를 낸다. 열림이 `openAlertSeconds` 이상
  지속되면 `냉장·냉동고 문 열림 의심`. 개방률은 보정 기준 대비 추정치이며 문 각도가 아니다.
  이 방식은 **고정된 CCTV** 전용이다. 이번 휴대폰 촬영본처럼 카메라가 이동하면 닫힌 문도
  외형 변화로 오인하므로 해당 영상의 개방률과 열림 알림은 시연 근거로 사용하지 않는다.
  실제 설치 위치에서 카메라를 고정한 뒤 닫힘 기준과 각 ROI를 다시 보정해야 한다.
- 04 쓰러짐: 관절 기반 몸통 각도·어깨/골반 높이 차·관절 수직 분포가 4초(3회 이상 관측) 지속되면
  `쓰러짐·눕기 의심`. Pose를 못 얻은 사람만 박스 비율을 낮은 신뢰도 fallback으로 쓴다.
- 05 결제: 키오스크 ROI에 추적 대상이 정확히 한 명일 때만 외부 결제 알림을 연결한다.
- 06 출입문: 사람이 출입구 ROI에서 사라지면 결제 연결 여부에 따라 `결제 완료 후 퇴장` 또는
  `결제 확인 필요`.

도난·파손·사고를 영상만으로 확정하지 않으며 모든 의심 이벤트는 점주 확인이 필요하다.

```bash
cd owner-app/server
.venv/bin/python -m keeper.video_analysis "/absolute/path/문 개방 씬.mp4" \
  --roi ../../demo/store-event-detection/03-door-roi.json \
  --behavior-config ../../demo/store-event-detection/03-door-behavior.json \
  --appliances ../../demo/store-event-detection/03-door-appliances.json \
  --model ../../.demo/models/object_detection_yolox_2022nov.onnx \
  --pose-model ../../.demo/models/rtmpose-m/end2end.onnx \
  --device-key '발급된-기기-키' --report ../../.demo/analysis-03.json
```
