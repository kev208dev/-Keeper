# #Keeper English demo

This checkout contains the English edition of the Owner App, kiosk, and CCTV detection labels. It uses a separate local database and Android application ID.

## Open the local demo

| Screen | Address |
| --- | --- |
| Kiosk and checkout | [localhost:18765](http://127.0.0.1:18765/) |
| Owner App with local demo sign-in | [localhost:18765/owner](http://127.0.0.1:18765/owner#alerts) |

To restart after stopping the demo services, run these commands from the repository root:

```sh
npm --prefix owner-app run build
KEEPER_ASSISTANT_PROVIDER=none ./scripts/start-demo.sh
owner-app/server/.venv/bin/python scripts/kiosk_preview.py
```

The preview listener provides a local demo sign-in and binds to loopback. The optional external assistant provider is disabled in this run. Use `./scripts/stop-demo.sh` to stop the Owner App service and Ctrl+C in the kiosk preview terminal.

## Replay the CCTV scenarios

Run this from the repository root, replacing `door` with `payment`, `lying`, or `damage` to select another scenario:

```sh
owner-app/server/.venv/bin/python scripts/replay_pitch_demo.py door \
  --materials "/Users/chaeho/Documents/Codex/2026-11-04/files-pasted-by-the-user-keeper"
```

The script reads the original camera footage and model files. Keeper generates the English tracking and detection labels while analyzing the footage. The terminal prints the live view address. Saved event clips and detection details appear in the Owner App's Alerts tab.

For payment recognition, add a product before starting the replay. Click **Pay** around 19 seconds into the replay to send the local demo payment event. This checkout simulates payment and does not charge a card.

## Android kiosk

Build the debug APK with the Android SDK and JDK 21 configured:

```sh
cd kiosk-android
./gradlew :app:assembleDebug
```

The APK is at `kiosk-android/app/build/outputs/apk/debug/app-debug.apk`. The debug package ID is `io.keeper.kiosk.english.debug`, so it can be installed alongside the Korean version. To connect an Android device to the Owner App, use a server address reachable from the device and the demo device key issued by `start-demo.sh`.

For Android payment rehearsals, start the Owner App with `KEEPER_BIND_HOST` set to the demo computer’s LAN address. Start the payment replay with `--payment-host` set to that same address and leave the payment port at `18766`. Configure the kiosk with the Owner App’s HTTP address and the issued device key.
