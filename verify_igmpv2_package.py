"""Check the release scripts against the bundled SHA-256 manifest."""

from hashlib import sha256
import re


MANIFEST = "SHA256SUMS"
SCRIPTS = ("manage.py", "udr7_vdf_igmpv2_workaround.py", "verify_igmpv2_package.py")


def verify_scripts(directory):
    lines = (directory / MANIFEST).read_text(encoding="ascii").splitlines()
    expected = {}
    for line in lines:
        entry = re.fullmatch(r"([0-9a-f]{64}) \*([a-z0-9_]+\.py)", line)
        if not entry or entry[2] not in SCRIPTS or entry[2] in expected:
            raise ValueError(f"Invalid {MANIFEST}; use an unmodified copy of the package.")
        expected[entry[2]] = entry[1]
    if expected.keys() != set(SCRIPTS):
        raise ValueError(f"Incomplete {MANIFEST}; use an unmodified copy of the package.")
    for name in SCRIPTS:
        if sha256((directory / name).read_bytes()).hexdigest() != expected[name]:
            raise ValueError(f"SHA-256 mismatch for {name}; use an unmodified copy of the package.")
