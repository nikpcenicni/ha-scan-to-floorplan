# Capture test

A throwaway iOS app for Phase 0b of the [plan](../../docs/PLAN.md). It answers five questions before
the real app is designed:

1. Do camera frames arrive while RoomPlan is scanning?
2. Can three rooms scanned in one session be lined up?
3. Does merging them keep the walls in place?
4. Do two tags of the same light, from different places, land within 10 cm?
5. Can sharper photos be taken during a scan?

## Install

Needs Xcode 16 or later and an iPhone Pro or iPad Pro with LiDAR, on iOS 17 or later.

1. Open `CaptureTest.xcodeproj`.
2. Select the CaptureTest target, then **Signing & Capabilities**, and choose your team.
3. Choose your device at the top of the window and press Run.

## Run the test

1. Press **Start test** and scan a room for at least 10 seconds. A sharp photo is taken by itself.
2. Press **Finish room**. Aim the cross at a light and press **Tag new light**.
3. Walk to the next room without closing the app, and press **Scan next room**. Do three rooms.
4. Go back to the first light, stand somewhere else, aim at the same point, and choose it under
   **Check again**.
5. Press **Finish test**, then **Share report only**.

The tag check measures how well repeat tags agree. It can't see an error that both tags share.

"Share everything" adds photos, room data and the AR map. It shows the inside of your home, so don't
commit it here or attach it to an issue.

## Check the measurements on a Mac

```sh
swiftc CaptureTest/Analysis.swift Tests/main.swift -o /tmp/analysis-tests && /tmp/analysis-tests
```
