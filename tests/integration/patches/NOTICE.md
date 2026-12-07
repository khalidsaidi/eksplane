# LocalEmu STS patch

`localemu-sts.patch` modifies `src/localemu/services/sts/provider.py` from
LocalEmu commit `01a9287887a4703056591475d48764d1bda6e7e3`.

Upstream source: <https://github.com/localemu/localemu>.

Upstream copyright notices:

Copyright (c) 2026 TocConsulting and LocalEmu contributors
Copyright (c) 2017-2026 LocalEmu contributors
Copyright (c) 2016 Atlassian Pty Ltd

The source is licensed under [Apache-2.0](../../../LICENSE). The patch normalizes
a one-item JWT audience array, rejects nonexistent roles and rejects unresolved
issuers for roles restricted to registered OIDC providers. It is applied only to
the lab's pinned LocalEmu checkout.
