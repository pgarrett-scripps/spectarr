# Spectarr 0.9.0

Spectarr 0.9.0 describes every run on its own, so people and agents find it by organism, tissue or condition without opening files or tables.

- **Datasets:** give a run an ID such as `PXD070049`, and Spectarr gets its published description from PRIDE.
- **Set values** on any selection of runs, on the website, with `spectarr set`, or as an agent. Your value wins, and the published one and the one from the file stay visible.
- **SDRF** is a download for any selection of runs, in version 2.0.0, checked with the official validator.

Samples, the project SDRF table and the repository package are gone. See `describing-runs.md`.

## Upgrading

Replace `compose.yaml`. If your `.env` sets `SPECTARR_LIBRARY_FILENAME_TEMPLATE`, remove `{sample_name}` from it. Files that are already in the library keep their names.

Existing project SDRF tables are deleted. Dataset IDs come from what agents and PRIDE downloads recorded, and from experiments that are named after one dataset. PRIDE is then asked in the background, one dataset at a time.

## Operational limits

The limits in the 0.5.0 release notes still apply. Vendor reading was tested on real Thermo RAW, Bruker timsTOF and SCIEX `.wiff` files. Only PRIDE is asked for SDRF files. For other repositories, upload the file yourself.
