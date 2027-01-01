# ADR-0158: Ship third-party distribution notices

- **Status:** Accepted
- **Date:** 2027-01-01
- **Decided by:** The owner, publication-safety follow-up

## Context

Provider images redistribute executables with licenses separate from our own MIT code.
An upstream binary URL alone does not deliver required notices or corresponding source.

## Decision

Keep existing executable hashes unchanged. Pin license texts and source provenance in
`third_party/manifest.json`; copy the notices into each downloaded-executable image.
The Psiphon image carries the archive of its exact corresponding source, including build
scripts and vendored dependencies, verified by SHA256. Debian package notices remain in
`/usr/share/doc/`. Do not treat software licenses as permission to use external networks.

## Alternatives

A root MIT license does not relicense dependencies. Floating upstream links can disappear
or drift. Rebuilding/upgrading executables would change behavior beyond this correction.

## Consequences

Recipients receive notices with images; the Psiphon image grows by about 16 MiB to carry
its source. Updates require renewed provenance/license review. The checks verify pins and
packaging, not a legal opinion or reproduction of the upstream binary build.

## Verification

- `tests/unit/test_distribution.py` — executable pins, notices and source archive packaging.
- `tests/integration/test_images.py` — required copied files enter the Docker build context.
