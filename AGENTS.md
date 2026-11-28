# rQuickShare engineering contract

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

Keep `docs/README.md` as a concise navigation page, `docs/product-direction.md` as a product contract, and `docs/active-backlog.md` as a short queue pointing to actual open Issues. Avoid dated diaries in active documents. Historic reports can remain in Git history and archived documents but must never be treated as the latest state or duplicated in entrypoints.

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
