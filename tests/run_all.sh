#!/bin/sh
# Every test of this repository that needs no browser.
#   PYTHON=...       interpreter (default python3)
#   PYTHONS="..."    further interpreters
#   VL3D_ROOT=...    Layout 3D Viewer checkout: also the tests that compare with it, and its example layouts (optional)
#   REQUIRE_PACKS=1  fail instead of leaving out what needs a feature pack that is not installed
set -e
cd "$(dirname "$0")/.."
export PYTHONDONTWRITEBYTECODE=1
export VL3D_EXAMPLES="${VL3D_EXAMPLES:-${VL3D_ROOT:+$VL3D_ROOT/examples}}"
PYTHON=${PYTHON:-python3}
export VL3D_PYTHON="${VL3D_PYTHON:-$PYTHON}"
status=0
for interp in "$PYTHON" $PYTHONS; do
  echo "== $("$interp" -c 'import sys, numpy; print("Python %d.%d.%d" % sys.version_info[:3], "numpy", numpy.__version__)')"
  "$interp" -m tests.harness || status=1
done
if ls tests/*.test.mjs >/dev/null 2>&1; then
  if command -v "${NODE:-node}" >/dev/null 2>&1; then
    "${NODE:-node}" --test tests/*.test.mjs || status=1
  else
    echo "== node not found: the tests of the plugin are left out"
  fi
fi
exit $status
