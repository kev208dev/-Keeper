#!/usr/bin/env python3
"""Replay a pitch scenario using the original footage and the English detector."""

import argparse
from dataclasses import replace
import json
import logging
import os
from pathlib import Path
import signal
import sys
import threading

import cv2
import onnxruntime as ort

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'owner-app' / 'server'))

from keeper.appliances import load_appliance_setup  # noqa: E402
from keeper.live_analysis import LiveCameraWorker, LiveConfig, PaymentInbox, VideoSource, make_signal_handler  # noqa: E402
from keeper.overlay import english_appliance_name  # noqa: E402
from keeper.pose import RtmPoseEstimator  # noqa: E402
from keeper.video_analysis import AnalysisSession, KeeperClient, YoloXPersonDetector, load_behavior_config, load_zones  # noqa: E402
from pitch_registration import RegisteredAppliances, RegisteredFixture  # noqa: E402

SCENARIOS = {
    'payment': ('scenario-01', 'Payment Recognition'),
    'door': ('scenarios-02-06/case-3', 'Fridge Door Left Open'),
    'lying': ('scenarios-02-06/case-4', 'Possible Fall or Lying Down'),
    'damage': ('scenarios-02-06/case-5', 'Possible Property Damage'),
}
ZONES = {'키오스크': 'Kiosk', '출입구': 'Entrance / Exit', '매장': 'Store', '진열대': 'Shelves'}


def create_session(folder, scenario, models):
    options = ort.SessionOptions()
    options.intra_op_num_threads = 2
    options.inter_op_num_threads = 1
    options.add_session_config_entry('session.intra_op.allow_spinning', '0')
    options.add_session_config_entry('session.inter_op.allow_spinning', '0')
    pose_session = ort.InferenceSession(str(models / 'rtmpose-m/end2end.onnx'), options, providers=['CPUExecutionProvider'])
    pose = RtmPoseEstimator(session=pose_session)
    payment = scenario == 'payment'
    zones = load_zones(folder / ('zones.json' if payment else 'roi.json'))
    zones = [replace(zone, name=ZONES.get(zone.name, zone.name)) for zone in zones]
    behavior = load_behavior_config(folder / 'behavior.json')
    translated = {field: ZONES.get(getattr(behavior, field), getattr(behavior, field))
                  for field in ('exit_zone', 'door_zone', 'floor_zone', 'damage_zone')}
    behavior = replace(behavior, **translated)
    appliances = None
    if scenario == 'door':
        appliances = load_appliance_setup(folder / 'appliances.json')
        appliances = replace(appliances, appliances=tuple(replace(a, label=english_appliance_name(a.label)) for a in appliances.appliances))
    session = AnalysisSession(
        zones, YoloXPersonDetector(models / 'object_detection_yolox_2022nov.onnx'),
        kiosk_zone='Kiosk' if payment else None, behavior_config=behavior, pose_estimator=pose,
        appliances=appliances, max_missing=18 if payment else 12, live=True,
    )
    if scenario == 'door':
        session.monitor = RegisteredAppliances(appliances)
    if scenario == 'damage':
        session.behavior_detector.damage_watch = RegisteredFixture(session.behavior_detector.damage_watch)
    return session


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('scenario', choices=SCENARIOS)
    parser.add_argument('--materials', type=Path, required=True, help='Folder containing the original work/ and keeper/.demo/models/ directories')
    parser.add_argument('--server', default=f"http://127.0.0.1:{os.environ.get('KEEPER_PORT', '18000')}")
    parser.add_argument('--payment-host', default='127.0.0.1',
                        help='Listen address for the demo payment inbox')
    parser.add_argument('--payment-port', type=int, default=int(os.environ.get('KEEPER_PAYMENT_PORT', '18766')))
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
    cv2.setNumThreads(2)
    key = json.loads((ROOT / '.demo/credentials.json').read_text())['deviceKey']
    relative_folder, title = SCENARIOS[args.scenario]
    folder = args.materials / 'work' / relative_folder
    models = args.materials / 'keeper/.demo/models'
    session = create_session(folder, args.scenario, models)
    camera_id = f'english-{args.scenario}'
    payment = args.scenario == 'payment'
    config = LiveConfig(camera_id=camera_id, camera_name=title, camera_location='Kiosk · Entrance' if payment else 'Store',
                        inference_fps=6 if payment else 4, pre_seconds=5, post_seconds=7, queue_size=1)
    source = VideoSource(str(folder / 'input.mp4'), realtime=True)
    worker = LiveCameraWorker(config, source, session, KeeperClient(args.server, key, camera_id))
    stop = threading.Event()
    signal.signal(signal.SIGINT, make_signal_handler(stop))
    signal.signal(signal.SIGTERM, make_signal_handler(stop))
    inbox = PaymentInbox(args.payment_host, args.payment_port, key, worker.accept_kiosk_payment) if payment else None
    if inbox is not None:
        inbox.start()
    try:
        print(f'Owner App live view: {args.server}/?live={camera_id}', flush=True)
        if payment:
            print('Use the kiosk checkout around 19 seconds into the source video.', flush=True)
        summary = worker.run(stop, threaded=True)
        print(json.dumps(summary.summary()), flush=True)
    finally:
        if inbox is not None:
            inbox.stop()


if __name__ == '__main__':
    main()
