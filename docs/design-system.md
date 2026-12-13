# Scranton design system (v3)

Code: `static/design-system.css` (tokens and components, loaded last). Icons: Remix Icon only, through `scIcon(name, size)` in `static/scranton-icons.js`; never draw one by hand.

v3 (2026-11-19) is the same system, reorganised. v2 had grown by one dated section per feature, so the rule for a button sat on line 37 and nine features later nobody read it: the Activity answer box shipped with its own font size, its own bordered field and its own outlined buttons. This version is ordered by what you are about to build.

## Before you add anything to the interface

Answer these with something that already exists. If none fits, extend the component here first, then use it.

| You need | Use | Never |
|---|---|---|
| Text | 14 body · 13 secondary · 12 meta (`--ds-fs-md/sm/xs`), weight 400 / 500 / 600 | 16px on desktop, 700, a size of your own |
| A button | `.sc-btn` (quiet) or `.sc-btn.primary` (one per group); `.sm` = 32px | an outlined button, a second primary |
| A place to type | `.sc-typebox` (the composer) | a bordered `<input>` or `<textarea>`, a button that says "Send" |
| A box around related things | a card: `--ds-raised`, `--ds-r-card`, no border | a 1px border, a shadow |
| A count | a pill: `--ds-accent-fill`, white, `--ds-fs-xs` 600 | a number in a coloured circle of your own |
| A choice between views | `.sc-tabs` pills, or `.sc-ov-tile` when each view has a number | underlined tabs, a `<select>` |
| An icon | `scIcon('name')` from the set in `scranton-icons.js` | an emoji, an SVG you drew, an icon from another set |
| A colour | a `--ds-*` token | a hex value in a component rule |

Then: look at the result next to an existing screen at 1440 and 390 wide, in the dark and the light theme, before anyone else sees it. `python -m pytest tests/test_design_tokens.py` must pass.

## Principles

1. **The page belongs to the conversation.** No top bar. Sidebar tools sit at the top of the sidebar. The channel or agent name floats top-left as a pill; clicking it opens the details panel.
2. **Separate by tone, not by lines.** Areas are told apart by different blacks. A line appears only where two areas of the same tone meet, in the next tone up, so it reads as a seam.
3. **Greys carry the hierarchy, one accent for action.** Darker is further back (sidebar), lighter is closer (your bubbles). Blue only for actions, unread and on-states. Red only for a real failure or the last step of something that removes.
4. **Soft corners, not round.** Controls 8, rows 10, cards and popovers 14, bubbles 18. Full pills only for tags, counts and the floating name pill.
5. **Little text.** A label says what a thing is in one or two words. A hint appears only where a choice is not obvious, and once per group, not once per item.
6. **One thing per row of attention.** A card is a few rows read top to bottom: what it is, the content, the actions on one line. If it needs seven separate pieces it is two cards or it is too much.

## Tokens

| Token | Dark value | Used for |
|---|---|---|
| `--ds-canvas` | `#0e0e0e` | Sidebar |
| `--ds-surface` | `#121212` | Conversation, details panel, settings, full pages |
| `--ds-raised`, `--ds-field` | `#1f1f1f` | Cards, grouped lists, the type box, seams |
| `--ds-selected` | `#202020` | Selected sidebar row |
| `--ds-bubble` | `#212121` | Agent message bubbles |
| `--ds-overlay` | `#2c2c2c` | Menus, popovers, floating pills, quiet buttons |
| `--ds-accent-soft` | accent at 16% | Your bubbles, on-state tint, the message you came for |
| `--ds-hover` | white at 5% | Hover on rows and quiet controls |
| `--ds-line`, `--ds-line-strong` | | Seams; the ring a type box gets on focus |

- Text: `--ds-text` `#f5f5f5`, `--ds-text-2` `#a7a7a7`, `--ds-text-3` `#8a8a8a` (timestamps, section labels; 5:1 on the surface).
- Accent: `--ds-accent` `#4c8df6` for links, icons and on-states; `--ds-accent-fill` `#2f6fde` under white text (passes AA). `--ds-danger` `#f47067`. Status: online `#3fb950`, away `#e3b341`.
- Type: `--ds-fs-xs` 12 · `sm` 13 · `md` 14 · `lg` 15 (titles in pills) · `xl` 20 (page and panel titles). On phones every field is 16px so iOS does not zoom; that is the only 16.
- Spacing: 4 · 8 · 12 · 16 · 24 · 32 · 48, plus 6 · 10 · 14 for controls (button padding 6/14, list and nav rows 10; Lu 12-03, A). Nothing else. Radius: `--ds-r-control` 8 · `--ds-r-row` 10 · `--ds-r-card` 14 · `--ds-r-pill`.
- Layout: sidebar 256, details panel 340, reading column `--ds-read-w` (820) centred. Pages that read like documents (Activity, Report) use that same column.
- Shadow only on floating layers (menus, popovers, dialogs): `0 12px 32px rgba(0,0,0,.45)`.
- There is no `--ds-border`. A token that is not defined in `design-system.css` draws nothing; the test catches it.

## Components

**Button** `.sc-btn`. Quiet: `--ds-overlay` fill, no border. `.primary`: accent fill, one per group, on the right. `.sm`: 32px high, 13px, weight 500. `.danger` only on the step that removes something, and that step asks for a second click. Buttons that sit together are the same height.

**Icon button.** 32 or 36px square, transparent until hover (`--ds-hover`), a `data-tip` and an `aria-label`.

**Type box** `.sc-typebox`. Wherever the owner types more than a name: `--ds-field`, radius 14, no border until focus (then a `--ds-line-strong` ring), 14px text, one line high and growing to 160px. An Enter icon at the right, grey when empty and accent when there is something to send. Enter sends, Shift+Enter is a new line. Used by: the message composer, the thread reply, answering a board row in Activity, asking about a rule. (`.sc-field` is taken: it is the labelled form field in Settings.)

**Text edited in place.** The text looks like text; hover gives it the `--ds-hover` fill, focus an accent ring, and a pencil icon button at its right says it can be changed. Used by the rule line and by rename.

**Card.** `--ds-raised`, `--ds-r-card`, padding 12–16, no border. Rows inside it read top to bottom: a 12px kicker saying what it is, the content, then the actions on one line with links at the left and buttons at the right.

**Row** (sidebar, menus, lists). 32–36px high, radius 10, hover `--ds-hover`, selected `--ds-selected`. No band on hover in the conversation: the floating toolbar is the signal there.

**Tile** `.sc-ov-tile`. A number over a two-word label; pressing it filters the list under it and pressing again clears. 等你 / Needs your answer is blue, 卡住 / Stuck is red, the rest neutral. Used on the board overview and at the top of Activity.

**Pill.** Counts and tags: `--ds-r-pill`, 12px 600. A count that means "yours to act on" is `--ds-accent-fill` with white text, in every row state.

**Tabs** `.sc-tabs` + `.sc-tab`. Pills, `--ds-overlay` when selected. Never underlines.

**Menu.** A flat list in a `--ds-overlay` popover that starts at the edge of what opened it. A row with a value and › opens a submenu to the right.

**Bubbles.** Agents `--ds-bubble`, you `--ds-accent-soft`; no borders. "N replies" sits under the bubble. "X is working…" is the last item in the conversation. Date divider: calendar icon and "Today", no rules.

**People and apps.** People are circles, app logos are squares. Offline is shown by the status dot only; avatars keep their colour. Neutral states (not signed in, not installed) are grey.

**Page head** `.sc-page-head`. Every full page (Activity, Report): 24px icon box, `h1` at `--ds-fs-xl` / 600, actions at the right, a 36px round close button last, in the reading column. Switching pages must not move the title. Use a `div`, not `header` (the legacy styles catch `header`).

**Details panel.** Big avatar, name, status, Start/Restart and Settings, tabs Activity / Terminal. For channels: members and Add people. Side panels start their title at the content edge (32px in).

**Inline create / rename in the sidebar.** The row turns into the field in place: same 32px height, padding and `#`, `--ds-field` fill with a 1px accent ring, check and × as 28px icon buttons.

**Pasted text chip.** A paste of 1200+ characters or 16+ lines becomes a chip in the attachment row instead of filling the box: 200 × 132, `--ds-overlay`, up to 4 lines of the text in 13px, a `PASTED` tag and a pencil button that puts the text back.

**Picture viewer.** Pinch or scroll zooms at the pointer (100–800%), drag moves, double-click toggles fit and 250%, keys `+` `-` `0`. A dark pill at the bottom centre: `subtract`, the percentage (click = fit), `add`.

**Terminal.** Background `#f5f5f5` light / `#161616` dark, `--ds-r-card`, 8px padding on `.xterm` (not on the box). A left drag always selects, ⌘C copies. One line above it says what you can do.

## Screens

**Sidebar.** A channel row shows one number, and only when something there is the owner's to act on (`.sc-need-pill`): questions and finished work addressed to her. How much the team said among themselves is not shown. Direct messages keep their unread count. Closed projects are one quiet line under the channel list, "Closed projects · N", each with Reopen.

**Activity.** Only what needs her. From the top:
1. Tiles: "Needs your answer", "Stuck", then "Done, to check" and "Rules to confirm" when there are any.
2. One row per project (`.sc-inbox-proj`: chevron, name, count pills). Six items or fewer: every project starts open. Under it, the questions put to her and the board rows that wait for her.
3. A board row opens in place: the teammate's own message with its pictures (click to enlarge), the row's link, and a type box to answer. The answer goes to the project's channel as "@teammate 行 N：…" and the row leaves 等你.
4. "Done, to check": one card per result (`.sc-check`), two columns (her words 2 : the result 3; stacked under 760px). Left: every instruction the result answers, in her words, with "sent back N times" when it has been. Right: who made it, their message, the pictures (click to enlarge). Foot: "Open in #channel" at the left, Not right / Right at the right. Not right opens one `.sc-typebox` for what is wrong; sending it posts her words back to the maker. Only Right finishes an instruction.
5. "Rules to confirm": its own section with two sentences saying what it is, then one card per rule (`.sc-lesson`): project, the rule (edit in place), "You said" with her own words and pictures (each opens the message), then "Ask about it" at the left and Drop / Keep at the right. A rule without her words beside it is never shown.
5. Stuck: teammates that stopped, board rows in 卡住, and rows with no update for four hours. Older than a day: behind one line.
6. One folded line: "Everything else that mentions you · N".

**Coming from Activity into a channel.** The message she came for keeps a 2px accent frame, `--ds-accent-soft` fill and an "Asked here" pill, in the channel and in the thread panel, until she answers, reacts, presses Esc, or 45 seconds pass. Only that message is marked.

**Channel.** At the top, when something waits for her: a `--ds-raised` strip, "Waiting for your answer", up to six rows, each with a check button meaning "seen, nothing more from me". Her reaction on a message counts as seen everywhere.

**Channel overview.** "Who's on what": tiles per state (等你, 卡住, 在做, 在 PR, 等 QA, 排队, 以后做), then rows by teammate. 以后做 is work put aside on purpose and is never counted as stuck. Next to the title: Pause project, Close project. "Your preferences for this project · N" opens the kept rules (Remove), the proposed ones (Drop / Keep) and a field to add one. Closing a project shows one card with three numbered steps that tick themselves, then the buttons; the last one is `.danger` and needs two clicks.

**Preview.** On a device other than the Scranton computer, a localhost link or a path in a message opens in a new tab through `/preview/…`. No element of its own.

## Checks

- **Design check (12-04)**: `tests/test_design_tokens.py::test_no_new_design_drift` scans every CSS file for five slips —
  a colour written out instead of a token, spacing off the scale, radius off the scale, a pixel font size, `!important`.
  What was there on 12-04 (1,940, 635 of them `!important` in design-system.css) is listed in
  `tests/design_lint_baseline.json`; anything new fails the suite with how to fix it. After removing old ones, run
  `python3 tests/test_design_tokens.py --update` (it refuses to add). Not checked yet: a native element where a
  component exists, and limits like one primary button per page.
- `tests/test_design_tokens.py` runs with the test suite: every `var(--ds-…)` used without a fallback is defined; no raw pixel font size, no weight outside 400 / 500 / 600 and no outlined button is added beyond what is already there (the counts may only go down).
- `tools/ds-check.mjs` measures a deck or page in a browser and holds every slide to the project's `design-system/tokens.json` (fonts, type sizes, weights, title size and position). It does not read Scranton's own screens; those are checked by eye against this page.
- What no check sees: whether it looks good. Take the screenshot and look.

## Known debt

- About 600 `!important` in `design-system.css`, from layering over the legacy styles. New rules should win by being the right component, not by `!important`.
- Class names from features that were restyled still exist in the markup (`.sc-inbox-item`, `.sc-inbox-row`). Do not copy their one-off rules; use the components above.

### Widths and touch (checked 2026-11-19)

Every screen is walked at 1024, 768, 390 and 320 wide, the last three as touch screens, and the home page once on a slow 3G line (`tools/page-walk.mjs --slow`). Rules that came out of it:

- Two columns inside a page become one under 760px. A desktop rule with `!important` needs its own phone rule.
- A page title never shrinks to make room for tabs: under 420px the tabs go on their own row.
- A name and its buttons share a row only when both fit; under 420px the buttons go under the name.
- Chips are one line each and shorten with …; they never wrap.
- On a phone, status cards show on the home list and in a conversation, not over a full page.
- Static files are sent compressed and kept by the browser; first content on slow 3G went from 19.7 s to 3.9 s.

### Skill chips in the composer (11-21)
`#sc-skill-row` sits between the text box and the tool row. It shows the allow-listed skills of whoever the message @mentions (in a DM: that teammate), at most two teammates. Chips reuse `.mention-toggle`; a click adds or removes `用 <skill> skill：`. Greyed chip = on the list but not installed on this Mac. Hover text is the skill's own description. One scrolling line on phones. Main composer only.

### Preferences list (11-23)
In the channel panel each preference is the sentence on its own line, actions on the line under it, right-aligned. `This project` / `All projects` is a toggle (accent colour when on): an all-projects preference is handed to every channel, at most 8 in total.

### Channel groups (11-25)
Her own headings in the sidebar, below the ungrouped channels: `.sc-group-head` (chevron, name; when folded the channel count and an accent dot if something inside is unread). Channels in a group are `.channel-sidebar-row.sc-in-group`, one step further in. Rename and remove appear on hover, like row actions. A channel goes in through the folder button on its row (`.sc-group-menu`, a `.sc-pop`) or by dragging it onto a heading. Folded state is shared across her devices. Icons: Remix `folder`, `folder-transfer`.

## 接回按钮（2026-11-26）

频道名胶囊右边的第二个浮动胶囊 `#sc-catchup-btn`：高 40px，圆角 999px，和频道名胶囊同一套毛玻璃底和阴影；图标 Remix `history-line` 18px，文字 15px / 500。点了以后文字变成 Asked / Nothing new / Already asked，4 秒后恢复。宽度 720px 以下只留图标（40×40）。只在看频道时显示。

## 「Waiting for your answer」条（2026-11-30 改）

每行右边原来是一个对勾，意思是「看过了，不用我做什么」，但看起来像「已完成」。改成 Remix `close` 14px 的关闭图标，提示文字「Dismiss: nothing more from me」。合并卡（带 PR 链接并且说到合并）不给关闭：只有合了才算完，位置留一个 28px 的空位保持对齐。点整行是跳到那条消息并打开回复框。点关闭后这条立刻从条里消失，左上角的数字同步减少。

**Teammate panel, Identity**: rows in this order: Runs on, Model, Backup model, Thinking. "Backup model" lists the same models minus the current one, with "None" first. One note under the card, no per-row help text.

**Usage page**: opens from the sidebar in the same full-page section as the Report (same head, same column). Top to bottom: Plans (one 56px ring per plan window: accent, amber from 80%, red from 95%, grey and dimmed when the reading is old), two totals in one card, "Per day" stacked bars (Claude `--ds-accent` under ChatGPT `--ds-online`, legend below, exact numbers in the tooltip), "Who used it" rows. The switches (7/30 days, Cost/Tokens, Teammate/Model) are `.sc-tabs` at the right of each heading. A model without a list price shows "–" and is named in the footnote, never a guessed number.

**Pause team**: a sidebar row that turns amber and reads "Resume team" while on, and the loop-guard card (`#sc-team-pause`, same look as `#sc-pause-dock`) above the composer in every channel with one primary button.

**Settings, one right edge**: the header button ("Add agent"), the table or card under it and the strokes of the close × all end 32px from the pane edge. Do not reserve room for the × with right padding on the header; the header row sits 20px lower instead so the button clears it. Measure with `getBoundingClientRect()` and a 2x screenshot before handing over, not by eye.

**Full pages, one left and one right edge** (Activity, Report, Usage): the head icon's strokes, the lede, every card and heading, and the strokes of the close × land on the column edges (24px inside the page column). Measured 12-03 at 2x: within 1.5px.

**Review 12-03, decided by Lu:** 6, 10 and 14 joined the spacing scale (`--ds-1h`, `--ds-2h`, `--ds-3h`). Every page title is 20px, Settings included. 12.5px and 13.5px are gone (→ 13 and 14). Still outside the scale and left for now: type 10, 11 (avatar initials, tags), 24 and 36 (big numbers, profile initial); radii 3, 5, 6, 9.

## Type scale (12-13)

| Step | Size | Line height | Use |
|---|---|---|---|
| `--ds-fs-xs` / `--ds-lh-xs` | 12 | 18 | meta, counts, section labels, the smallest text allowed |
| `--ds-fs-sm` / `--ds-lh-sm` | 13 | 20 | names, secondary lines |
| `--ds-fs-md` / `--ds-lh-md` | 14 | 20 | body of panels, sidebar rows |
| `--ds-fs-lg` / `--ds-lh-lg` | 15 | 24 | messages |
| `--ds-fs-xl` / `--ds-lh-xl` | 20 | 28 | dialog and page headings, big numbers |
| `--ds-fs-2xl` / `--ds-lh-2xl` | 26 | 32 | page titles (Welcome, Report) |

- Nothing under 12px. 16px only on form fields on phones (iOS zooms into smaller ones).
- Text that sets no line height inherits body's 1.45 (not the browser's "normal").
- Weights: 400, 500, 600. 700 only for a one-letter avatar initial.
- Sizes drawn as pictures (#, initials, empty-state marks) are not type and keep their own size.
- Sidebar: icon column at x=22 (18 wide), text at x=50 for every row; DM avatars 20px centred on the icon column.

## One set of tokens (12-13)

Only `--ds-*` exists. The old `--space-*`, `--radius-*`, `--fs-*`, `--fw-*`, `--lh-*` and the sidebar's size/weight
`--sb-*` names were replaced by their `--ds-*` step and deleted. Radius 4/6/8 → `--ds-r-control`, 12 → `--ds-r-card`.
`--sb-padding`, `--sb-card-border-*` and `--sb-motion-fast` stay (sidebar-only, no `--ds-*` equivalent yet).
Spacing: 1.5/3/5/7/9/11/18px snapped to 2/4/4/8/8/12/16. Values of 20px and more are layout offsets and are
still in tests/design_lint_baseline.json, to be moved onto the scale one screen at a time.
