"""Permissioned local input. Validation precedes atomic snapshot replacement."""

from hashlib import sha256
from pathlib import Path

from backend.impact_engine.identity import valid_isin
from backend.schemas.analytics import BenchmarkHistory, FinancialBundle
from backend.utils.files import atomic_write

MAX_BYTES = 32 * 1024 * 1024


def read_document(path: Path) -> bytes:
    with path.open("rb") as document:
        data = document.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError("Analytics document exceeds 32 MiB")
    return data


class LocalStore:
    def __init__(self, directory: Path):
        self.directory = directory

    def bundle_path(self, isin: str) -> Path:
        if not valid_isin(isin):
            raise ValueError("Invalid canonical ISIN checksum")
        return self.directory / f"{isin}.json"

    def load(self, isin: str) -> FinancialBundle | None:
        try:
            data = read_document(self.bundle_path(isin))
        except FileNotFoundError:
            return None
        bundle = FinancialBundle.model_validate_json(data)
        if bundle.security_id != isin:
            raise ValueError("Stored security identity does not match")
        return bundle

    def put(self, document: bytes) -> FinancialBundle:
        bundle = FinancialBundle.model_validate_json(document)
        path = self.bundle_path(bundle.security_id)
        atomic_write(path, bundle.model_dump_json().encode())
        return bundle

    def benchmark_path(self, key: str) -> Path:
        return self.directory / f"benchmark-{sha256(key.encode()).hexdigest()}.json"

    def benchmark(self, key: str) -> BenchmarkHistory | None:
        try:
            data = read_document(self.benchmark_path(key))
        except FileNotFoundError:
            return None
        history = BenchmarkHistory.model_validate_json(data)
        if history.instrument_key != key or history.interval != "1d":
            raise ValueError("Stored benchmark identity or frequency does not match")
        return history

    def put_benchmark(self, document: bytes) -> BenchmarkHistory:
        history = BenchmarkHistory.model_validate_json(document)
        if (
            not history.instrument_key.split("|", 1)[0].endswith("_INDEX")
            or history.interval != "1d"
        ):
            raise ValueError("Use daily candles for a benchmark index instrument")
        atomic_write(
            self.benchmark_path(history.instrument_key), history.model_dump_json().encode()
        )
        return history
