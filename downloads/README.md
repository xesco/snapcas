# Downloaded Tapes

This directory caches `.CAS` files used by `./snapcas.py snap`. Git ignores everything here except this file.

- Most tapes download from [File-Hunter](https://download.file-hunter.com). Cita downloads from Edicola 8 bit. For Double Dragon FX4, [save the cassette as `DDFX.CAS`](../docs/CLI.md#cita-and-double-dragon-fx4).
- Existing files with matching SHA-1 are reused automatically; a mismatch aborts without overwriting your file.
- `make games` reads only from this cache and never accesses the network.
- Override this path with the `SNAPCAS_DOWNLOADS` environment variable.
