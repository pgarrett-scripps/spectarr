# SDRF tables

SDRF is the HUPO-PSI format that describes the samples and runs of a proteomics dataset. Spectarr has no separate SDRF file to keep up to date. Runs, samples and the links between them hold the values, and every table is written from them.

| Values | Kept in |
|---|---|
| `characteristics[...]` | the sample |
| `comment[...]`, `technology type`, `assay name` | the run |
| `factor value[...]`, label, and comments that differ between the samples of one run | the link between run and sample |
| `comment[data file]` | the file itself, never edited |

Instrument, acquisition date and method come from the original file when nobody gave them. A given value always wins. Clear the cell to use the value from the file again.

## Importing

An SDRF file fills in the runs whose file names match `comment[data file]`. Folders, capital letters and `.gz` or `.zip` endings do not matter. If no name matches, the name without its ending is tried. `assay name` only decides between runs with the same file name, or when the row names no file. A row that still fits several runs is not used. Import into one experiment when a project has files with the same name.

- Several files can be imported, for example one per dataset. Importing never clears values, never touches runs that the file does not name, and keeps channels of a labeled run that it does not describe.
- Rows without a file wait, and fill in the run when it arrives. They never replace values that the run already has.
- The dataset of a sample is its accession in `comment[proteomexchange accession number]` or in the name of the SDRF file, or else the name of that file. Samples of two datasets with the same name stay two samples. A table that contains both shows `Sample 1 (PXD000001)`.

## Reading

| Task | Request |
|---|---|
| Table of a project or experiment | `GET /api/v1/projects/{id}/sdrf?experiment_id=...` |
| Download it | `GET /api/v1/projects/{id}/sdrf/export?experiment_id=...` |
| Download any runs | `POST /api/v1/runs/sdrf` with `run_ids` |
| Save edited rows | `PUT /api/v1/projects/{id}/sdrf` with `columns` and `rows` of `run_id`, `sample_id` and `values` |

Saving changes only the runs that are in the request. Send `run_id` and `sample_id` back as they came. A row that names another existing sample links the run to it and does not change that sample. Downloads use the original file names, which are also the names that `spectarr get` and `spectarr link` use. `samples.sdrf.tsv` in the project folder of the library uses the file names in that folder.
