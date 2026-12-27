"""Check repository-relative links without network access."""

import re
from pathlib import Path
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parents[2]


def test_local_document_links():
    files = [*ROOT.glob("*.md"), *(ROOT / "docs").rglob("*.md"), *(ROOT / "examples").rglob("*.md")]
    for file in files:
        for target in re.findall(r"\[[^\]]*\]\(([^)\s]+)\)", file.read_text("utf-8")):
            link = urlsplit(target)
            if link.scheme or link.netloc or not link.path:
                continue
            path = (file.parent / unquote(link.path)).resolve()
            assert path.is_relative_to(ROOT) and path.exists(), f"{file.name} -> {target}"
