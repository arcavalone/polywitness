"""One paired public credential, persisted by the desktop only."""

import json
import os
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path


@dataclass(frozen=True)
class Phone:
    rp: str
    id: str
    spki: str
    counter: int


class Store:
    def __init__(self, home):
        self.path = Path(home) / "phone.json"

    def load(self):
        try:
            with self.path.open("rb") as f:
                raw = f.read(8193)
        except FileNotFoundError:
            return None
        if len(raw) > 8192:
            raise ValueError("Invalid phone file")
        try:
            phone = Phone(**json.loads(raw))
        except (ValueError, TypeError, RecursionError) as exc:
            raise ValueError("Invalid phone record. Forget it and pair again.") from exc
        if (
            not all(
                type(v) is str and v and v.isascii() for v in (phone.rp, phone.id, phone.spki)
            )
            or type(phone.counter) is not int
            or not 0 <= phone.counter < 2**32
        ):
            raise ValueError("Invalid phone record")
        return phone

    def save(self, phone):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            dir=self.path.parent, delete=False, delete_on_close=False
        ) as f:
            try:
                f.write(json.dumps(asdict(phone)).encode())
                f.flush()
                os.fsync(f.fileno())
                f.close()
                os.replace(f.name, self.path)
            finally:
                f.close()
                Path(f.name).unlink(missing_ok=True)

    def delete(self):
        self.path.unlink(missing_ok=True)
