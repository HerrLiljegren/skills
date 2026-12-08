---
name: sprintleverans
description: Audit sprint activity and deliver Swedish Tengella Orders for sprint delivery.
disable-model-invocation: true
---

# Sprintleverans

Turn a sprint's work into presentation-ready Tengella Orders: collect, shortlist, author, deliver,
verify. The scripts beside this file do the mechanical work; your judgement goes into grouping and
writing. Run every script with `bash <skill-dir>/scripts/python.sh <skill-dir>/scripts/<script>.py`.
The launcher prepares the locked uv environment before starting Python in isolated (`-I`) mode. It
requires uv on PATH; the first invocation downloads a uv-managed Python 3.12 and the locked Markdown
packages into an isolated environment. It leaves system Python unchanged. Bootstrap it before
delivery with `bash <skill-dir>/scripts/python.sh <skill-dir>/scripts/deliver.py --help`. For
offline delivery, prepare it while online first. A failed bootstrap starts no delivery command.

## 1. Set up the pack

Resolve the sprint number, the target environment (production unless told otherwise) and the
requester. The sprint is the one the Orders belong to, which may differ from today's active sprint.
Create the pack folder and `manifest.json` as described in [PACK.md](PACK.md). Internal development
work defaults to UTV, `requireCustomerAccept: false` and `shouldBeInvoiced: false`; record these in
`choices` and name them in the shortlist so the user confirms them with the selection. Ansvarig på
utv. is the requester unless `manifest.developer` names someone else.

Completion: `manifest.json` names the sprint, period, environment, requester and choices.

## 2. Collect and shortlist

Run `collect.py --pack <pack> --sprint <N>`. It pages completed PRs across the project as the
signed-in author (`--author me`), following the CLI's `collection.nextCommand`. `--repo` filters the
resulting rows when a narrower selection is needed. It writes completed PRs, Codex and Claude
session leads, and screenshot leads for the sprint window into `<pack>/collect/`. For images,
`collect.py` scans `~/.local/share/agent-artifacts` alongside `~/.t3/userdata/sprint-evidence` and
`~/.t3/userdata/browser-artifacts`, filtering out tiny icons, `tmp-sweep-*` directories, and raw
`step-*` frames from `agent-artifacts`. Read T3 work with `t3_thread_list` (all projects, bounded)
and `t3_thread_read` only for threads whose work has no PR yet. Count a mirrored or subagent thread
once, with its parent.

Group by outcome, not by PR or session: one Order per delivered capability or fix. Merged PRs are
the evidence for `done`; open PRs, prototypes and investigations are `wip`. Put each group in
`manifest.json` with an `orders/NN-slug/notes.md` holding its evidence links.

Completion: the user sees a numbered shortlist (title, one-line outcome, evidence, done/wip) and
selects, merges or drops items. Record their instruction verbatim in `manifest.authorization`,
together with the terminal stage they approved. Approval to create Orders authorizes only creation;
a later stage needs its own approval. Name each item's Utvecklingsarbete links in the shortlist:
Linear issues, delivery PRs and any existing Ticket or Order they answer. Set
`authorization.developmentLinks` only when the user approves them.

## 3. Author the Orders

Write each selected `order.json` following [FIELDS.md](FIELDS.md): Lösning is the slide the room
sees, so it carries the outcome. Choose screenshots from `collect/images.json`, copy them into
`images/` and give each a field and alt text; put the main one on Lösning.

Author narrative fields as Markdown. Use a released CLI whose `order create` and `order update` help
includes `--format markdown`; `deliver.py` passes it on every create and update.

Fill `developmentLinks` per FIELDS.md from `collect/prs.json`, the Linear MCP and each PR's merge in
its target branch. Add a Ticket or Order origin only after checking that the issue's Linear origin
attachment matches `tengella ticket show` or `tengella order show`. Origins hold customer data: keep
their content out of `notes.md` beyond the number.

Rate each Order's complexity from its evidence, following FIELDS.md's `complexity` rubric, and list
the level, points and reason per Order for the user to confirm or change. The work is done, so rate
what it took, not an estimate.

Completion: `deliver.py check --pack <pack>` passes for every selected item, the user has confirmed
each complexity rating, and you have read each Lösning as the audience will see it.

## 4. Deliver

1. `deliver.py preflight --pack <pack>` resolves the CLI environment, write scope, UTV type,
   requester, developer and sprint into `readiness.json` and lists Orders whose titles already
   exist. Resolve every duplicate: set `existingOrderId` to update that Order, or retitle. Its
   `assignments` entry is null while the API or CLI cannot write Ansvarig på utv. and Komplexitet
   (it warns); `run` then leaves them unset and `verify` reports them.
2. `deliver.py run --pack <pack> --dry-run` prints every command. Check it against the approved
   stage.
3. `deliver.py run --pack <pack>` creates or updates each Order and takes it through the normal flow
   to its stage: create, Supportärende, Ansvarig and Komplexitet, submit, approve, prioritize,
   assign sprint, Lösning and Implementationsdetaljer, images, mark developed. It then ensures the
   `developmentLinks` on the Order and each listed origin, records verified merges and reads each
   target back. For an Order already at its stage it only sends the narrative fields you changed in
   `order.json` since delivery, writes Supportärende, Ansvarig and Komplexitet where they differ,
   and adds any missing links. Rerun `preflight` and `run` after such edits or once the API accepts
   them. A link gap never blocks the Order; `run` lists gaps in its final `linkGaps`. Each step's
   operation ID goes to `ledger.json` before dispatch. One blocked item does not stop the others.

Use the launcher above for each command. `preflight` and `run` check the final verifier's Markdown
parser before any Order operation; resolve runtime failures before continuing.

For a blocked item, inspect its retained operation with `tengella order operation --help` and
recover with that same ID; a new ID is a new write. Rerunning `run` resumes after the last verified
step and refuses any step whose outcome is uncertain.

Completion: `run` reports every selected item at its stage, or names its blocker.

## 5. Verify and hand back

Run `deliver.py verify --pack <pack>`. It reads back each Order, including Supportärende, Ansvarig
på utv., Komplexitet and the Utvecklingsarbete links on it and its origins, and its linked DevOps
story, and writes `LEVERANS-<N>.md` with Present links. Open one Order's Present page in the user's
browser to check that Lösning and its image render well, with clickable links and real list bullets
in the authored narrative fields.

Completion: hand back the `LEVERANS-<N>.md` link, the count reached per stage, each blocker with its
operation ID, each link gap with the missing evidence, and any `wip` items presented without an
Order.
