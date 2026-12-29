# Evidence deployment context

## Distinct environments

- **Customer reference OVA.** Edward confirmed that he is using the customer's supplied OVA. That confirms which artifact he is using. Its exact image digest, deployed application release, services, and configuration still need confirmation.
- **Team Kali deployment.** The intended team deployment is a separate target. Record its actual release, entrypoint, image or VM version, network and authentication boundary, and model placement before associating deployment evidence.
- **Customer December testing.** The customer described Windows with Ollama running outside the VM and said the authenticated gateway was not yet configured for LAN access. This is a reported test arrangement. LAN reachability, gateway configuration, versions, and equivalence to either the OVA or Kali remain unverified.
- **Isolated verification worker.** The proposed disposable worker is a separate execution environment. It remains blocked. E-09 records a macOS ARM64 controlled fixture replay, with no live scanner or customer VM in scope.

## Version 1 declaration

An optional `stig-evidence-deployment-context` record ties a local context declaration to the exact receipt bytes. Supply the actual values when known. The symbols below are documentation placeholders.

```json
{
  "schema": "stig-evidence-deployment-context",
  "schema_version": 1,
  "receipt_sha256": "<64 lowercase hexadecimal characters>",
  "execution_commit": "<40 lowercase hexadecimal characters>",
  "execution_environment": "isolated_controlled_fixtures",
  "deployment": {
    "target_id": "customer-reference",
    "kind": "customer_reference_ova",
    "release_commit": null,
    "deployment_version": null
  }
}
```

Use a stable, nonsecret target ID. `deployment` may be null. Supported target kinds are `customer_reference_ova`, `team_kali`, `isolated_verification_worker`, `customer_december_windows`, and `unconfirmed`. The optional release commit and deployment version values describe the target separately from the executed source commit. Use null when unknown. A PR #81 receipt can only reconcile with `isolated_controlled_fixtures` as its execution environment. A different claimed execution environment fails context validation even when the JUnit matches.

A matching declaration is always `declared_unverified` and `authenticated: false`. The status report publishes the context digest and target kind. The source declaration remains local. A named target cannot extend fixture observations to that deployment. The deployment owner must confirm the exact release or commit, image or OVA version and digest, environment, gateway and network scope, and model placement through an independently authorized handoff before using deployment evidence for final review.
