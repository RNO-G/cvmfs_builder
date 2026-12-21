#!/bin/bash
set -euo pipefail

# Build and check the index for one revision of the calibration database in the
# staging area, then copy that revision into cvmfs and publish it.
# Has to be run on the stratum zero machine.
#
#   deploy_calibration.sh <revision>      e.g. deploy_calibration.sh v0.0

if [ $# -ne 1 ]; then
    echo "Usage: $0 <revision>"
    exit 1
fi
REVISION="$1"

CVMFS_REPO="rnog.opensciencegrid.org"
STAGE_DIR="/home/rnog/staging/stage_calibration"
DESTDIR="/cvmfs/${CVMFS_REPO}/support_files/calibration/${REVISION}"
HERE="$(cd "$(dirname "$0")" && pwd)"

if [ ! -d "$STAGE_DIR/$REVISION" ]; then
    echo "[!] No revision found in $STAGE_DIR/$REVISION"
    exit 1
fi

# Writes index_<revision>.json. If it finds a problem it exits, and we stop before touching cvmfs.
echo "[+] Building and checking the index for $REVISION"
(cd "$STAGE_DIR" && python3 "$HERE/build_index.py" "$REVISION" --verify)

cvmfs_server transaction "$CVMFS_REPO"
# if anything fails from here on, throw the transaction away
trap 'echo "[!] Failed, aborting the cvmfs transaction"; cvmfs_server abort -f "$CVMFS_REPO"' EXIT

echo "[+] Copying $STAGE_DIR/$REVISION/ -> $DESTDIR/"
mkdir -p "$DESTDIR"
# rsync -a keeps the symlinks in the _uncertainties folders (scp -r doesn't)
rsync -a --delete --no-owner --no-group \
      --chmod=Du=rwx,Dgo=rx,Fu=rw,Fgo=r \
      "$STAGE_DIR/$REVISION/" "$DESTDIR/"

cvmfs_server publish "$CVMFS_REPO"
trap - EXIT
echo "[+] Published calibration $REVISION"
