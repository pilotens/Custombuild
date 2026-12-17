# Production-candidate and test environments

The repository root is the canonical local production candidate.  The sibling
`DIY-test` working copy is the integration playground.  They are separate Git
working copies and must never share Compose identity, host ports, networks or
persistent volumes.

| Surface | Compose project | Web | API | Object storage | Purpose |
| --- | --- | ---: | ---: | ---: | --- |
| Production candidate | `custombuild-prod` | 3000 | 8000 | 9000 | Stable local acceptance candidate |
| Test | `custombuild-test` | 3100 | 8100 | 9200 | New changes and destructive test data |

The former top-level `prod/` snapshot has been retired from the working tree.
Git history preserves it if an audit needs the old bytes; it must not be restored
as an active source. New implementation and every build originate at the
repository root.

Before starting both local surfaces, run:

```bash
uv run python scripts/check_environment_isolation.py compose.yml --peer ../DIY-test/compose.yml
```

The check resolves the effective Compose configuration and fails if project
names, published ports or persistent volume names overlap. The root `make check`
also verifies its own environment identity.

The 2026-08-10 migration copied the former `custombuild_*` local volumes to the
project-scoped `custombuild-prod_*` volumes while both stacks were stopped. The
old volumes were deliberately retained as a rollback snapshot; current Compose
does not mount them.

Neither local surface is an Internet production deployment. `prod` here means a
stable production *candidate*. Internet production still requires the HTTPS,
OIDC, secret-management, backup, rate-limiting and observability controls in
`OPERATIONS.md` and `SECURITY.md`.

The web container reads its explicitly public API/OIDC configuration at runtime.
Environment promotion must reuse the tested image digest and change only validated
`CUSTOMBUILD_WEB_*` values; build arguments are release identity only. Production
forbids the public local demo credential and fails closed on HTTP or partial OIDC
configuration.

The checked-in `compose.registry.yml` is the digest-only image-role overlay consumed
by the verified artifact from the main-push-only publication stage. Its four
application references may come only from `scripts/deploy_descriptor.py verify`;
PostgreSQL, Redis and volume-init remain fixed to the reviewed digests. Combine it
with the base and external-production files and run `up --no-build` so environment
promotion cannot rebuild source or resolve a tag. The workflow publishes, signs and
attests the accepted GHCR manifests, but does not deploy them. A protected production
environment, hosting and its operational evidence remain external prerequisites.
Descriptor v3 keeps the archived object checksum, the accepted image config digest
and the published registry manifest digest as distinct identities. For a pinned OCI
index it also records the resolved `linux/amd64` child manifest; operators must not
substitute that child digest for the reviewed deployment index digest.

## Local API access

With `AUTH_MODE=development`, the seed creates a bookcase project in each demo organisation. Use `Authorization: Bearer demo-nordic-owner` or `Authorization: Bearer demo-atelier-owner` for the corresponding project. `APP_ENV=production` requires an OIDC identity and production credentials.
