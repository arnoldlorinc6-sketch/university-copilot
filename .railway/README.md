# API-only Railway IaC candidate

Prepared in Phase 8A.5; **not applied**. SDK `railway@3.16.0`, TypeScript `7.0.2`,
Railway CLI `5.71.0`, Node `26.13.0` were exercised. Node >=22 is required by the SDK.
Dependencies belong to this directory only; they do not affect desktop Python.

The named `university-copilot` partial declares only the existing API service.
Postgres, volumes, domains, variables and GitHub autodeploy remain externally managed.
The variable policy is deliberately `managed: false`. Never use `--include-variables`
or `--decrypt-variables` to populate this definition. Do not add secrets here.

Install/check locally:

```powershell
npm ci --prefix .railway --ignore-scripts --no-audit --no-fund
npm run check --prefix .railway
node --experimental-strip-types .railway/evaluate.mjs
```

`verify.mjs` checks scope, deterministic evaluation, source/branch, one replica,
Dockerfile, readiness and absence of automatic migrations. `evaluate.mjs` performs
pure local evaluation without API calls. The CLI-generated variable policy is not
in SDK 3.16's ProjectDefinition type; the named definition preserves that documented
CLI field while passing TypeScript checking.

Read-only live plan from the repository root:

```powershell
railway config migrate status
railway config plan --environment production --json --detailed-exit-code
```

Both plans on 2026-11-09 returned `No changes.`; detailed exit code 0. No staged
patch or deployment was created. Source and branch remained connected; autodeploy
remained false. Check the linked project/environment before any future action.

On Windows, if Node/CLI are missing from an automation subprocess PATH, supply
their installed bin directories to that subprocess only. SDK native evaluation
also discovers the CLI through `process.env._` or `railway` on PATH; point `_` at
the actual verified native CLI if the inherited value names another executable.
Do not bypass the SDK minimum-version check or change persistent system PATH.

The live API has `railwayConfigFile: null`; `config migrate status` reported no
live service reading Config as Code. The local generator's “Found 1 service”
message refers to discovery of the repository file, not proof of live ownership.
**Do not run `config migrate cutover`** for this baseline: it can redeploy and is
unnecessary. Root `railway.json` is retained for review/history until an approved
checkpoint removes it and updates its legacy contract test.

Live overlap/draining are null. The old JSON requested 0/150 seconds, but those
values are not effective in the deployment manifest. This candidate preserves
actual state. Activating 150-second Railway draining is a separate configuration
change requiring approval; Uvicorn already uses a 150-second graceful timeout.

Stop before `config apply`, any ownership change, commit/push or deployment.
Review the fresh plan and approval scope in
`docs/ai_architecture_audit/25_phase8a5_staging_hardening.md`. In particular, even a
zero-resource-change apply writes IaC ownership metadata and requires approval.
