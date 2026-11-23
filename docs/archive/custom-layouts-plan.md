# Custom clip layouts: plan

Implemented 23 November 2026 (not yet validated on real recordings). Claude Code owns implementation on branch `feature/custom-layouts` in both repositories (worktrees `ClipFarm-layouts` and `clipfarm-frontend-layouts`). Other agents work on other branches at the same time; nothing here touches `main` until the owner merges.

## Goal

The owner designs their own vertical layouts and uses them exactly like the built-in `fill`, `blur`, `react` and `stack`: as the workspace default, per recording, and in owner edits. A layout is data the renderer compiles, not code.

## Layout description (`CustomLayoutSpec`, version 1)

The canvas is the render profile's 1080 x 1920. All positions are canvas pixels, even integers, inside the canvas.

| Part | Fields |
|---|---|
| `background` | `kind`: `blur` (darkened blurred gameplay), `fill` (gameplay cropped to fill) or `color`; `color` (`#rrggbb`) when `kind` is `color` |
| `panels` | 1 to 4, drawn in order, later on top. Each: `source` (`gameplay`, `webcam`, or `region` with a normalized source rectangle, at least 3% per side), `frame` (`x`, `y`, `width`, `height`, at least 64 px per side), `fit` (`cover` crops to fill the frame, `contain` fits it whole), optional `border` (`width` 0-24 px, `color`) |
| `band` | Optional title band: `y`, `height` (40-400 px), `color` |
| `captions` | `centre_y`: where spoken captions sit (200-1800) |

`webcam` panels use the recording's webcam box, exactly like `react` and `stack`. A layout with a webcam panel and no usable webcam falls back to `fill`, as framed layouts do today. Region panels need no webcam evidence.

## Backend units

1. **Contract and renderer.** `features/processing/custom_layouts.py`: the pydantic spec, validation (bounds, sizes, colours, panel count) and `custom_render_filter(spec, source, framing)`, which compiles to one ffmpeg filter graph: background, then each panel cropped (webcam box, region or none), scaled by fit, bordered by padding, overlaid at its frame; then the band (`drawbox`) and the captions at `centre_y`. Built-in layouts keep their current filters unchanged.
2. **Storage and API.** Migration `021_custom_layouts.sql` (renumbered at merge if another branch claims 021): table `clip_layouts` (`id`, `name`, `spec` jsonb, timestamps, `deleted_at`). The `recording_scans.clip_layout` check and the workspace setting accept `custom:<id>` besides the built-ins. Routes: `GET/POST /v1/layouts`, `GET/POST/DELETE /v1/layouts/{id}`. Deleting a layout in use resets those preferences to the workspace default.
3. **Pipeline.** When a run's layout is chosen (`apply_clip_layout`), a `custom:<id>` preference loads the spec and copies it into the decision (`layout: "custom"`, `layout_spec`), so later edits to the layout never change a rendered or revisable clip. Owner edits re-render with the stored spec. Captions read `centre_y` from the spec.
4. **Preview.** `POST /v1/layouts/preview` renders one still PNG of a spec (no captions) from a frame of a chosen recording's clip source (the webcam preview artifact) or, without one, a generated test pattern. Bounded size and time; returned as an artifact-free image response.

## Frontend units

1. **Dev ports.** `vite.config.ts` and `server/gateway.ts` read `CLIPFARM_DEV_PORT` and `CLIPFARM_API_ORIGIN`, defaulting to today's 5173 and `http://127.0.0.1:8000`, so a second copy can run beside the owner's. The gateway allowlists the layout routes.
2. **Layouts in Settings.** A list of custom layouts and an editor: a 9:16 canvas over a real frame, panels dragged and resized with the pointer, a property panel (source, region drawn on the frame, fit, border), background, band, and a draggable caption line. Start from a blank layout or a copy of a built-in arrangement. "Render preview" shows the backend's exact still.
3. **Selectors.** The workspace default and the recording page's layout selector list custom layouts after the built-ins.

## Development environment

My copy never shares state with the owner's:

- Database: the same server, schema `layouts_dev` (DSN `options=-csearch_path=layouts_dev`), migrated on first start. The owner's `public` schema, jobs and settings are untouched.
- Artifacts and work files: a scratch folder, not the owner's artifact root.
- API: `uvicorn` on `127.0.0.1:8100`, API only (no scanner or worker, so it can never claim the owner's jobs). Rendering is verified through tests and the preview endpoint.
- Frontend: Vite on `127.0.0.1:5180`, its gateway pointed at `8100`.

## Verification

- Unit tests for spec validation and the compiled filter; an ffmpeg integration test rendering a synthetic source through a custom spec with a webcam panel, a region panel, a band and captions, checking output size and that the frame renders.
- Postgres-backed tests for the layout store, preference resolution and spec snapshotting (run where a test database is available).
- Frontend lint, types, unit tests and an e2e workflow: create a layout, move a panel, save, choose it for a recording.
- Screenshots of the editor at 1440 and 390.

## Out of scope

Rounded panel corners, animated layouts, text overlays other than captions and the title band, per-clip layout drawing during review, and sharing layouts between workspaces.
