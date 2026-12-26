# machopo: the time that is compiled in, for GN: that of the commit built. What
# Chromium's build has for it reads Chrome's version on Windows.

from pathlib import Path

print((Path(__file__).resolve().parents[1] / "build/util/LASTCHANGE.committime").read_text().strip())
