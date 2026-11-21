"""Private subprocess instrumentation around real media adapters for crash tests."""

import ctypes
import json
import os
import subprocess
import sys
import threading
import time
import types
from pathlib import Path
from typing import Any

from clip_factory.app.settings import ServiceSettings
from clip_factory.app.worker.supervisor import worker_once
from clip_factory.features.jobs import JobQueue, QueuePolicy
from clip_factory.features.processing import FFmpegRenderer, Transcript, WhisperTranscriber
from clip_factory.features.storage import FilesystemArtifactStore
from clip_factory.infrastructure.database import Database

FIXTURE_ENV = "CLIPFARM_NATIVE_RECOVERY_STAGE"
CHECKPOINT_ENV = "CLIPFARM_NATIVE_CHECKPOINT_ROOT"
MODE_ENV = "CLIPFARM_NATIVE_RECOVERY_MODE"
MODEL_ENV = "CLIPFARM_NATIVE_WHISPER_CACHE"
LEASE_SECONDS = 3
POLL_SECONDS = 0.01
CPU_CHECKPOINT_SECONDS = 0.10
PROCESS_ACCESS = 0x00100401
WAIT_TIMEOUT = 258
FILETIME_TICKS_PER_SECOND = 10_000_000


class _MemoryCounters(ctypes.Structure):
    _fields_ = [
        ("size", ctypes.c_uint32),
        ("page_faults", ctypes.c_uint32),
        ("peak_working_set", ctypes.c_size_t),
        ("working_set", ctypes.c_size_t),
        ("quota_peak_paged", ctypes.c_size_t),
        ("quota_paged", ctypes.c_size_t),
        ("quota_peak_nonpaged", ctypes.c_size_t),
        ("quota_nonpaged", ctypes.c_size_t),
        ("pagefile", ctypes.c_size_t),
        ("peak_pagefile", ctypes.c_size_t),
    ]


class ProcessProbe:
    def __init__(self, pid: int) -> None:
        self.kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        self.kernel.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
        self.kernel.OpenProcess.restype = ctypes.c_void_p
        self.kernel.GetProcessTimes.argtypes = [ctypes.c_void_p] + [ctypes.c_void_p] * 4
        self.kernel.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        self.kernel.TerminateProcess.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        self.kernel.CloseHandle.argtypes = [ctypes.c_void_p]
        self.handle = self.kernel.OpenProcess(PROCESS_ACCESS, False, pid)
        if not self.handle:
            raise ctypes.WinError(ctypes.get_last_error())

    def metrics(self) -> dict[str, float | int]:
        times = [ctypes.c_uint64() for _ in range(4)]
        if not self.kernel.GetProcessTimes(self.handle, *(ctypes.byref(value) for value in times)):
            raise ctypes.WinError(ctypes.get_last_error())
        memory = _MemoryCounters()
        memory.size = ctypes.sizeof(memory)
        psapi = ctypes.WinDLL("psapi", use_last_error=True)
        psapi.GetProcessMemoryInfo.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32]
        if not psapi.GetProcessMemoryInfo(self.handle, ctypes.byref(memory), memory.size):
            raise ctypes.WinError(ctypes.get_last_error())
        return {
            "cpu_seconds": (times[2].value + times[3].value) / FILETIME_TICKS_PER_SECOND,
            "peak_working_set_bytes": memory.peak_working_set,
        }

    def alive(self) -> bool:
        return bool(self.kernel.WaitForSingleObject(self.handle, 0) == WAIT_TIMEOUT)

    def wait(self, seconds: int) -> bool:
        return bool(self.kernel.WaitForSingleObject(self.handle, seconds * 1000) == 0)

    def close(self) -> None:
        if self.handle:
            self.kernel.CloseHandle(self.handle)
            self.handle = None

    def terminate(self) -> None:
        if self.alive():
            self.kernel.TerminateProcess(self.handle, 1)
            self.wait(10)


def publish(root: Path, name: str, data: dict[str, Any]) -> None:
    temporary = root / (name + ".tmp")
    temporary.write_text(json.dumps(data, default=str), encoding="utf-8")
    temporary.replace(root / name)


def observe_ffmpeg(root: Path, process: subprocess.Popen[Any], progress: Path) -> None:
    probe = ProcessProbe(process.pid)
    try:
        while process.poll() is None:
            text = progress.read_text(encoding="utf-8") if progress.exists() else ""
            frames = [
                int(line.split("=", 1)[1])
                for line in text.splitlines()
                if line.startswith("frame=")
            ]
            metrics = probe.metrics()
            if frames and max(frames) > 0 and metrics["cpu_seconds"] >= CPU_CHECKPOINT_SECONDS:
                publish(
                    root,
                    "checkpoint.json",
                    {
                        "kind": "ffmpeg_encoding",
                        "stage_pid": os.getpid(),
                        "native_pid": process.pid,
                        "encoded_frames": max(frames),
                        **metrics,
                    },
                )
                return
            time.sleep(POLL_SECONDS)
    finally:
        probe.close()


def render_stage(claim: dict[str, Any], source: Path, workspace: Path, root: Path) -> Path:
    original_popen = subprocess.Popen

    def observed_popen(command: list[str], *args: Any, **kwargs: Any) -> subprocess.Popen[Any]:
        if "-filter_complex" in command and os.environ[MODE_ENV] == "interrupt":
            progress = workspace / "native-progress.txt"
            command = [
                *command[:1],
                "-progress",
                str(progress.resolve()),
                "-stats_period",
                "0.1",
                *command[1:],
            ]
            command.insert(command.index("-i"), "-re")
            process = original_popen(command, *args, **kwargs)
            threading.Thread(
                target=observe_ffmpeg, args=(root, process, progress), daemon=True
            ).start()
            return process
        return original_popen(command, *args, **kwargs)

    subprocess.Popen = observed_popen  # type: ignore[misc,assignment]
    try:
        return FFmpegRenderer().render(
            source,
            Transcript(
                source_digest=claim["source_metadata"]["media_artifact_id"],
                producer="native-recovery",
                words=[],
            ),
            0,
            12000,
            "Native recovery fixture",
            "fill",
            workspace / "render",
        )
    finally:
        subprocess.Popen = original_popen


class ObservedNativeModel:
    def __init__(self, target: Any, root: Path) -> None:
        self.target = target
        self.root = root

    def __getattr__(self, name: str) -> Any:
        return getattr(self.target, name)

    def generate(self, *args: Any, **kwargs: Any) -> Any:
        active = threading.Event()
        active.set()
        call_id = time.monotonic_ns()

        def observe() -> None:
            probe = ProcessProbe(os.getpid())
            try:
                baseline = probe.metrics()["cpu_seconds"]
                while active.is_set():
                    metrics = probe.metrics()
                    if (
                        metrics["cpu_seconds"] - baseline >= CPU_CHECKPOINT_SECONDS
                        and active.is_set()
                    ):
                        payload = {
                            "kind": "ctranslate2_generate_in_flight",
                            "stage_pid": os.getpid(),
                            "native_pid": os.getpid(),
                            "call_id": call_id,
                            "native_method": "ctranslate2.models.Whisper.generate",
                            "cpu_seconds_since_call_entry": metrics["cpu_seconds"] - baseline,
                            "method_returned": False,
                            **metrics,
                        }
                        publish(self.root, "inference-active.json", payload)
                        publish(self.root, "checkpoint.json", payload)
                        return
                    time.sleep(POLL_SECONDS)
            finally:
                probe.close()

        monitor = threading.Thread(target=observe, daemon=True)
        monitor.start()
        try:
            return self.target.generate(*args, **kwargs)
        finally:
            active.clear()
            monitor.join(timeout=2)
            active_path = self.root / "inference-active.json"
            if active_path.exists():
                active_path.unlink()


def transcribe_stage(source: Path, workspace: Path, root: Path) -> Path:
    from faster_whisper import WhisperModel

    model = WhisperModel(
        os.environ[MODEL_ENV], device="cpu", compute_type="int8", cpu_threads=2, num_workers=1
    )
    if os.environ[MODE_ENV] == "interrupt":
        model.model = ObservedNativeModel(model.model, root)
    transcriber = WhisperTranscriber()
    transcriber._model = model
    transcript = transcriber.transcribe(source, workspace / "uncached-transcripts")
    output = workspace / "transcript.json"
    output.write_text(transcript.model_dump_json(), encoding="utf-8")
    return output


def stage_main() -> None:
    claim_path = Path(sys.argv[1])
    claim = json.loads(claim_path.read_text(encoding="utf-8"))
    workspace = claim_path.parent
    root = Path(os.environ[CHECKPOINT_ENV])
    publish(root, "claim.json", claim)
    publish(root, "stage.json", {"pid": os.getpid()})
    settings = ServiceSettings.from_env()
    store = FilesystemArtifactStore(settings.artifact_root, settings.storage_limit_bytes)
    source = store.path_for(claim["source_metadata"]["media_artifact_id"])
    output = (
        render_stage(claim, source, workspace, root)
        if claim["snapshot"]["native_case"] == "ffmpeg"
        else transcribe_stage(source, workspace, root)
    )
    artifact_id = store.put_file(output)
    result = {"recovered_artifact_id": artifact_id}
    artifact = {"id": artifact_id, "size_bytes": output.stat().st_size, "kind": "native-result"}
    if claim["stage"] == "render":
        result.update(clip_artifact_id=artifact_id, decision={}, technical={"real_ffmpeg": True})
    publish(
        workspace, "outcome.json", {"result": result, "artifacts": [artifact], "next_stage": None}
    )


def install() -> None:
    module = types.ModuleType("clip_factory.app.worker.entry")
    module.main = stage_main  # type: ignore[attr-defined]
    sys.modules[module.__name__] = module


def main() -> None:
    root = Path(sys.argv[1]).resolve()
    os.environ[FIXTURE_ENV] = "1"
    settings = ServiceSettings(
        database_url=os.environ["CLIPFARM_TEST_DATABASE_URL"],
        artifact_root=root / "store",
        work_root=root / "work",
        heartbeat_seconds=0.1,
        stage_timeout_seconds=180,
    )
    database = Database(settings.database_url)
    try:
        queue = JobQueue(database, QueuePolicy(lease_seconds=LEASE_SECONDS))
        worker_once(queue, settings, "native-processing-supervisor")
    finally:
        database.close()


if __name__ == "__main__":
    main()
