import hashlib
from pathlib import Path


def calculate_sha256(file_path: str | Path) -> str:
    """Calculate SHA-256 from the file's contents."""

    digest = hashlib.sha256()

    with Path(file_path).open("rb") as file:
        for chunk in iter(
            lambda: file.read(1024 * 1024),
            b"",
        ):
            digest.update(chunk)

    return digest.hexdigest()