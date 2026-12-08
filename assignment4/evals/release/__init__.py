"""The release-candidate tooling of M10: the record of the release candidate and its comparison with the deployed
services, the start-up drill on Cloud Run, the A2A timing reader and the demo and drill helpers.

The package lies outside src/, db/ and deploy/ on purpose: check T-GATE-56 flags every commit after the
release-candidate tag that changes those directories, and the tools here must be free to change after the tag.
Its modules may import deploy/ helpers read-only (deploy.cloud and the drill tables) and import no src/ module, so
that the harness and the demo driver import 0 src/ modules (check T-FEAT-04).
"""
