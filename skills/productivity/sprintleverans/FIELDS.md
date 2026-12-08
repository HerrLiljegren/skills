# Order field template

How each Order field is written so the sprint presentation reads well. `deliver.py check` enforces
the mechanical rules marked ✓.

## How the fields render

Narrative fields are **Markdown**. Pass `--format markdown` on `order create` and `order update`.
The API converts the source to sanitized HTML for Present: use `-` lists, `[label](https://…)` links
and `**bold**`. Single line breaks are preserved. Images remain uploaded attachments. `title`,
`contacts`, `workOrderNumber` and `note` remain plain text.

The presentation page (`Order/Present`) shows **Lösning** alone, full width, in the largest font.
Every other field sits in a collapsed accordion below it. Lösning is the slide; the rest is detail
for anyone who opens it. Images attach after a field's text.

## Voice

Swedish, active voice, the user's outcome first. Name the user (personal, kund, utvecklare) and what
changed for them. Each field adds something new; a sentence appears in one field only ✓. Internal
tools may name the tool; product work avoids class names and jargon outside Implementationsdetaljer.

## Fields

### `title`: Titel

The outcome in at most 70 characters ✓, as a verb phrase or noun phrase. "Bevara RUT när fokus
lämnar kundtaggar", not "Fix blur handler".

### `solution`: Lösning (the slide)

```markdown
<En mening: vad som är nytt eller åtgärdat, och för vem.>

- <effekt för användaren>
- <effekt för användaren>
- <valfri tredje effekt>
```

At most 60 words ✓. No URLs ✓, PR numbers, verification or caveats; those belong in
Implementationsdetaljer. When the change is visible, attach the primary screenshot here
(`"field": "solution"`) so it appears on the slide.

### `purpose`, `customerNeed`, `howIsItSolvedToday`: goal, problem, workaround

Present asks three questions; answer each from the user's side in one sentence. All three are
required ✓.

| Field                | Question on the page                | Answers with                     |
| -------------------- | ----------------------------------- | -------------------------------- |
| `purpose`            | Vad vill kunden uppnå?              | the goal: "Att …"                |
| `customerNeed`       | Vad är kundens behov?               | the problem before the change    |
| `howIsItSolvedToday` | Hur jobbar/löser kunden detta idag? | the workaround before the change |

Leave `whereToSolve` and `contacts` empty; DEV-69 hides empty cards on Present.

### `suggestedSolution`: Lösningsförslag

```markdown
Omfattning:

- <vad leveransen omfattar>
- <…>

Utanför:

- <medvetet avgränsat, eller utelämna blocket>
```

### `implementationDetails`: Implementationsdetaljer

```markdown
Så fungerar det:

- <teknisk punkt>
- <teknisk punkt>

Så används det: <kommando eller klickväg, 1–3 rader, indraget två mellanslag>

Verifiering:

- <hur det verifierades och var: automatiska tester, miljö, granskning>

Status:

- Färdigutvecklad <d mån ÅÅÅÅ>
- <Ingår i release v<sprint>.0.0 | Driftsatt d mån ÅÅÅÅ | Ingår i appversion X, inskickad d mån
  ÅÅÅÅ>

Källor:

- [Ärende <nr> i CCS](https://ccs.tengella.se/Ticket/Edit?ticketId=<ticket id>)
- [<DEV-nr> – <issuens titel>](url)
- [PR <nr> – <PR:ens titel>](url)
```

Leave out **Så används det** when there is nothing to run or click. Use established Swedish words,
never coined ones: "Automatiska tester för …" without the tool or test kind, not "skärmtester";
"Färdigutvecklad", not "Klar i koden" or "Sammanfogad i main". Status gives each fact its own
bullet.

A sprint's Tengella_bare work is not deployed when it is presented: after the Wednesday meeting,
develop is cut to `release/v<sprint>.0.0`, which goes through QA before it reaches production. Work
that is only on develop says `Ingår i release v<sprint>.0.0`, never "Ej driftsatt än". Only a hotfix
already merged to master is `Driftsatt <date>`. Other repos ship on their own cadence: name the
release, app or package version that contains the change.

Every source is one bullet with its URL ✓: one per ticket, issue and PR, labelled with its real
title, never several links in one bullet. A CCS ticket links to `Ticket/Edit?ticketId=` with the
database ID that `tengella ticket show <number> --json` returns as `ticket.id`, not the ticket
number. Supporting screenshots attach here.

### `whereInSystem`: Var i systemet (optional)

A menu path for user-facing changes: `Kund › Redigera › Taggar`.

### `note`: Anteckning

One line ✓: `Sprint <N>, arbete <d mån> till <d mån ÅÅÅÅ>`. It stays on the Order permanently; keep
preparation instructions and caveats in the pack's `notes.md`.

Use no `·`, `å`, `ä` or `ö` in the note. The Operations API HTML-encodes it, and WebGUI's Kommentar
box shows the entity (`&#183;`) instead of the character; `check` refuses them.

### `complexity`: Komplexitet and Komplexitetspoäng

You rate it after the work is done, from the evidence in `notes.md`, and the user confirms it with
the Order. It is not narrative: `deliver.py` writes it as the Order's complexity level and points,
which `Order/Priority` sums per sprint.

```json
"complexity": { "level": "Medel", "points": 4, "reason": "Tre PR i två repo, fyra arbetsdagar." }
```

| `level` ✓ | `points` | Typical evidence                                                  |
| --------- | -------- | ----------------------------------------------------------------- |
| `Låg`     | 2        | One small PR, one area, a day or less                             |
| `Medel`   | 4        | A few PRs or one sizeable PR, a few days                          |
| `Hög`     | 8        | Several repos or layers, a migration or contract change, a week+  |
| `Extrem`  | 16       | Most of the sprint, cross-team, or a production incident to steer |

Points are a positive integer ✓; recent Orders use 2, 4 and 8, and `Extrem` has no precedent yet, so
say so when you use it. The reason names the evidence in one sentence ✓. Leave `complexity` out when
the evidence is too thin to rate, and say why in the shortlist.

## Images

PNG or JPEG, at most 20 MiB. Each image names its field and alt text (at most 500 characters ✓) that
states what it shows and how old it is. An image older than the change shows the earlier state and
says so in its alt text.

Present draws an image about 1200 px wide: at least 1280 px wide and at most 1.25 times as tall as
wide ✓. That matches `verify-webgui`'s `1280x720` `reviewer-still.png` and `outcome-card` captures
while rejecting thumbnails and tall full-page captures; for fresh manual crops, capture at device
scale 2 (`1600+ px` wide). Open each image at 100% before using it.

## Example

```json
{
  "title": "Bevara RUT när fokus lämnar kundtaggar",
  "solution": "Uppgifter som redan fyllts i ligger kvar när man går vidare från taggfältet.\n\n- RUT och intilliggande fält behåller sitt värde\n- Markören hamnar där man klickade\n- Endast taggarnas sökfält töms",
  "purpose": "Att uppgifter i kundformuläret ligger kvar när man byter fält.",
  "customerNeed": "Personal som gick direkt från taggar till RUT förlorade det de nyss skrivit.",
  "howIsItSolvedToday": "De fyllde i RUT och intilliggande fält en gång till.",
  "suggestedSolution": "Omfattning:\n- Enkel- och flervalsväljare för kundtaggar\n- Fokusbyte med tabb och klick",
  "implementationDetails": "Så fungerar det:\n- Blur-hanteringen återställer bara komponentens eget sökfält\n- Destinationsfältets värde och fokus lämnas orörda\n\nVerifiering:\n- Automatiska tester för enkel- och flerval\n\nStatus:\n- Färdigutvecklad 4 nov 2026\n- Driftsatt 5 nov 2026\n\nKällor:\n- [PR 5674 – fix(tags): preserve adjacent fields on blur](https://dev.azure.com/tengella/Tengella/_git/Tengella_bare/pullrequest/5674)",
  "whereInSystem": "Kund › Redigera › Taggar",
  "note": "Sprint 183, arbete 28 okt till 11 nov 2026",
  "complexity": { "level": "Låg", "points": 2, "reason": "En PR i en komponent, en arbetsdag." },
  "images": [
    {
      "path": "images/taggar-rut.png",
      "field": "solution",
      "alt": "Kundformulär där RUT behåller sitt värde efter fokusbyte från taggar, november 2026."
    }
  ]
}
```
