# The calibration database

The detector descriptions (NuRadioReco detector JSON files) live outside the software
versions, in `/cvmfs/rnog.opensciencegrid.org/support_files/calibration/<revision>/`
(for example `v0.0`). Each revision has an index file, `index_<revision>.json`, that says
which files are valid for which station and time. RNOGProc reads that index to pick
the detector description.

## Deploying a revision

Put the revision in the staging area (`/home/rnog/staging/stage_calibration/<revision>/`),
then on the stratum zero machine run:
```
bash deploy_calibration.sh v0.0
```
That builds and checks the index (stopping before cvmfs if there's a problem), then does
the transaction, copy, and publish steps below, and aborts the transaction if anything
fails partway through.

## Building the index by hand

`build_index.py` writes and checks that index. It only needs plain python3,
not the RNO-G software. Run it on the stratum zero machine, in the staging copy
(`/home/rnog/staging/stage_calibration`), on the revision folder:
```
cd /home/rnog/staging/stage_calibration
python3 <path to cvmfs_builder>/support_files/build_index.py v0.0 --verify
```
Without `--verify` it only reads the calibrated file in each window, which is quicker.
If it finds a problem it lists it and doesn't write the index.
The docstring at the top of the script describes the folder layout it expects.

## Copying it into cvmfs by hand

Copy the revision into cvmfs inside a transaction (see "What deploying does by hand"
in the main README):
```
cvmfs_server transaction rnog.opensciencegrid.org
rsync -a --delete --no-owner --no-group \
      --chmod=Du=rwx,Dgo=rx,Fu=rw,Fgo=r \
      /home/rnog/staging/stage_calibration/v0.0/ \
      /cvmfs/rnog.opensciencegrid.org/support_files/calibration/v0.0/
cvmfs_server publish rnog.opensciencegrid.org
```
Use `rsync -a`, not `scp -r`, which doesn't keep the symlinks in the `_uncertainties` folders.
