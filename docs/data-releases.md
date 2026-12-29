# Data releases

The data pack ships separately from the code, as a monthly GitHub pre-release tagged
`data-YYYY-MM` (`.n` for a second one in the same month). Each carries
`lix-serve.tar.gz`, its checksum and the build's `manifest.json`, and its notes list every
source's data period and edition and what changed since the previous release. A code
release reads the newest pack with the serve schema it understands:
`make data-download` finds it (`DATA_TAG=...` picks one), and `make quickstart` calls
that. Cutting one: `make refresh`, commit the lockfile, `make data-release`
([scripts/data-release.sh](../scripts/data-release.sh)).

## Taking a new data release

```bash
make down
make data-download     # or DATA_TAG=data-YYYY-MM for a given release
make up
```

Stop the app first. Unpacking replaces `data/serve` with a new folder of the same name,
and a running container keeps the folder it started with: it would go on serving the
removed one. `make up` recreates the containers when the pack on disk is not the one they
started on, and fails if the app does not then serve it, so `make up` after an unpack
puts it right; `make down` first avoids the minutes in between.

A code release reads one serve schema only, and `make up` refuses a pack of another one
before starting anything, naming both. The releases per schema:

| Serve schema | Code releases |
|---|---|
| 2 | v0.3.0 to v0.3.3 |
| 3 | v0.4.0 and v0.4.1 |
| 4 | v0.5.0 and v0.5.1 |
| 5 | v0.6.0 to v0.7.2 |
| 6 | from v0.7.3 |

`make data-download` fetches the newest pack of the checkout's schema. To go back to an
older release's data, name its pack: on v0.7.2, `make data-download DATA_TAG=data-2026-11`
(the last of schema 5). Upgrading the code as well: `make down`, take the new release's
code (`git fetch --depth 1 origin tag vX.Y.Z && git checkout vX.Y.Z`, or `git pull` on a
clone of `master`), `make data-download`, `make up`.

## Releases


| Release | Built | Data to | Serve schema |
|---|---|---|---|
| [data-2026-10](https://github.com/MysterionRise/uk-liveability-index/releases/tag/data-2026-10) | 2026-10-11 | 2026-10-11 | 2 |
| [data-2026-10.1](https://github.com/MysterionRise/uk-liveability-index/releases/tag/data-2026-10.1) | 2026-10-13 | 2026-10-13 | 3 |
| [data-2026-10.2](https://github.com/MysterionRise/uk-liveability-index/releases/tag/data-2026-10.2) | 2026-10-13 | 2026-10-13 | 3 |
| [data-2026-10.3](https://github.com/MysterionRise/uk-liveability-index/releases/tag/data-2026-10.3) | 2026-10-15 | 2026-10-15 | 4 |
| [data-2026-10.4](https://github.com/MysterionRise/uk-liveability-index/releases/tag/data-2026-10.4) | 2026-10-15 | 2026-10-15 | 4 |
| [data-2026-10.5](https://github.com/MysterionRise/uk-liveability-index/releases/tag/data-2026-10.5) | 2026-10-19 | 2026-10-19 | 5 |
| [data-2026-10.6](https://github.com/MysterionRise/uk-liveability-index/releases/tag/data-2026-10.6) | 2026-10-20 | 2026-10-20 | 5 |
| [data-2026-10.7](https://github.com/MysterionRise/uk-liveability-index/releases/tag/data-2026-10.7) | 2026-10-27 | 2026-10-27 | 5 |
| [data-2026-10.8](https://github.com/MysterionRise/uk-liveability-index/releases/tag/data-2026-10.8) | 2026-10-28 | 2026-10-28 | 5 |
| [data-2026-11](https://github.com/MysterionRise/uk-liveability-index/releases/tag/data-2026-11) | 2026-11-04 | 2026-11-04 | 5 |
| [data-2026-11.1](https://github.com/MysterionRise/uk-liveability-index/releases/tag/data-2026-11.1) | 2026-11-13 | 2026-11-13 | 6 |
| [data-2026-12](https://github.com/MysterionRise/uk-liveability-index/releases/tag/data-2026-12) | 2026-12-24 | 2026-12-24 | 6 |
