import json
from pathlib import Path


class DatasetError(Exception):
    """Raised when a dataset file is missing, malformed, or fails schema validation."""


def load_dataset(
    path: str,
    required_fields: list[str],
    *,
    max_records: int = 100_000,
    max_line_chars: int = 1_048_576,
    max_total_chars: int = 32 * 1024 * 1024,
) -> list[dict]:
    """Limit nonblank records and decoded characters, excluding line endings."""
    for name, limit in (
        ("max_records", max_records),
        ("max_line_chars", max_line_chars),
        ("max_total_chars", max_total_chars),
    ):
        if type(limit) is not int or limit <= 0:
            raise ValueError(f"{name} must be a positive integer")

    file_path = Path(path)
    if not file_path.is_file():
        raise DatasetError(f"Dataset not found: {path}")

    cases = []
    total_chars = 0
    with file_path.open(encoding="utf-8") as f:
        # Universal newlines normalize CRLF to one character.
        lines = iter(lambda: f.readline(max_line_chars + 1), "")
        for line_number, line in enumerate(lines, start=1):
            length = len(line) - int(line.endswith("\n"))
            if length > max_line_chars:
                raise DatasetError(f"{path}:{line_number}: line exceeds {max_line_chars} characters")
            total_chars += length
            if total_chars > max_total_chars:
                raise DatasetError(f"{path}:{line_number}: dataset exceeds {max_total_chars} characters")
            line = line.strip()
            if not line:
                continue
            if len(cases) >= max_records:
                raise DatasetError(f"{path}:{line_number}: dataset exceeds {max_records} records")

            try:
                case = json.loads(line)
            except json.JSONDecodeError as exc:
                raise DatasetError(f"{path}:{line_number}: invalid JSON ({exc})") from exc

            if not isinstance(case, dict):
                raise DatasetError(f"{path}:{line_number}: expected a JSON object")
            missing = [field for field in required_fields if field not in case]
            if missing:
                raise DatasetError(f"{path}:{line_number}: missing required field(s) {missing}")

            cases.append(case)

    return cases
