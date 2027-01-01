# Spectarr 0.9.2

Fetching a file and pushing it again no longer creates a second run.

- `spectarr get` saves files under their original names and never writes over a different file that is already in the folder.
- A file that an experiment already has is not added again, also when it was renamed.

## Update

1. Set `SPECTARR_VERSION=0.9.2` and restart. The database does not change.
2. Install the new `spectarr` command on each computer that uses it.
