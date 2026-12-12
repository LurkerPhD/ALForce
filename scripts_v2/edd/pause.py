"""Legacy file-based cooperative stop requests and repair cursor (TEST-ONLY).

Under Temporal orchestration (P8), production stop/resume uses Temporal
``request_stop`` signals (``alforce_cli.py stop`` / ``edd_loop.py stop``) and
durable unit checkpoints in ``.alforce/state.db``.  ``PauseControl`` and
``RepairCursor`` have zero production CLI callers and are retained only for
direct unit tests of the underlying business modules.
"""

import json
from dataclasses import asdict, dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile

from alcorpora.verify import log
from alcorpora.verify.log import Action

from .mod import NEXT, PAUSED


@dataclass(frozen=True)
class RepairCursor:
    head: str
    mode: str
    key: str
    stem: str
    baseline: bool
    fail_status: str
    entry_id: str


class PauseControl:
    def __init__(self, target_dir: Path):
        self.request_path = target_dir / 'edd.stop-request'
        self.repair_path = target_dir / 'edd.paused-repair.json'

    def request(self) -> None:
        self.request_path.touch()

    def requested(self) -> bool:
        return self.request_path.is_file()

    def acknowledge(self) -> None:
        self.request_path.unlink(missing_ok=True)

    def read_repair(self) -> RepairCursor | None:
        try:
            payload = self.repair_path.read_text(encoding='utf-8')
        except FileNotFoundError:
            return None
        return RepairCursor(**json.loads(payload))

    def save_repair(self, cursor: RepairCursor) -> None:
        with NamedTemporaryFile(mode='w', encoding='utf-8',
                                dir=self.repair_path.parent, delete=False) as out:
            temp = Path(out.name)
            try:
                json.dump(asdict(cursor), out)
                out.flush()
                temp.replace(self.repair_path)
            finally:
                temp.unlink(missing_ok=True)

    def finish_repair(self) -> None:
        self.repair_path.unlink(missing_ok=True)


def requested(ctx) -> bool:
    control = getattr(ctx, 'pause', None)
    return control is not None and control.requested()


def checkpoint(ctx, boundary: str) -> str:
    if requested(ctx):
        log.action(f"EDD pause checkpoint: {boundary}", action=Action.INFO)
        return PAUSED
    return NEXT
