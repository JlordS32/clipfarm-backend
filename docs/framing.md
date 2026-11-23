# Automatic webcam framing

Implemented 21 November 2026 for bounded saved-source processing. The estimator is replaceable through the FramingEstimator and FaceDetector protocols; its output is a typed, source-bound FramingPlan.

```mermaid
flowchart LR
    S[Immutable source] --> F[Timestamped sampled frames]
    F --> C[Conservative face consensus]
    C --> P[Framing proposal or explicit fallback]
    P --> E[Editorial layout proposal]
    E --> V[Source and evidence validation]
    V --> R[Fixed native FFmpeg renderer]
    R --> A[Sampled preview and owner review]
```

Preparation samples at most 12 frames. The CPU OpenCV Haar adapter looks for a stable single edge-face region across distinct actual timestamps, with named support, overlap, size and temporal policies. It does not identify a person or establish that every detected face is a webcam. Confidence means heuristic agreement, not probability. Multiple faces, uncertain/moving regions, unreadable samples or insufficient coverage produce an explicit blur fallback.

**Estimator v2 (`opencv-haar-persistent-edge-v2`, 22 November 2026).** v1 required exactly one face in every sampled frame, so game characters or a single false detection rejected nearly every streamer source (all six recent development clips fell back, with the webcam found in 10-12 of 12 frames). v2 picks the candidate edge face matched in the most frames and ignores other faces; a second region persisting as strongly is still `multiple_faces_ambiguous`. Frames whose face drifts off the consensus (head movement inside the webcam) count as unmatched, the 80% support, first/last coverage, stability, crop-size and 0.7 confidence gates are unchanged, and confidence uses the median overlap rather than the worst frame. Against the same six sources, two now produce a left-edge webcam crop that renders correctly in `react` and `stack`; four still fall back (face found in too few frames, not in the first or last sample, or low consensus). Plans record the estimator ID; clips prepared before v2 keep their stored v1 verdict. Jobs run with the estimator recorded in their snapshot, so v1 (`legacy_estimator.py`, unchanged) stays registered beside v2: an API process started before the upgrade stamps v1 on new jobs, and without it the worker failed every prepare stage with `Unsupported pipeline component`. Retire an estimator ID only after no queued or retryable job records it.

**Estimator v3 (`opencv-yunet-webcam-box-v3`, 23 November 2026).** The crop is the webcam overlay box, not a rectangle guessed around a face. v3 is adapted from `scripts/facecam.py` in gtavi-claudecode (MIT; see [third-party notices](../THIRD_PARTY_NOTICES.md)):

- **Seed.** The YuNet face detector (OpenCV Model Zoo, MIT) runs on the sampled frames; the face cluster present at the same spot in at least half of them is the streamer. The model is downloaded once to `~/.clipfarm/models` (or `CLIPFARM_MODEL_ROOT`), pinned by SHA-256 and never committed; if it is missing or altered, framing falls back to blur instead of failing the job.
- **Box.** From the face outward, each side moves to the strongest long straight line in a median of the frames' edge maps (the cam border never moves; gameplay edges average out). A side with no line but near the screen edge is docked to it. Each side is then snapped onto the border using the colour step and the change in motion across it, and the box must hold the face and stay between 8% and 60% of the frame.
- **Memory.** Webcams do not move within a stream, so boxes v3 found for the same creator on recent clips are offered again. A clip with no visible face (an empty chair) reuses one when its border shows in the median frame.
- **Acceptance.** Any candidate must show its border in the median frame, then in at least 80% of frames individually (or with the streamer's face inside it). Evidence frames record `webcam_border`, which the plan contract now counts as support with or without a face. v1 and v2 stay registered for jobs recorded with them.

On the 12 most recent development sources, v3 supported 9 (Kai Cenat, IShowSpeed and Typical Gamer cams, including an empty-chair clip through memory), with every crop on the cam; one Kai Cenat crop was slightly tighter than the cam. Three clips from one older SpeedUniverse stream fall back: the face is found, but growing never reaches a clean box there, so no box is remembered for that layout yet.

**Recording webcam box (23 November 2026).** A streamer's cam does not move within a stream, so the box is found once per recording and applied to every clip of it. The first v3 box found for any clip becomes the recording's `detected` box; when detection never finds one, the owner draws it on the recording page and it is stored as `owner`. Clips prepared afterwards skip estimation and use the recording's box (`recording-webcam-box-v1`, evidence `recording_box` on every sampled frame). Clips prepared earlier get it in their edit inputs and next edit render; an owner's box replaces a clip's own, and a detected box fills in only where the clip found none. Clips imported outside a recording keep per-clip estimation with the creator's remembered boxes.


A supported plan carries source digest/dimensions, normalized rectangle, producer, policy evidence and reasons. Preparation validates it before publishing packets. Its IDs/timestamps must match an immutable source-frame reference catalog, which is preserved when preview attachments are filtered. The editorial agent may choose react only with supported, matching evidence; it cannot invent coordinates or filter expressions.

The react profile stacks a webcam panel above a full-scene gameplay panel with a blurred background. The renderer revalidates the plan, hashes the actual source, checks dimensions and converts bounded normalized coordinates into aligned integers. Blur and fill remain supported. This is static sampled-region estimation, not continuous webcam tracking; unsampled changes can be missed.

The stack profile uses the same validated crop: a 700px webcam panel, a 180px white band holding the clip title, and gameplay scaled to fill the remaining 1040px, under grouped word-highlight captions.

A custom layout's `webcam` panels use the same validated crop. Without supported framing, a custom layout that needs the webcam falls back to the unframed layout, as react and stack do; `gameplay` and owner-drawn `region` panels need no framing.

## Verification

Fifteen estimator/contract tests cover stable and missing faces, multiple faces, scene changes, source/aspect mistakes, duplicate timestamps and invalid nested values. Native layout tests verify camera/gameplay panel colors, full decoding/audio/dimensions, wrong-source rejection and refusal of fabricated framing evidence.

A native stationary camera-panel fixture derived from a public development frame produced supported Haar consensus with approximately 0.966 heuristic agreement and a valid reaction render. It is explicitly synthetic engineering footage, not a highlight. Both real development recordings returned conservative fallback because of ambiguous or unsupported faces; the original owner-reviewed clip is unchanged. The fixture and plans remain under ignored output/engineering/framing.

One bounded real subscription-backed preview checked compatibility with the new framing packet and react schema. It rejected the synthetic fixture as a highlight, as expected. This call is a diagnostic, not owner approval or evidence of general highlight quality. Automated tests make no model-service calls.

The lock uses opencv-python-headless 4.14.0.94 with bundled classifier data. The dependency declaration stays below 5 because the locally checked 5.1 distribution lacked the required bundled classifier. No classifier is downloaded at runtime and no GUI library is needed. Pipeline snapshots record the framing producer, thresholds and package version; old snapshots fail explicitly instead of silently changing behavior.

To substitute a later model, implement FaceDetector or FramingEstimator, wire it in application composition, choose a versioned producer ID and repeat the same contract/evaluation checks. Do not relax source/evidence validation or silently promote an algorithm based on activity scores.
