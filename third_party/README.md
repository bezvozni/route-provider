# Third-party executables distributed in provider images

The root MIT license covers this project's own code; it does not relicense third-party
programs. `manifest.json` records the exact existing binary versions, download hashes,
upstream license text and source locations. Each downloaded-executable image includes
this folder at `/usr/share/doc/route-provider/`. Debian-installed programs, including Tor,
retain their package copyright/license notices under `/usr/share/doc/`.

## Psiphon corresponding source

The upstream binary commit message identifies source `97c7eb11de`, resolved to
`97c7eb11de4e7f5ebb3cfe7ee4c823764ca6aa21` in psiphon-tunnel-core. Both references are
in the manifest. The Psiphon image also includes `psiphon-source.tar.gz` beside these
notices, downloaded from that exact revision and checked by SHA256. It includes the
upstream build scripts and vendored dependencies with their license notices. The archive
is part of the image download, not a promise that a floating upstream branch stays up.

Extract it without starting a provider: create a stopped container from the pinned image,
then use `docker cp <container>:/usr/share/doc/route-provider/psiphon-source.tar.gz .` and
remove that stopped container. Preserve the archive and manifest when mirroring images.
No program is rebuilt or updated by this publication change; the existing binary hashes
remain unchanged. Building the source requires the upstream documented toolchain.

## Updates and boundaries

When updating a program, update its binary pin, license text, source reference and notices
as one change. Review transitive dependency licenses too; a top-level license or an
upstream URL alone is not proof of every dependency's redistribution rights. The guard
checks the recorded packaging contract, not legal conclusions or a reproducible rebuild.
The bundled source retains the upstream copyright and exceptions in individual files.

These software licenses do not grant permission to access a VPN provider's network or a
destination website. Follow their separate terms and obtain the required authorization.
