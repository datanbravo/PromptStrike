---
name: slide-deck
description: Build a PromptStrike slide deck as a .pptx file in the Team 14 house style. Use when asked for slides, a deck, a presentation, or a design/status review for a subsystem.
---

# Slide deck

Produces a `.pptx` deck in the PromptStrike house style using
[pptxgenjs](https://gitbrent.github.io/PptxGenJS/). The visual rules live in
[`../../references/team14-slide-style-guide.html`](../../references/team14-slide-style-guide.html)
— read that file first; it is the source of truth for color, type and layout,
and this skill does not repeat it.

## When to use this

- Any request for slides, a deck, or a presentation for the team
- A subsystem design review, status update, or sprint demo
- Not for the written deliverables under `Documents/` — those are documents, not decks

## Inputs

Ask for whatever is missing before building:

- The audience and occasion (course milestone, TDAC review, internal standup)
- The subsystem and team number
- The content, or where to pull it from — `README.md`, a CRC document under
  `Documents/`, meeting notes
- The time slot, which sets the slide count (roughly one slide per minute)

## Steps

1. Read the style guide at `agents/references/team14-slide-style-guide.html`.
2. Outline the deck and confirm it before writing code. A review deck usually
   runs: title, problem, approach, architecture, status, risks, next steps.
3. Write a build script that uses pptxgenjs. Set
   `pres.layout = 'LAYOUT_WIDE'` before adding any slide.
4. Follow the style guide's Always and Never lists exactly. The ones most often
   missed: `isTextBox: true` on every `addText`, a fresh options object per
   `add*` call, hex values with no `#`, no gradients, and Cambria and Calibri
   only.
5. Put speaker notes in `slide.addNotes()`, never in a text box.
6. Give every slide one visual element — a card, badge, chip, or diagram.
7. Render the deck to PDF and look at every slide. Text overflow is the most
   common defect and will not show up any other way.
8. Fix what the render shows, then re-render once to confirm.

## Output

- The deck at `Documents/Subsystem<n>_Team<n>/<Topic>_Team<n>_v<major>_<minor>.pptx`
  using the actual subsystem and team numbers (for example, `Subsystem1_Team14`).
- The build script alongside it, so the deck can be regenerated
- Do not commit the intermediate PDF unless asked

## Rules

- The style guide wins over your own design judgment. If something it forbids
  seems necessary, say so instead of doing it.
- One idea per slide. If a slide needs a paragraph, it's two slides.
- Use real project content, never placeholder text.
- Amber means unsettled or at-risk only — never on finished work.

## Reference

- [Team 14 slide style guide](../../references/team14-slide-style-guide.html)
- [`../../../README.md`](../../../README.md) for project framing and the tool list
