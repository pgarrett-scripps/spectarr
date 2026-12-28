# Describe runs

Spectarr keeps three descriptions of each run. They never overwrite each other. The first one that has a value wins, and the run page shows where each value comes from.

1. **You**: what a person or an agent set.
2. **SDRF**: the rows for this file in the SDRF file of the run's dataset.
3. **File**: the instrument, method and date that Spectarr read from the original file.

Projects and experiments are only folders. Moving a run changes nothing about it.

## Datasets

Give a run a dataset ID, such as `PXD000001`, and Spectarr gets the title and the SDRF files from PRIDE. Runs are matched to rows by file name. The ending is ignored, so a converted file matches too. When the SDRF file lists the same name in two folders, Spectarr cannot tell the samples apart and leaves such runs undescribed. Runs that arrive later are described at once. Downloads from PRIDE get their dataset ID on their own.

When a dataset has several SDRF files, Spectarr uses the one that describes most of your runs. Choose another one, upload your own, or check PRIDE again under **Datasets**. If PRIDE does not answer, Spectarr tries again after ten minutes. `SPECTARR_REMOTE_IMPORTS_ENABLED=false` turns these lookups off too.

Any other ID works too, for example for your own data. Upload its SDRF file under **Datasets**.

## Set values

Select runs and choose **Set values**, or use the `spectarr` command:

```bash
spectarr set tissue=colon donor=DN06 --run RUN_ID
spectarr set dataset=PXD070049 --project dnoise --query "Condition"
spectarr set condition=treated --project Plasma --dry-run
```

An empty value, such as `tissue=`, removes your value, so the published one or the one from the file shows again.

The names are sample, organism, tissue, disease, cell type, cell line, donor, condition, label, enzyme, fraction, instrument, method and date. Any other SDRF column works with its full name, such as `characteristics[age]`.

## Search

Every value is searchable: `human colon DIA` finds matching runs in all projects. Filters narrow a list by dataset, instrument and method.

## Download SDRF

Choose **SDRF** above a list of runs, or run `spectarr sdrf --project Plasma -o plasma.sdrf.tsv`. Spectarr writes one table in SDRF 2.0.0 for these runs, checks it with the official validator, and lists what is missing. It never guesses a missing label, enzyme or fraction. Ontology terms are not looked up online.

A run with several samples or labels keeps all its published rows. A value that you set applies to each of them.

## API

| Operation | Endpoint |
| --- | --- |
| Set values or the dataset of runs | `PATCH /api/v1/runs/values` with `{"run_ids": [], "dataset": "PXD000001", "values": {"tissue": "colon"}}` |
| Write SDRF | `POST /api/v1/runs/sdrf` with `{"run_ids": []}` |
| List datasets | `GET /api/v1/datasets` |
| Choose the SDRF file | `PATCH /api/v1/datasets/{id}` with `{"sdrf": "auto"}`, `"none"` or a file ID |
| Upload an SDRF file | `POST /api/v1/datasets/{id}/sdrf` |
| Check PRIDE again | `POST /api/v1/datasets/{id}/refresh` |
