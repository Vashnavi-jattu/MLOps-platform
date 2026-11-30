"""Download the UCI Iranian Churn dataset and verify its checksum.

Usage: python scripts/download_dataset.py [DESTINATION]

The default destination matches ``examples/mlops.yaml``. The dataset is
licensed CC BY 4.0 (see docs/dataset.md); it is downloaded rather than
committed so the repository does not redistribute it.
"""

import hashlib
import io
import ssl
import sys
import urllib.request
import zipfile
from pathlib import Path

SOURCE_URL = "https://archive.ics.uci.edu/static/public/563/iranian+churn+dataset.zip"
MEMBER_NAME = "Customer Churn.csv"
# SHA256 of the CSV published by UCI, recorded when MF-011 was implemented.
EXPECTED_SHA256 = "90d5fb6bd1630cd4de4b4d28fcf8b4cb92a8f6ab7484605b0799d47386f7dbe1"
DEFAULT_DESTINATION = Path("examples/data/iranian_churn.csv")


def _ssl_context() -> ssl.SSLContext:
    """Use certifi's CA bundle when available.

    The python.org macOS installer ships without system certificates until
    "Install Certificates.command" is run; certifi (installed with MLflow's
    dependencies) avoids that failure.
    """
    try:
        import certifi
    except ImportError:
        return ssl.create_default_context()
    return ssl.create_default_context(cafile=certifi.where())


def main(argv: list[str]) -> int:
    destination = Path(argv[1]) if len(argv) > 1 else DEFAULT_DESTINATION
    with urllib.request.urlopen(
        SOURCE_URL, timeout=60, context=_ssl_context()
    ) as response:
        archive = zipfile.ZipFile(io.BytesIO(response.read()))
    content = archive.read(MEMBER_NAME)
    digest = hashlib.sha256(content).hexdigest()
    if digest != EXPECTED_SHA256:
        print(
            f"error: checksum mismatch (expected {EXPECTED_SHA256}, got {digest}).",
            file=sys.stderr,
        )
        return 1
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(content)
    print(f"Saved {destination} ({len(content)} bytes, sha256 {digest})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
