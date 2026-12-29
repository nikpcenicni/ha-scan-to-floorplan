# Scan-to-floorplan: project plan

Scan a home with an iPhone, tag its lights, and get a detailed Home Assistant (HA)
dashboard floor plan in which each light glows with its real state, brightness and colour.

Status: main decisions agreed (section 10). Phase 0a, the lighting demo, is built and awaiting a check on real tablets. Phase 0b, the capture test, has shown that scanning, frames and merging work; light tagging needs one more run. Items marked **[verify]** have not been
confirmed against documentation or a device.

## 1. Recommendation in brief

1. **Capture natively on iOS with RoomPlan** (iOS 17+, LiDAR devices). It gives walls, doors,
   windows and furniture boxes as structured data, not just a mesh.
2. **Pre-render the light, one layer per lamp,** onto a 3D model of the house, and have a dashboard
   card mix the layers live. This gives ray-traced lighting in a view that can be rotated, without
   the tablet doing any ray tracing.
3. **Ship a small HA integration that includes the card,** so publishing is one tap in the app,
   with no YAML or file copying.
4. **Make a versioned "scene package" the contract** between scanner, renderer and card. Android
   can then be added later without touching the other parts.
5. **Prove the look first,** with a hand-made room and no scanning. If the lighting isn't
   impressive there, scanning won't fix it.

## 2. What already exists

| Project | Covers | Gap relative to this idea |
|---|---|---|
| [lidar2ha](https://github.com/corrin/lidar2ha) (MIT) | Polycam scan → Sweet Home 3D → ray-traced card; uses photo textures | Manual pipeline, run on one house; it puts Polycam's floor-plan export at about $1,000/year |
| [Mapper](https://github.com/EvenDog/mapper) (MIT) | iPhone scan → Mac editor → HA dashboard export | Needs a Mac; README says "real LiDAR scanning is untested" |
| [NeonPlan 3D](https://github.com/Mastershort/neonplan3d) (MIT core, ~1.6k stars) | HA editor and 3D card; imports RoomPlan scans | Stylised neon look; no capture app |
| [Floorplan Studio](https://github.com/bazzie/floorplan-studio) (MIT) | HA panel; imports RoomPlan OBJ; real-time lighting | Catalogue materials, not your home's; no capture app |
| [3D Floorplan card](https://github.com/hollako/home-assistant-3d-floorplan) (ISC) | Real-time lighting of a GLB model | You must supply the model |
| [Vulpo Lumen](https://vulpo.app/features/lumen-3d) | LiDAR scan, HA entities, path-traced lights | Per search summary, viewing is in its iPhone/iPad/Mac app; page not read **[verify]** |

**The opening:** one app from scan to a photoreal card that runs in *any* HA browser. The pieces
exist separately, but none of the projects we could read joins them up.

**Do this before writing code:** scan one room with an existing RoomPlan app, import it into
NeonPlan 3D or Floorplan Studio, and try Lumen. If one is good enough, contributing to it is
cheaper than this project.

## 3. User flow

1. **Connect** to HA; the app loads floors, areas and light entities.
2. **Scan** room by room with coaching (light level, tracking quality, move to next room).
3. **Photograph** walls, floor and notable furniture when prompted.
4. **Tag lights in AR:** aim at a fixture, tap, choose the entity. "Blink it" toggles the real
   light to confirm. RoomPlan does not identify light fixtures, so this step is required.
5. **Review:** fix walls, doors, room names and materials.
6. **Choose views:** the rotatable 3D model, which includes the angled cutaway and the plan from
   above, and optionally fixed images.
7. **Render and publish:** the card appears in HA. Remapping an entity later needs no re-render.
8. **Come back later:** open a saved scan to add a view, change a material or move a light, then
   re-render only what changed. No rescanning.

## 4. Architecture

```
 iOS app                                              Home Assistant
┌─────────────────────────────────────────┐         ┌──────────────────────────────┐
│ Capture ─▶ Scene builder ─▶ Bake        │ package │ Integration: store, version, │
│ RoomPlan    geometry,        path trace │────────▶│ serve with authentication    │
│ + photos    materials,       per light  │         │              ▼               │
│ + AR tags   light tags                  │         │ Card: mixes layers live      │
└─────────────────────────────────────────┘         └──────────────────────────────┘
      ▲ Android, or importers for other scans, can produce the same scene
```

### 4.1 Capture

- Swift/SwiftUI, RoomPlan, ARKit. Cross-platform frameworks add little, because capture is the
  hard part and is platform-specific.
- **Multiple rooms:** keep one continuous `ARSession` across rooms, or save an `ARWorldMap` and
  relocalise after an interruption. Merge with `StructureBuilder`
  ([Apple](https://developer.apple.com/documentation/roomplan/scanning-the-rooms-of-a-single-structure)).
- **Size limit:** Apple recommends at most about 2,000 sq ft (186 m²) in total, 50 lux or more,
  and says multi-room works best for single-floor homes
  ([WWDC23](https://developer.apple.com/videos/play/wwdc2023/10192/)). So scan **one structure per
  storey** and align storeys ourselves, using the staircase or two matching points.
- **Merging loses identity:** developers report that merging assigns new IDs and drops custom
  attributes. Store light tags and photos by *world position*, never by RoomPlan ID.
- **Each room starts at a new zero point.** Seen in the capture test: starting the next room moved
  the origin to the phone, even with one continuous session. Anchor each room when its scan ends,
  read the anchors again before saving, and move the room's walls, tags and photos by the
  difference. Merged walls agree with this to 1.8 and 1.4 cm typically, 6.9 cm at most, in two scans
  of three rooms.
- **The position can jump, even during a scan.** Seen with the phone held still: it moved 1.8 m and
  turned 24° in the coordinates, and everything tagged earlier was left behind. The trigger is not
  known yet. Notice jumps (a move no hand could make between two frames) and carry earlier tags and
  photo poses across them. Undoing that jump put two bedside lamps over the bedside tables RoomPlan
  had found, 16 and 27 cm from the table centres. Whether ARKit's anchors do the same is being tested.
- **A lamp is wider than the target.** Repeat aims at one bedside lamp then still differed by 28 cm,
  while the lines of aim passed within 13 cm. Depth stops at the near side of the shade. Consider
  crossing the lines of two aims, or snapping to furniture and the ceiling.
- **Photos:** save sharp frames with camera pose and intrinsics. Apple supports passing in your own
  `ARSession` and mentions high-quality image capture. Reading frames during a scan works: 30 a
  second or more on an iPhone 17 Pro, at 1920 × 1440. High-resolution capture also works, but only
  gives 2016 × 1512 with RoomPlan's settings, so it isn't worth using. Ordinary frames are enough for
  sampled colours. Sharper textures would need a separate photo pass, not yet tested.
- **Only RoomPlan's view may draw from the session while scanning.** The first build also had a
  second AR view on it and showed no camera picture. It worked once that view was gone and scanning
  waited for the scan view to be laid out; which of the two mattered was not tested.
- **Heat:** the phone reached "serious", the second-highest level, in both three-room scans. Longer homes
  need pauses and lighter photo work.
- **Video:** treat it as a source of sharp stills. Raw video adds storage and privacy cost for
  little gain.
- Save after every room, so a crash loses at most one.

### 4.2 Making it detailed

RoomPlan returns untextured walls and furniture *boxes*. Detail comes in levels:

| Level | Walls and floors | Furniture | When |
|---|---|---|---|
| 1. Clean | Colours sampled from photos | Generic models by category, scaled to fit | MVP |
| 2. Personal | Matched materials; photos projected where useful (art, tiles) | Better matching, colour from photos | v1 |
| 3. Captured | Same | Individually scanned objects | Later |

- **Photos contain the lighting of the moment.** Projecting them directly bakes in shadows that
  fight the simulated light. Prefer an estimated base colour plus a clean material.
- **Gaussian splats are out of scope for v1.** They look realistic but have the original lighting
  baked in, which defeats per-light control.

### 4.3 Lighting

Light adds linearly, so each fixture can be rendered once at full white and combined at runtime:

```
pixel = tonemap( ambient(sun) + Σ on[i] × brightness[i] × colour[i] × layer[i] )
```

- **Layers:** night ambient, daylight, and one per light including its bounces and shadows.
- Mix in **linear colour space in WebGL**. CSS blending of stacked images, the common community
  method, is only an approximation where lights overlap.
- Store a per-layer exposure scale so 8-bit images keep detail in dim areas.
- **Fixture types:** ceiling, recessed spot, pendant, table/floor lamp, strip. Each has a preset
  beam shape and height.

There are two places to put the layers, and the demo has both:

| | On the 3D model's surfaces (lightmaps) | As images from one angle |
|---|---|---|
| Angles | Any, including from above, from one bake | One per bake |
| Cost while nothing changes but the angle | One textured draw, however many lights | Not possible |
| Reflections and shine | None: only matte light is stored | Yes |
| Fine detail | Limited by texture size, about 2 cm for light in the sample | Limited by image size |
| Layer size | 1024×1024 for the sample | About 1400×1000 for the sample |

**Lightmaps are the main approach**, because the view needs to rotate. Images stay as an option for
comparison until the tablet check decides whether they are worth keeping.

- **Walls in the way** fade out as the view turns, and cut edges are covered. The rule is geometric
  (is there a room behind this wall?), so scanned homes need no manual setup. Objects hung on a
  wall hide with it, so the scanner must record what is wall-mounted.
- **Memory is the main constraint.** Each 1024×1024 light layer takes about 4 MB, so 30 lights need
  about 130 MB. Cropping images to the lit area turned out to save little: light reaches most of an
  open-plan space. If tablets struggle, use smaller lightmaps for distant or dim lights.
- **Texture detail is shared across a whole storey**, so large homes get blurrier. Next steps are
  repeating material textures for floors and walls, and one texture set per room.
- Moving a wall or light means re-rendering (not rescanning; see 4.7).

### 4.4 Where rendering runs

| Option | For | Against |
|---|---|---|
| **On the phone (Metal ray tracing)** — target | No server, private, no extra setup | Most work; heat and time on older phones |
| **Blender on a computer** — prototype | Best quality soonest; Cycles light groups can separate lights in one render | Not acceptable for ordinary users |
| HA add-on | Automatic | Too slow on typical HA hardware |
| Cloud | Fast | Uploads someone's home interior; running cost |

Use Blender to settle the look and act as the quality reference, then build the Metal renderer.
Both read the same scene format.

### 4.5 Home Assistant side

- **Integration** (Python, installed through HACS): receives packages, keeps previous versions for
  rollback, registers the card, serves the images.
- **Don't use `/config/www`.** Files there are served at `/local` without login **[verify]**, and
  this is a detailed interior of someone's home. Serve through an authenticated endpoint with
  signed URLs.
- **Card** (TypeScript, Lit, WebGL): tap toggles, hold opens the more-info dialog, tap a room to
  zoom, switch floors. Then badges for climate, motion, doors and covers.
- **Sign-in:** HA's OAuth flow for the app, with the token in the Keychain. Redirect rules and the
  commands that list areas, floors and entities need checking in the developer docs **[verify]**.
- Upload in chunks with resume; packages may be tens of MB.

### 4.6 Scene package

```
home.scene/
  manifest.json      schema version, units (metres), floors, views, layer index
  scene.json         walls, openings, rooms, objects, lights (position, type, entity_id)
  views/<view>/      model.bin, color.webp and {night,day,light-<id>}.webp
```

- Defined by a JSON Schema with shared test fixtures for Swift, Python and TypeScript.
- Entity mapping stays separate from the images, so renames never force a re-render.
- `model.bin` is plain vertex and index data, which the card loads without a 3D library. Consider
  GLB before Phase 1 if other tools should read it.
- **Raw photos are never put in the package.** They live in the scan archive.
- `manifest.json` lists whichever views exist, so a home can publish one, the other or both, and
  the card offers a switch only when there is a choice.

### 4.7 Scan archive and re-rendering

The app keeps every scan as an editable project, separate from the published package:

```
home.scan/
  capture/     untouched RoomPlan results, world maps, photos with camera poses
  edits.json   corrections, materials, light tags, selected views
  renders/     finished layers, each with a hash of the inputs it was made from
```

- **Captured data is never overwritten.** Edits are stored on top, so a better scene builder or
  renderer can be run on old scans.
- **Render only what changed**, by comparing input hashes:

| Change | Re-rendered |
|---|---|
| Entity mapping, name | Nothing |
| View angle, including from above | Nothing |
| Add a fixed image | That image only |
| Move or change one light | That light's layer in each selected view, plus others if its fixture is visible or casts shadows |
| Wall, furniture or material | All layers for that storey |

- Publishing one view leaves the other published view in place. If the geometry has changed since,
  the app marks the older view as out of date and offers to re-render it.
- The archive is versioned, and app updates must be able to open old ones.
- It exists only on the phone by default, so the app needs **export and import** for backup, for
  moving to a new phone, and for the Blender step in Phase 1. Exports contain interior photos, and
  the app should say so.

## 5. Repository layout

```
schema/        JSON Schema and sample homes
card/          TypeScript dashboard card
integration/   custom_components/… for HA
tools/bake/    Blender reference renderer
ios/           Swift app, with capture, scene and render packages
docs/
```

## 6. Phases

Each phase ends with something to judge before continuing.

| Phase | Build | Done when |
|---|---|---|
| **0a. Look** | Hand-made two-room scene, Blender bake, WebGL card | Five lights dim and change colour smoothly on a low-end Android tablet and an iPad, and you'd want it on your wall |
| **0b. Capture** | Throwaway iOS app: three rooms, merge, frames with poses, one tagged light | Rooms align, frames arrive during a scan, tag lands within ~10 cm |
| **1. End to end** | Schema v1, real app with one storey, level 1 detail, AR tagging, scan archive with export; Blender on a computer, angled view; integration and card | Your own floor is live in HA from a real scan without hand-editing files, and can be re-rendered from the saved scan |
| **2. Phone only** | Metal renderer, one-tap publish, review and correction tools, partial re-render | Someone else completes it with no computer and no help, then changes a material later without rescanning |
| **3. Detail** | Matched materials, better furniture, multiple storeys, daylight that follows the sun | Visitors recognise the rooms |
| **4. Release** | TestFlight, HACS listing, App Store, more entity types | Several homes of different shapes scan successfully |
| **5. Android** | See below | — |

0a and 0b are independent. 0a goes first because it needs no iPhone or Mac. **If either fails,
stop and rethink before Phase 1.**

## 7. Android

There is no Android equivalent of RoomPlan: Google has an
[open feature request](https://github.com/google-ar/arcore-android-sdk/issues/1772) for one, and
ARCore offers only depth and plane data. Few Android phones have a LiDAR-class sensor. In order:

1. **Companion app:** sign in, retag lights and edit a home that was scanned on iOS.
2. **Guided capture:** the user taps room corners and openings in AR; ARCore supplies tracking.
3. **Automatic capture:** only if Google ships an API, or demand justifies custom depth work.

The schema, card and integration carry over unchanged. The capture app and renderer do not.

## 8. Main risks

| Risk | Response |
|---|---|
| Result looks generic rather than like *your* home | Phase 0a tests the look; sampled colours are in the MVP |
| Drift or failed merges in larger homes | One structure per storey, saves per room, manual alignment |
| RoomPlan errors: glass, mirrors, open-plan, odd walls | Correction tools are core scope, not polish |
| Phone rendering too slow or hot | Preview quality first, resume support, computer fallback |
| Wall tablet runs out of memory | Layer budget above; test on low-end Android (Chrome/WebView) and iPad (WebKit) from Phase 0a; card falls back to smaller layers |
| Old scans stop opening after an update | Versioned archive; keep sample archives as regression tests |
| Existing products close the gap | Check section 2 first; stay focused on browser output and open format |
| Interior imagery leaks | Local only, authenticated serving, no cloud by default |

## 9. Not in v1

Cloud accounts, live camera feeds in the scene, people tracking, Gaussian splats, non-LiDAR iPhones.

## 10. Decisions

| Question | Decision |
|---|---|
| Hardware | LiDAR device and a Mac with Xcode are available |
| Audience | Own house first, with possible public release. Avoid anything specific to one home |
| Views | Rotatable 3D, opening at the angled cutaway, with a button for the plan from above |
| Re-rendering | From a saved scan, at any time |
| Dashboard devices | Low-end Android tablets and iPads |
| Open source? | **Open.** Suggested: schema, card and integration open; app undecided. Needed before Phase 4 |

## 11. Next step

Open the demo on a low-end Android tablet and an iPad, run its tablet check, and decide whether the
look is worth continuing.

Run the [capture test](../ios/capture-test/README.md) again in one room, tagging lights twice during the scan,
to settle tagging and find what sets off the jumps.
