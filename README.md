# ha-scan-to-floorplan

Scan a home with an iPhone and turn it into a Home Assistant floor plan with live lighting.

Early days: there is a [plan](docs/PLAN.md) and a lighting demo with a made-up home. A test app
for the scanning side is ready to try on a device. The card has not been tried inside Home Assistant.

## Try the demo

Needs Node.js 20 or later.

```sh
cd card
npm install
npm run demo
```

Open one of the addresses it prints, from this computer or from a tablet on the same network. Run the
**Tablet check** there to see how that device copes with 5 and 30 lights.

## How it works

`tools/bake` renders a scene once per light, with everything else off. Light adds up, so the card
rebuilds any mix of brightness and colour by adding those layers together on the GPU. In the 3D view
the layers are stored on the model's surfaces, so it can be turned without rendering again.

| Folder | Contents |
|---|---|
| `schema/` | The scene format and a sample home |
| `tools/bake/` | Blender renderer: scene in, layers out |
| `card/` | Dashboard card (`scan-floorplan-card`) and demo |
| `ios/capture-test/` | [Test app](ios/capture-test/README.md) for scanning with an iPhone or iPad |

## Render the sample again

Needs Python 3.13, the version Blender's package is built for. About 20 minutes on four CPU cores.

```sh
python3.13 -m venv .venv
.venv/bin/pip install -r tools/bake/requirements.txt
.venv/bin/python tools/bake/bake.py schema/samples/two-room.json card/demo/home --view orbit --samples 128
.venv/bin/python tools/bake/bake.py schema/samples/two-room.json card/demo/home --view angled --samples 96 --width 1400
```

For a quick look, use `--samples 8`.

## Tests

```sh
cd card
npm run check         # types
npm test              # unit
npm run test:browser  # needs Playwright and Chromium
```

See [CONTRIBUTING.md](CONTRIBUTING.md) for branch, commit and version rules.
