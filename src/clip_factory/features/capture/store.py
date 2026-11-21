from pathlib import Path

from clip_factory.infrastructure.database import Database

from .contracts import CapturePolicy
from .fencing import LeaseFence, SessionLedger
from .retention import CaptureRetention
from .segment_store import SegmentStore
from .window_store import WindowStore


class CaptureStore:
    """Composes the focused capture stores that share one managed root, policy and lease fence."""

    def __init__(
        self,
        database: Database,
        root: Path,
        policy: CapturePolicy,
        fence: LeaseFence,
        ledger: SessionLedger,
    ) -> None:
        self.root = root.resolve()
        self.policy = policy
        self.segments = SegmentStore(database, self.root, policy, fence)
        self.windows = WindowStore(database, self.segments, policy, fence)
        self.retention = CaptureRetention(database, self.root, policy, fence, ledger)
