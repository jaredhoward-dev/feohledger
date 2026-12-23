"""The top-level domains that exist, from IANA's published list.

``app/assets/iana/tlds-alpha-by-domain.txt`` is a byte-for-byte copy of
https://data.iana.org/TLD/tlds-alpha-by-domain.txt; its first line carries the
version and date. Nothing reads the network at run time. To refresh it, from
``backend/``::

    curl -fsS -o app/assets/iana/tlds-alpha-by-domain.txt \\
        https://data.iana.org/TLD/tlds-alpha-by-domain.txt

A stale copy misses only domains added since (decisions §881).
"""

from __future__ import annotations

import unicodedata
from functools import lru_cache
from pathlib import Path

TLD_FILE = Path(__file__).resolve().parents[1] / "assets" / "iana" / "tlds-alpha-by-domain.txt"


@lru_cache(maxsize=1)
def top_level_domains() -> frozenset[str]:
    """Every top-level domain, NFKC-folded and case-folded: the ASCII ones,
    and each internationalised one both as ``xn--`` and in its own script."""
    known: set[str] = set()
    for line in TLD_FILE.read_text(encoding="ascii").splitlines():
        tld = line.strip().lower()
        if not tld or tld.startswith("#"):
            continue
        known.add(tld)
        if tld.startswith("xn--"):
            native = tld[4:].encode("ascii").decode("punycode")
            known.add(unicodedata.normalize("NFKC", native).casefold())
    return frozenset(known)
