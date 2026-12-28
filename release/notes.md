# Spectarr 0.9.1

`spectarr link` now connects the library by itself.

- One command, `spectarr link PROJECT FOLDER`, connects the library as a read-only folder and links the original files. It uses the SSH key that `push` and `get` already use. It needs no administrator rights, network drive or second password.
- On Linux with systemd, the library connects again at every login and after a lost connection.

## Update

1. Set `SPECTARR_VERSION=0.9.1` and restart. The database does not change.
2. Copy `scripts/spectarr-rsync-gate` to the storage machine, in place of the old one.
3. Install the new `spectarr` command and `sshfs` on each computer that uses `link`.

A folder that you mounted yourself and named with `--library` keeps working.
