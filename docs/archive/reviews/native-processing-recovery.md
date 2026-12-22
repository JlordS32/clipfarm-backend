# Native media processing recovery evidence

> Archived historical document. It may describe superseded behavior or old acceptance status. Use [active documentation](../../README.md) for current instructions.


Date: 21 November 2026, Australia/Sydney. Scope: bounded saved-source P0-P4 engineering checks.

The [native processing recovery tests](../../../tests/worker/test_native_processing_recovery.py) interrupt real FFmpeg encoding and cached small Whisper CPU inference through the existing `worker_once`, `StageProcess`, stage bootstrap, Windows Job Objects and PostgreSQL queue. The [private fixture](../../../tests/worker/native_stage_fixture.py) substitutes only the stage entry orchestration in generated test subprocesses. Production modules are unchanged by these tests.

## What the checkpoints establish

- FFmpeg uses the real `FFmpegRenderer` against a generated 12-second video with audio. Test instrumentation adds a progress file and real-time input pacing to make the interruption observable. The checkpoint requires an actual FFmpeg child process, at least one encoded frame, measured CPU time, and an unsignaled process handle. Restart removes the input pacing and runs the real renderer and its decode/dimension/duration/audio validation.
- Whisper uses the real `WhisperTranscriber` and faster-whisper/CTranslate2 with the existing 100-second public speech fixture. The model comes from an already cached small snapshot; the test checks required files before execution, supplies the local model path, sets offline environment flags, and limits inference to two CPU threads. A wrapper observes the underlying native `generate` call while it has not returned and requires at least 0.10 additional process CPU seconds. The inference runs inside the stage interpreter with native CPU threads; it is not a separate Whisper executable. Its checkpoint therefore differs from the external FFmpeg process checkpoint.
- Both checkpoints precede supervisor hard termination through `Popen.kill()`. Preopened Windows process handles must become signaled for the actual stage interpreter and, for FFmpeg, its native encoder child. The test does not call the supervisor's lifetime Job Object close method to manufacture the crash.

The interrupted attempt cannot register a winning artifact or clip revision. The same source artifact and provenance remain registered. Actual lease expiry permits a new token and incremented attempt count; the old completion token is rejected. A fresh supervisor then repeats the real adapter, finishes successfully and registers its output. Editorial model-service invocations remain empty.

## Bounds and prerequisites

These tests require native Windows, installed FFmpeg, and an explicit disposable `CLIPFARM_TEST_DATABASE_URL`. The Whisper test additionally requires `CLIPFARM_TEST_WHISPER=true`, cached small weights and the existing permitted local speech fixture. Missing weights or source cause a skip, never a download. Baseline discovery without the opt-in does not perform Whisper inference.

The checkpoint deadline is 90 seconds, the restart deadline is 180 seconds, native process termination is bounded to 15 seconds, and lease reclamation is bounded to 10 seconds. Each test uses an isolated PostgreSQL schema and temporary artifact/work directories, with process termination and handle cleanup registered before directory cleanup.

With the private database environment already configured and the Whisper opt-in explicitly set:

```powershell
uv run python -m unittest discover -s tests -p test_native_processing_recovery.py -v
```

## Observed bounded run

Both opt-in native tests passed together in 55.505 seconds. The cached model binary was present before execution at 483,546,902 bytes. No model download or authenticated model-service call occurred. The restarted transcription returned nonempty speech words with the original source digest; its source credit identifies IShowSpeed and the public upload URL.

| Case | Native checkpoint | CPU observed at checkpoint | Native process peak working set at checkpoint | Crash/restart case wall time |
|---|---|---|---|---|
| FFmpeg | Encoder process alive after 2 encoded frames | 1.3125 cumulative CPU seconds | 825,192,448 bytes | 11.625 seconds |
| Whisper small CPU int8 | Native `generate` call had not returned | 0.109375 CPU seconds since call entry; 20.875 cumulative stage CPU seconds | 738,234,368 bytes | 42.938 seconds |

A previous complete two-test run took 77.489 seconds. These observations show bounded recovery under the measured conditions; timing variation and cache warmth prevent treating them as steady-state throughput estimates. Both completed runs included process/handle cleanup and isolated-schema removal.

## Limits

This is bounded fault injection around real media adapters, not an unattended pilot. The fixture replaces stage entry orchestration to expose native checkpoints; it does not establish every production preparation/editorial/render transition. It makes no semantic-quality or owner-approval claim, performs no authenticated editorial calls, downloads no source/model, and implements no live observer or capture lifecycle.

Checkpoint CPU measurements are cumulative process CPU time, including normal instrumentation overhead. Windows peak working set is measured at the checkpoint for the observed native process; it is not the aggregate peak RAM of the whole application or a sustained-capacity estimate. This run does not establish 24-hour resource stability, P5-P7 acceptance, or production readiness.
