# Source-window bounds shared by capture, detection, imports, processing and evaluation.
SOURCE_WINDOW_MAX_MS = 120_000
EDITOR_CLIP_MAX_MS = 60_000
SIGNAL_EVIDENCE_MAX_BYTES = 16_384
# The model choice that means no AI editor: picks render exactly as chosen, with no model call at any stage.
# Shared by scans, imports, the queue and the pipeline.
NO_EDITOR_MODEL = "as-picked"
