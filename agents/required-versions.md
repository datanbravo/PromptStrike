# Versions defined by the SRS

The approved SRS is the source of truth for the versions it names. Retain those
versions in dependency declarations, lockfiles, container images, deployment
configuration, and setup instructions. Do not replace them with newer versions
just because they are available or a development tool prefers them. Change an
SRS-defined version only when an updated SRS or an explicit task instruction
authorizes that change.

The following index comes from the **SRS v1.0 design constraints**. Read the
[original requirements](references/PromptStrike_SRS_v1.0_reference.html#design-constraints)
for their exact wording and context; this index does not replace the SRS.

| Component | SRS version | SRS requirement reference |
| --- | --- | --- |
| Docker | 29.7.2 | 3.2.5.3 — shall |
| Python backend | 3.14.7 | 3.2.5.4 — should |
| SvelteKit frontend | 2.70.3 | 3.2.5.5 — shall |
| PostgreSQL | 18.6 | 3.2.5.6 — shall |
| Kali Linux | 2026.2 | 3.2.5.7 — shall |

Before changing dependencies or runtime configuration:

1. Check the applicable SRS requirement and this index. Existing code, an
   installed version, or a README mismatch does not supersede the requirement.
2. Keep SRS-defined package versions exact where a package manifest supports
   pins. Regenerate the lockfile and verify the resolved version. Container tags
   and deployment selections must likewise retain the specified version.
3. Choose compatible versions of supporting tools. Node, npm, Svelte (the
   compiler), Vite, adapters, and browser-test tools have no version specified in
   these SRS constraints. Follow the project's declared requirements, including
   `frontend-sveltekit/.nvmrc`, and check their compatibility with the SRS-defined
   components. The SvelteKit requirement does not pin the Svelte compiler to the
   same number.
4. Report existing mismatches you encounter and their affected files. Address
   them within the authorized task rather than silently changing unrelated
   subsystems. This table records requirements; it does not certify that every
   existing deployment already complies.
5. When an approved SRS revision changes a version, update the source document,
   this index, affected configuration and lockfiles, and setup instructions
   together. Cite the relevant requirement and validation in the PR.

### Installed-version diagnostics

Keep the declared SRS pins. The VM setup helper logs `WARNING` and continues
when installed Docker, application/Garak/PyRIT Python, or Kali release versions differ
from the SRS or cannot be identified. Warnings do not certify SRS compliance or
compatibility. Missing/unusable tools, failed imports, unsupported platforms,
and invalid configuration still stop setup. These are setup diagnostics, not
application startup gates.

Optional development tools must also preserve SRS 3.2.5.2 (zero-cost licensing),
3.2.5.9 (offline application operation), and 3.2.5.10 (document any initial online
installation). Downloading test tools during setup does not justify requiring
an external service during normal local operation.
