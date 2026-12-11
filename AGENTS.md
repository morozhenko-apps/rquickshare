# rQuickShare engineering contract

## Release contract

- Follow [the Release Contract](docs/RELEASE_CONTRACT.md) for all authorized releases and release pipeline changes. It supersedes legacy manual changelog/journal requirements; preserve mandatory packaging metadata and existing product-specific gates.

## Branch lifecycle and current development baseline

- Keep the full canonical `AGENTS.md` in `dev` only. In `main` (or `master` where applicable), retain the short release-branch entrypoint that directs agents to the latest `origin/dev:AGENTS.md`. During every authorized release merge, resolve changes or conflicts in `AGENTS.md` deliberately and verify that the release branch still contains only its entrypoint; never overwrite the canonical development guide with the entrypoint when synchronizing branches. This is a documentation rule, not authorization to promote changes or dispatch CI/deployment.

- Before starting each task or resuming interrupted work, fetch the remote refs and read the current agent instructions, relevant contracts, source and backlog from `origin/dev`. Treat it as the authoritative development baseline; do not rely on stale local refs or the release branch. If the remote baseline cannot be verified, report the limitation and do not assume it is current.
- For new implementation, testing, refactoring or documentation work, create a dedicated task branch from the verified latest `origin/dev`. Reuse an existing task branch only for its own unfinished work; reconcile concurrent changes without overwriting them. This workflow takes precedence over older direct-to-dev guidance. Merge into `dev` only within the authorized scope; promote `dev` to the release branch only with explicit owner approval.
- Never delete, force-push or rewrite `main`, `master`, `dev`, `staging`, `release/*`, the default branch or other permanent/protected branches. Never use blanket branch deletion or change repository protection settings as routine cleanup.
- After an authorized successful merge, fetch the actual remote state and verify that the task's complete intended changes are integrated, including squash/rebase merges. Confirm that the temporary branch belongs to the task, has no additional unmerged commits or local changes, is not used by another worktree/agent or dependent branch, and has no open PR. Only then delete its remote and local refs where available (without force); an already-deleted ref is acceptable. If safe deletion cannot be verified or completed, retain the branch and report why. Do not delete unrelated branches.
- Branch cleanup is part of task completion after integration, not permission to merge, push, publish or delete unmerged work. Preserve existing approval, testing, CI, security and release gates. Report remaining cleanup blockers concisely; do not create a cleanup journal.

## Read first

- [Product](docs/RQUICKSHARE_PRODUCT.md)
- [Architecture](docs/RQUICKSHARE_ARCHITECTURE.md)
- [Operations](docs/RQUICKSHARE_OPERATIONS.md)
- [Testing](docs/RQUICKSHARE_TESTING.md)
- [Current status](docs/RQUICKSHARE_STATUS.md)


All project documentation, code comments and commit messages are in English; converse with the owner in Russian. Keep the repository's GPL-3.0 attribution and upstream provenance intact.

## Development and branches

- Work on `dev`, which is the primary integration branch. `master` is protected and reserved for explicitly approved releases. Inspect the current remote tip, open PRs and other agent work before writing. Do not force-push, discard others' work or promote protected branches.
- Use a temporary task branch only when actual concurrent ownership makes direct work unsafe. Reconcile via a PR targeting `dev`; remove the branch only when its unique work is preserved and no agent still owns it.
- Keep code/config and documentation in separate commits. Record decisions and rollback boundaries before architectural work; implement the root cause, not a workaround.
- **Never poll a running CI or package workflow.** Trigger the appropriate final gate only after finishing the change, give the owner its URL and current unverified scope, then stop. Continue only after a completion event or a new user instruction. Do not repeatedly query workflow status, trigger more builds while a run is active or start CI for documentation-only changes.
- CI success is not proof of installed-device behavior. Run stable source checks at the end of work, race-sensitive/heavy checks only at the applicable final gate, and keep real-device/peer acceptance separate. Do not claim a feature complete until its required source and native evidence is available.

## Security and product invariants

rQuickShare is a nearby-sharing client with explicit incoming consent. Treat peer advertisements, labels, file names, clipboard payloads and transport messages as untrusted.

- Device identity and route equivalence require authenticated, session-bound evidence. Never merge peers based only on visible name, IP, MAC or untrusted mDNS metadata. Retain independent routes when identity proof is insufficient.
- Maintain consent/decline precedence, transfer ownership, bounded buffers, cancellation and interruption safety. Reject ambiguous state instead of completing or moving someone else's transfer.
- Private data, credentials, device identities, file paths and packet traces must not enter public diagnostics, screenshots, issues or documentation.
- Preserve Linux native daemon, user-session and desktop ownership boundaries. A passing Rust fixture does not establish a valid Android peer exchange.
- Releases must preserve licensing, signing, immutable artifacts, reviewed protected ref and explicit owner authorization. No tag, private signing operation, R2 write or production deployment without separate permission.

## Documentation

`README.md` is written for users: motivation, functions, supported platforms, feedback and license. It must not expose personal machinery, internal hosting/bucket layout, unpublished platform promises, CI status, draft translations, cryptographic account custody or release timelines.

Keep `docs/README.md` as a concise navigation page and `docs/RQUICKSHARE_PRODUCT.md`, `docs/RQUICKSHARE_ARCHITECTURE.md`, `docs/RQUICKSHARE_OPERATIONS.md`, `docs/RQUICKSHARE_TESTING.md` and `docs/RQUICKSHARE_STATUS.md` as the five canonical contracts. Root and component guides retain necessary build entrypoints; Issues own actionable backlog. Avoid dated diaries in active documents. Preserve necessary sanitized decisions, risk and reproducibility evidence in the canonical contract or approved restricted storage. Do not duplicate old reports or move unnecessary prose into archive folders. Before removing historical files, verify live links, packaging, fixture and test dependencies.

### Public disclosure and documentation discipline (mandatory)

Treat this public repository and every GitHub surface as externally visible,
including source, documentation, Issues and comments, PRs, commit messages,
release notes, CI logs, artifacts and edit history. Apply the same disclosure
review before every write, including automated or agent-generated output.

- Public Issues are a product backlog, not an engineering journal. Keep one
  concise issue per actionable defect or missing capability: current problem,
  user impact, safe reproduction where relevant, expected behavior, acceptance
  criteria and current status. Retain genuine unresolved limitations; never
  hide a defect or claim a fix merely to tidy the backlog.
- Do not append session transcripts, routine progress checkpoints, agent
  decisions/prompts, operator requests, terminal output, CI polling results,
  internal release checklists or repeated commit/run inventories to Issues or
  PR comments. Update the canonical status only when the outcome changes.
  Close completed or obsolete operational items; do not open public issues
  solely to coordinate private work. Preserve legitimate reporter feedback.
- Maintain one canonical record per subject. Update existing documents in
  place; create a new document only for a durable contract, necessary
  reusable procedure or distinct decision. Avoid dated session journals,
  duplicated checklists and historical narratives in active docs. Keep
  reproducible test evidence sufficient for the required engineering gates,
  but summarize public results without unnecessary operational detail.
- Never expose owner or contributor personal infrastructure: machine/user
  names, local paths, private repositories or unrelated projects, runner
  topology, internal hosting/storage layout, account/resource identifiers,
  credentials, secret names or values, signer custody, access grants or
  private operational commands. Do not expose raw private logs, peer
  identifiers, user data or actionable details of unresolved security
  findings. Do not include them indirectly through links, screenshots,
  artifacts or copied tool output. Public install URLs, supported platforms,
  required build instructions and legally required authorship, attribution
  and license notices remain legitimate public content.
- Keep detailed security findings, private operational decisions and
  restricted evidence in the authorized private Security repository or
  owner-controlled restricted storage, never in the public product repo.
  Store only necessary sanitized evidence, never credentials even there.
  Public security issue summaries should describe impact and the remaining
  product requirement without publishing exploitation steps or sensitive
  implementation details. Use private reporting for sensitive findings.
- Before posting or committing, inspect the actual text/diff and attachments
  for sensitive details, unnecessary logging, duplication and stale status.
  On discovering prior disclosure, stop further publication, notify the owner,
  and scope cleanup across affected surfaces. Editing or closing an issue
  does not erase revision history, caches, clones or notifications; verify
  removal separately and recommend credential rotation if a secret was
  exposed. Do not rewrite Git history or delete third-party reports without
  explicit approval.

These rules govern public reporting, not the rigor of implementation or
testing. Required Mode A/Mode B evidence, truthful residual-risk disclosure
and release gates remain mandatory.

Accept bug reports and improvement requests through Issues, not unsolicited outside PRs. Preserve fork rights and upstream license notices.

## Completion

Report what was changed, what was actually tested and what remains unverified. A CI trigger is a handoff point, not a reason to query it repeatedly.

## Repository hygiene and publication rules

- AGENTS.md is the sole repository-wide agent instruction file. Do not create AGENT.md, another agent guide or duplicate handbook. Keep only enduring instructions and links here; no task progress, historical checkpoints, release receipts, test counts, commit lists, CI run IDs, consumed approvals or infrastructure inventories. Technical contracts, durable decisions, current open risks and minimal acceptance evidence belong in their canonical topic owners.

- Never generate full repository dumps, rolling snapshots or copies of ignored/local state for routine handoffs. Preserve necessary product fixtures, provenance and release evidence without copying raw agent work logs or creating a report per run.

- Keep provider metadata to necessary logical roles, required configuration variable names and concise acceptance outcomes. Do not duplicate account/project/resource/deployment identifiers, audience values, service identities, private topology, personal paths or credential custody details in docs, comments, examples, commits, ordinary logs, attachments or replies. Preserve required executable configuration without duplication. Use existing approved restricted custody for indispensable sensitive evidence; never request secret values or private identifiers in chat, create unapproved credentials or broaden permissions to bypass missing access.

- For operational telemetry and diagnostics, collect only the minimum necessary bounded, redacted event categories, status and aggregate evidence. Do not emit raw sensitive payloads, private identifiers, credentials or arbitrary provider/exception bodies in ordinary logs. Preserve authorized product data, necessary test evidence and required security audit controls; report actual redaction gaps rather than hiding failures.

These rules bind agents, contributors and automated processes. Preserve existing
engineering, Mode A/Mode B, architecture, testing and release requirements.

- One subject has one canonical document. Update its current contract and status
  in place. Do not add session journals, intermediate reports, CI/run histories,
  command transcripts or duplicate handoffs. Create a document only for a distinct
  durable contract, decision or necessary instruction. Consolidate/remove obsolete
  material after preserving decisions, open risks, necessary reproduction evidence
  and live links/anchors; do not move unnecessary content into archive folders.
- Issues are a product backlog: one concrete defect or missing capability, impact,
  safe reproduction, expected/actual behavior, acceptance and current status.
  Closed Issues retain the problem, concise result and material verification limits.
  PRs describe the resulting change and relevant validation. Update only when the
  result changes; close completed/obsolete operational work without hiding defects.
- Never publish agent prompts/transcripts, owner operational requests, unnecessary
  internal architecture discussions, raw terminal/diagnostic logs, repeated CI
  histories, exhaustive commit/build lists or private maintenance/release procedures
  in Issues, PRs, comments or other public material.
- Review code/comments/config, documentation, Wiki, Issues, PRs, Discussions,
  commit messages, release notes, CI logs/artifacts, screenshots and attachments.
  Exclude personal machine/user names and paths, private addresses/device IDs,
  private or unrelated projects, runner/server/storage topology, cloud resource
  and account identifiers, credential names/custody details without a necessary
  public integration purpose, secret values, PII, sensitive diagnostics and
  instructions for exploiting unfixed vulnerabilities. Do not remove required
  runtime configuration as a documentation cleanup.
- Preserve public product URLs, supported platforms, necessary setup/development
  instructions, authorship, licensing, useful contributions and upstream attribution.
  Store necessary sensitive audit/operational evidence only in an approved private
  security record or restricted storage. Never store secret values in Git, even
  private Git. Keep only the smallest useful reproducibility evidence.
- Before every commit or external update, inspect actual text, staged diff and
  attachments for exposure, duplication, stale/unverified claims and unnecessary
  infrastructure references. Stop spreading an actual exposure and notify the
  owner without quoting secret values; identify required revocation/rotation.
- Cleanup authority covers only verified owner-authored unnecessary material.
  Preserve third-party reports, useful discussion and contributions; obtain separate
  permission before deleting/rewriting them. Preserve necessary conclusions in
  their canonical owner before removing comments, and retain referenced Issue IDs.
- Check historical edits, Git history, old CI logs/artifacts and release notes
  separately. Editing or closing current records does not erase old revisions,
  clones, caches or notifications. Record inaccessible/remaining surfaces. Never
  force-push, rewrite shared history or delete releases/tags without separate
  authorization. Verify authorship and exact scope before any authorized deletion.
- Hygiene never weakens implementation, tests/coverage, reproducibility, risk
  analysis, known limitations, artifact integrity or release gates. Source checks,
  compilation, tests, advisory results and actual runtime acceptance are separate
  evidence; never report an unexecuted gate as passed.
- Audit every applicable dependency stack, including runtime, development, tests,
  build, packaging, deployment, CI and retained legacy tools. Use current advisories;
  distinguish version matches from reachable product impact. Record dependency
  paths, severity, fixed versions, upgrade risks and regression requirements in the
  private security record. Apply scoped compatible fixes, update affected lockfiles
  and re-audit; do not use blind upgrades, unjustified overrides or hidden findings.
- Review architecture-relevant source risks and CI least privilege, Action pinning,
  untrusted execution, secrets and artifact integrity. Do not add periodic workflows,
  external services or automatic checks without authorization; never disable required
  protections for a green result. Prefer controlled local review at least monthly,
  before release, after material dependency/CI/architecture/security changes and on
  relevant advisories. Review cadence does not authorize scheduled automation.
- Keep dated scope, checked revisions, tools/versions, confirmed findings, fixes,
  residuals, verification limits and next actions in the existing approved private
  security record. Do not publish detailed audit findings or add a report per run.
  Completion requires the applicable stable gates and explicit current/historical
  coverage; disclose missing evidence and known flaky checks separately.
