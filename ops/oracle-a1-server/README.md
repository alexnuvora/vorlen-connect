# One-time A1 acquisition on the existing Vorlen VM

Target is unchanged: London AD-1/AD-3, one VM.Standard.A1.Flex, 2 OCPUs, 12 GB RAM, 50 GB boot volume. No public IP, network changes, PAYG, resizing or alternative shapes.

## Phase 1: standby only
The staging workflow validates offline first and installs a separate, bounded service using a public SSH host key attested by OCI Run Command. The existing GitHub launcher remains in place. Credentials are root-only and supplied through systemd LoadCredential; no credential is committed or logged. Stage must report SERVER_READ_ONLY_PREFLIGHT_OK and SERVER_STAGED_STANDBY. No send or launch occurs in this phase.

## Phase 2: controlled cutover (separate reviewed change)
1. Disable the GitHub acquisition workflow and verify its disabled state. Check all recent main runs and queued/in-progress jobs; do not cancel an in-flight submission or accept an ambiguous outcome. Require the last actual submission to have reached Safe to attempt again and honor its cooldown. If already accepted, use read-only reconciliation, not another launch.
2. Confirm the server is staged, host has enough headroom, no other local acquisition process is active, and no prior success email. Confirm the old notification watch cannot send a duplicate.
3. Seed the durable state file exactly once with phase ready (0600, service owner) and create the root-owned armed marker only after the preceding gates. Enable/start oracle-a1-server.timer; no immediate separate launch. Do not recreate or clear state on redeploy.
4. Verify timer status and live service logs, distinguishing offline tests from provider results. After success or an ambiguous request, the persisted phase forbids another launch. The email is sent only after exact RUNNING/Free Tier verification and history reconciliation, using the authorized stable idempotency key. An ambiguous send is not retried.

Never enable both launchers. Never reset a submitting/blocked/notifying state without explicit read-only reconciliation. No test/failure emails.
