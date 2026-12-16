# Handoff for Claude (the chat assistant that develops Scranton with Lu)

Read this first in a new chat. Lu writes "继续 Scranton" and nothing else.
Updated: 2026-11-26 23:15. Last commit when written: `111a190`. Older sections below are history.

## Handover to Claude Code, 2026-11-26 23:15

Lu is moving this work from the claude.ai chat to Claude Code. Everything below this section is
the record up to now; this section is what you need to carry on.

### If you run on the Mac mini itself

- Do not edit `~/Scranton` in place: it is the running install and updates itself with `git pull`.
  Work in a separate clone (for example `~/Scranton-dev`), run the full `pytest`, push to `main`,
  then update the running copy: `POST /api/scranton/update/check` and `/update/apply` on
  `http://localhost:8300` with header `X-Session-Token` (the token is `window.SESSION_TOKEN` in the
  page), wait about 45 s, and check `/api/scranton/status` shows `update.behind == 0`.
- To look at a design change, run `python3 run.py` in the clone on another port and take
  screenshots with Playwright; stop it afterwards. Never take port 8300 or 3000.
- Posting in Scranton for Lu: send through the page's websocket with `via: "claude"` and start the
  text with 「（Claude 代 Lu 发）」. Check the channel exists first.
- Still off limits: Agent Monitor's `token.txt`, `data/keys`, `data/grok-token`, `preview.key`,
  `~/.codex/auth.json`; entering any password; repeating any token; installing software updates
  (the Codex CLI "Update now" prompt: choose Skip); changing `~/.claude/settings.json` hooks.
  File cleanup means moving to `_to_delete`, never deleting. Vault: append to
  `~/Documents/lu-vault/03-side-projects/scranton/scranton-handoff.md` only; a nightly script
  pushes it, never commit or push the vault by hand.
- A PR that changes `.claude/`, `AGENTS.md`, `CLAUDE.md`, `.github/workflows/`, `.design-paths` in
  the team's repos is Lu's to merge. Do not tell teammates you will merge one for her.

### What shipped on 11-26 (none of it proven in real work yet)

- Low-priority projects (`[team.low_priority]`): lumin-sotry-telling, ai-pet, agent-monitor,
  contour-slide. Gemini teammates first, reviewers unchanged, only the PM takes things to Lu,
  once a day at 18:00.
- Model limit: a restart no longer loses the job (`_AUTO_NOTE`); `[team.model_limit] hold =
  ["gemdev"]` waits for the quota instead of moving to Flash.
- 接回: the Catch up button and `/接回` (`scranton_catchup.py`).
- 探索 work starts with two lines to whoever handed it out (`_restate_first`).
- `review`, first code review before QA, on Claude Sonnet (`[team.first_review]`,
  `_first_review_gate`, `roles/first-review.md`). Started once and answered correctly; has not
  reviewed a real PR.
- Role cards: QA and visual QA do not hold a PR for problems already on main; PM splits designers
  by project (visual: portfolio and interview work; visual2: Gratula, man-screen, the rest;
  visintern: low-priority projects).
- Effort set to high for dev, webdev, qa, review. Takes effect at their next restart. Lu agreed to
  a restart on the morning of 11-27.
- harness-core #116 media-check, #117 match-final, #118 ledger file names: merged by the team.
- LuJin-Portfolio #246 (AGENTS.md says the 11-13 merge rule): merged with Lu's say-so.

### Due on Friday 11-27 (two reminders are set in the claude.ai chat; do them here if Lu has moved)

1. 09:00 Count per PR for 11-25 to 11-27: Gemini (gemdev; Argon and Flash apart) against Claude
   (dev, webdev). Passed, returned, merged. A rough count on 11-26 evening from message headers:
   webdev 10 merged / 8 returned, dev 2 / 5, gemdev 3 / 6, and 2 of gemdev's 6 were problems
   already on main. visintern had 28 messages and no verdict from visual QA; scout and
   motionintern one message each. Lu asked whether Gemini is worth paying for; the answer so far
   is "not for the team", pending this count.
2. In the same count: for each PR, time from opened to merged, split into waiting for review,
   waiting for a fix, waiting for Lu. Lu says the team is slow; nothing has been measured.
3. `data/stop-check/log.jsonl`: webdev passed once, was sent back twice, then let through five
   times with the same 8 findings. Find out whether the 8 are real or false, then either fix the
   check or drop the "two send-backs, then let through" rule.
4. 09:10 First weekly spot check: 5 random 「视觉通过」 for Lu to judge. Blind: do not show her
   visual QA's verdict or reasons until she has judged.
5. Restart dev, webdev, qa so the effort change applies; check each gets its row back.
6. Append the evening's changes to the vault note (first review, pre-existing problems, designers
   by project, effort). The note is current up to the 接回 and 探索 changes.

### Waiting for Lu

- 「装」 under #25295 in #general for the two pstack verification skills, and which project
  (PM pointed out Lumi is Gemini-first, so the Claude-only skill may never run there; Gratula was
  suggested). She said "你可以装" in chat but has not posted it; the PR touching `.claude/` is hers
  to merge.
- Row 91 (font size and spacing table, portfolio). Once approved the PM schedules the design-system
  linter: hard-coded colours and one-off values first, portfolio first, CI PR for Lu to merge.
- Second visual QA or a third designer: she asked twice; the advice was a second visual QA first
  (options A to D, unanswered).
- Harness changes that only she can merge, offered and not yet asked for: merge conclusions are
  on an honour system because all teammates share one GitHub account; the "returned twice, no
  auto-merge" rule blocked a PR she had already approved; AGENTS.md carries sources and dates
  inline and has stale temporary clauses.
- Cursor comes back on 11-29: webdev stays on Claude or returns to Cursor (PM row 77).
- Ten of the fourteen test-set tasks.

### Numbers on 11-26 22:44

Claude week 42% (resets Sat 11-28 about 13:00), ChatGPT 18% (resets Tue 12-01 evening), Grok 82%
(Lu's own use, résumé and search), Cursor 100% (resets 11-29). Lu wants Claude used more before
the reset and ChatGPT kept for her own work this week; the PM was told to keep Claude teammates
busy with work that needs no decision from her, and not to produce more for her to look at.

### What to watch

- The first review adds a step. If QA rarely writes 「初审漏了」 and PRs take longer, send docs and
  few-line PRs straight to QA again.
- 探索 restating wakes the PM (Opus) every time. Drop it if it catches nothing in a week.
- motionintern still moves down to Flash at the limit although its motion code goes into PRs.
- Phones cannot put channels into groups (hover only). Claude and Gemini model lists are still
  written by hand; only Codex reads the live list.

## 2026-12-04 – 12-08 (short)
- Threads with an old start: page fetches the start (`/api/messages?ids=`), files replies under it; a reply never hides.
- Tab suggestions: `scranton_suggest.py` (Claude Haiku print mode, no tools/MCP/settings, nothing saved), 150/day.
- `/动效` brief (⌥⇧M) and motion rules in role cards; Catch up button removed (`/接回` stays; auto after 2 h away).
- Teammates can post any file (`chat_send file_path`, secrets refused).
- Approved shelf: `scranton_approved.py`, `data/approved/INDEX.md`; Lu's yes (reply, picked option, or "@x 行 N：可以")
  copies the files; backfilled; `/api/scranton/approved?q=`. PM/makers search it before calling anything lost.
- Nudges: one per row per half hour (idle + overdue no longer both fire); none after the owner says it's stuck.
- settings.json is only written by a process that read it. Token report credits spawned helpers to the teammate.

## 2026-12-04: refactor (Lu 12-03 "A：做")
- **CSS**: 903 declarations that could never apply (a later rule with the same selector in the same @media wins)
  removed by `postcss` (script kept in the commit message's method: same selector + property, later wins unless only the
  earlier one is !important). Checked by dumping computed styles of every element on 9 pages × dark/light × desktop/phone
  before and after: zero differences. Not done: the 635 `!important` in design-system.css; removing them needs the same
  check per batch and covers states the capture can't open (menus, hover).
- **Design check**: see design-system.md "Checks" (`tests/design_lint_baseline.json`).
- **app.py split**: 7,043 → 3,246 lines. Routes moved to `scranton_routes_<area>.py` (activity, apikeys, export, jobs,
  lessons, monthly, pause, plans, report, rules, sessions, terminal, version). Pattern: each module has
  `router = APIRouter()` and reads the server's state from app at call time (`A = _app()`, then `A.store`, `A.config`,
  and calls to other functions as `A.<name>`), so `monkeypatch.setattr(app, ...)` still reaches moved code. app.py
  re-exports every moved function, so `app.<name>` keeps working for tests, mcp_bridge and the rest.
  `@app.on_event`/exception handlers and module-level state stay in app.py. Checked: route set identical (146),
  startup/shutdown hooks and handlers identical, every `A.<name>` exists on app, full suite, page capture unchanged.
- Still in app.py: configure/security/middleware, the store→WebSocket bridge, broadcasting, the WebSocket handler, the
  due loop. Those use `global` and are the core: next split only with more tests around them.

## 2026-12-03: monthly review (Lu: "统计退回、不满、「继续」的比例，按模型和按 Bot 分开看" → "A：做")
- Report → **Monthly** tab (`static/scranton-monthly.js`, `/api/scranton/monthly?month=YYYY-MM`, `scranton_monthly.py`).
  Per teammate: reviews of its work and how many were sent back (QA/视觉/初审/法务 verdict lines with a commit, deduped by
  reviewer + commit, credited to the PR's author; visualqa/qa picture verdicts without a commit too), Lu's notes about its
  work (owner from @, the reply chain, or the board row), corrections, nudges, model share and API price from the token log.
  "Where you were needed": Lu's choices / 「合」 / feedback / nudges. "What to look at": only lines that cross a bar
  (sent back ≥20% with ≥10 reviews, corrections ≥20% with ≥15 notes, a model change, one teammate ≥35% of cost, ≥20 merges).
- Finished months are cached in `data/monthly/YYYY-MM.json`; the 1st of the month after 09:00 Scranton posts the summary in
  #general once (`data/monthly/posted.json`).
- It only reads Scranton's own messages, not Cursor/Claude Code logs outside Scranton; "继续" counts as a nudge only when Lu
  sends it in Scranton.
- Phone bug found on the way: Report and Usage opened behind the home screen (the drawer stayed open). `show()` now closes
  it and closing Report goes back home.
- Schedules: the 09:00 and 18:00 lists for Lu carry `only_if: "waiting_lu"` and are skipped (marked run, no PM wake-up)
  when no board row is 等你 and no teammate @-ed Lu since the last run (`_lu_has_waiting`; errors count as "yes").
  The separate low-priority list (18:00, dm-pm) is switched off, not deleted; the 18:00 list already takes it in.
  One-time migration `_sc_schedule_migrate`, flag `schedules_migrated_1203` in settings.
- Not done: `_label_of` is defined twice in app.py (233 and ~5870, the second wins and ignores `-2` suffixes); leave for the
  app.py split.

## 2026-12-03: code review and debugging (Lu: "作为 senior developer 优化一下，同时 debug")

Found from the mini's server.log (21 MB, 236k lines) and a lint pass:
- **Open-files limit**: macOS starts processes at 256. One evening the server hit it ("Too many open files" ×21,
  every request failing incl. uploads and atomic writes). `run.py` now raises the soft limit to 8192 (falls back to
  4096/2048 under `kern.maxfilesperproc`). Checked: started under `ulimit -Sn 256`, the process shows 8192.
- **MCP sessions**: the streamable-http server kept one session per connection; each teammate restart left one with a
  stream to nobody: "Error in standalone SSE writer" ×1,301 and ClosedResourceError ×1,301 in the log, and a share of
  the open files. Identity comes from the token on every request, so `mcp_http` now runs `stateless_http=True`
  (`mcp_sse` for Gemini unchanged). Checked with the real `mcp` client: register, list 17 tools, chat_send,
  another teammate's chat_read sees it, a second connection works; no SSE errors in the log.
- **Bad JSON → 400** for every endpoint (one exception handler) instead of a 500 with a trace (40 endpoints read
  the body unguarded).
- **Log rotation**: `tools/spawn.py` moves a log past 5 MB to `.1` at start.
- `wrapper_unix.py` no longer tries `tmux attach` without a terminal ("open terminal failed" in every teammate log).
- Removed 192 lines of JS nothing called (checked by name across .js/.html/.py, removed with the TypeScript
  parser): todoAdd, _ROLE_EMOJI, showAgentNameModal, getSenderClass, setupCharCounter, RULE_REASON_MAX_CHARS,
  openSettings/openProfile in scranton-menu.js, renderFromOptions. Browser smoke: 21 controls, no page errors.
- Not done, Lu to decide: the three style files override each other (design-system.css: 1,496 selectors, 173
  written twice or more in that file, 231 also styled in scranton.css/style.css, 382 `!important`). This is
  where the alignment slips came from. And app.py is 6,880 lines in one file.

## 2026-12-03: review (tokens, flow, pixel)

- `/视觉` now fills the form as soon as it is typed out (it used to need Enter and said so nowhere). Lu asked for an
  English name, then said keep it; `/visual` works too but is not listed.
- Page heads of Activity / Report / Usage and Activity's lede put on the column edges (see design-system.md).
- Two tests had fixed dates that fell out of `scranton_said.KEEP_DAYS` (14) on 12-02 and 12-03; they count from today now.
- Numbers read on the mini 12-03 12:40 (7 days): 1.95 B tokens, $1,729 at API prices, 97% re-read; visualqa $798, pm $212
  (Opus), motion $207, visual $185. Claude weekly window 78% on Thursday noon, resets Saturday 13:00. 464 M tokens in
  sessions matched to no teammate. Fresh sessions is on at 150k context; ChatGPT designers sit at about 137k per reply
  and never reach it (one session: 223 replies over 63 h). Options given to Lu, nothing changed.

## 2026-12-02: browser click-through, visual brief

- Lu asked whether changes were verified end to end in a browser. Before today: Playwright screenshots on sample
  data and API reads on the mini, no click-through of error paths. Done now on a local copy (23 checks): answer a
  question that sits in a thread from Activity and see the row leave; pause, reload, resume with the server
  unreachable in between; Usage with slow, empty and failing data; backup model pick, reload, clear. It found two
  things, both fixed: no "Saved." after picking a backup model (the team reload redrew the panel), and a server
  error on Usage read "No token data found". Not clicked through: a real limit hit using the backup model, and the
  hand-over of kept messages on resume (unit tests only). The script was a one-off in /tmp; it seeds and restores
  `data/`, so it is not in the repo.
- **Visual brief** (`/视觉`, `/visual`, ⌥⇧V): fills the message box with a form, sends nothing. Three required lines
  (where, what it should achieve, 1–3 reference pictures with what to take and what not), four optional. One line
  in the five designer role cards: on a 【视觉需求】 ask for what is missing in one choices card, small samples first
  (2–3 thumbnails, or 4 keyframes for motion and video), full version after she picks, hand over side by side with
  her reference. This is role-card text, not a check in `mcp_bridge.py`; a check waits until after her interview.

- **Activity "Not yet" → "Needs changes"** (Lu, 12-02: "not yet 是什么意思？"): it used to send "还不行，我在这个 channel
  里说哪里要改。" at once, and the teammate then waited or guessed. Now it only starts the answer with 「还不行：」
  and puts the cursor there; Enter with nothing added sends nothing. Clicked through in a browser.
- `/视觉` fills in the designer by channel (`[team.visual_brief]`, `/api/scranton/visual-brief`).
- Stop check (`tools/stop_check.py`): it is already a Claude Code Stop hook in each teammate's own settings (I told Lu
  otherwise on 12-02 and corrected it). Fixed: a change let through after two send-backs was re-checked on every
  later stop (61 of 78 log lines); the log now records what was found (`what`). Only `dev` is covered since webdev
  moved to Cursor; no run since 11-29.

## 2026-12-01: pause the whole team, Usage page

Lu read OpenBot / OpenMausBot (both cloned and read; OpenBot is PolyForm Noncommercial: ideas only, no code
copied). She asked for what can be done today; the rest waits until after her interview (Thursday).

- **Pause team** (sidebar row, also `/暂停` `/恢复`): `room_settings["team_paused"]`. `AgentTrigger.gate` (agents.py)
  is the one choke point: while paused a wake-up is written to `data/held-while-paused.jsonl` instead of the
  teammate's queue, and handed over once, in order, on resume (the file is renamed to `.handed` first). Lu's own
  message still wakes the teammate; jobs are not held. `_sc_due_loop` skips its ticks while paused. A turn already
  running is not cut off. Not gated: what `wrapper.py` injects by itself (resume after a restart, the stop check).
- **Usage** (sidebar row; shown in the Report's `#sc-report` section via `window.scReportShow`, `dataset.page`):
  plan rings from Agent Monitor's `usage.json` (`scranton_quota.plan_windows`, `/api/scranton/usage/plans`), totals,
  per-day stacked bars (`series` in the tokens report, days+1 entries, oldest is a part day), and Teammate / Model
  rows with Cost / Tokens. The "By model" block added to the Report on 11-30 moved here; the Report links to it.
- **Activity, 12-01 10:36 ("我已经回复了，但它还在")**: two more holes in matching her answer to a row, both fixed
  in `_sc_board_follow` / `_row_waits_on`: (1) the question the row points at was a reply inside a thread; an
  answer from Activity is filed under the thread's first message, so it never matched (ai-pet row 2); (2) she
  answered the twice-a-day list in dm-pm, but only rows of the channel she writes in were looked at (Lumi row 15).
  A list with several items needs the item number in her answer ("3C"). This is the sixth patch to guessing state
  from message text; the real fix is the task-object redesign planned for after her interview.
- After the interview (Lu agreed, order not fixed): requests as real task objects with an owner and a state
  (replaces guessing from message text in Activity); a hard cap on teammate-to-teammate replies per request;
  export the team as one file without secrets.
- I emptied `scranton_tokens.py` with `sed -n ... -i` while working; restored from git. Use python for edits.

## 2026-11-30: backup model per teammate, Report by model at API prices

Lu chose A after the OpenBot video ("每人一行备用模型" + "用量按模型、折合 API 价").

- **Backup model**: a teammate's panel (Identity) has "Backup model" under "Model"; saved as `backup_model` in
  `data/teammates.json` (`scranton_team.EDITABLE`), dropped when the app changes. In `/api/scranton/limit-check`,
  `_backup_model(base, model)` comes first: it beats the hard-coded `model_fallback`, beats `[team.model_limit] hold`
  (her own pick for that teammate), and skips the app move she may have approved at 98%. Used once: a teammate
  already on a stand-in model has no backup. A second hop keeps the first model as the one to go back to
  (before, going back after two hops restored the middle model).
- Not solved: when the whole plan is out (not one model's quota), moving to the backup costs one restart and then
  stops anyway. Nothing tells the two cases apart for Claude.
- **Report → tokens**: rows now carry the model (Claude: `message.model`; Codex: the last `turn_context`/`session_meta`
  line with `"model"`, else the teammate's current model) and the 5-minute / 1-hour cache writes. New block "By model,
  at API list prices"; per-teammate dollars under "By teammate". Prices are in `scranton_prices.py`, read on
  2026-11-30 from the two official pricing pages (URLs in the file); a model that is not listed gets no price and the
  Report says so. Update the table by hand when prices change; `AS_OF` is shown in the Report.
- The Report's "not counted" line listed only Cursor; Gemini (agy) teammates were silently missing. Now both.
- The Codex `turn_context` model field is assumed from the log format as I know it, not checked against a real log on
  the mini. If "Model not named in the log" shows up for ChatGPT rows, look at one rollout file's line types
  (`/api/scranton/report/tokens?shape=1` shows kinds only).

## How we work

- Reply to Lu in Chinese, plain and concrete. She picks options A/B/C. Bottom line first.
- Code lives in `lujin88/Scranton`, branch `main`. Run the full `pytest` before every push.
- Scranton runs on her Mac mini (port 8300). Deploy: push, then in the built-in browser on
  `http://localhost:8300/` call `POST /api/scranton/update/check` and `/api/scranton/update/apply`
  with `X-Session-Token: window.SESSION_TOKEN`; wait about 40 s; verify through the API.
- The remote shell on the mini has not worked since 11-18. Use the browser and the API.
- Look at the result (screenshots) before handing design work over. Icons: Remix only.
- When something fails, find the cause in the record first. Prefer a mechanical check or a tool
  result over another rule in a brief.
- Never read or use Agent Monitor's `token.txt`; never enter credentials; never repeat tokens.

## State on 2026-11-19, 22:25

Shipped today, none of it yet proven in real work:

- Activity: tiles, "Done, to check" (her words next to the result; Right / Not right; answers in
  the chat clear a card), stuck notices that clear after a restart, one row per repeated notice.
- Verification: `check` on board rows, `tools/page-walk.mjs` (widths, touch, slow 3G), JTBD
  walk-through in the QA role card, first-time-right rate in Report (shows after 5 checks).
- Design process: the visual designer asks Lu directly with a card (`[team] asks_owner`), one row
  at a time (`one_at_a_time`), second send-back means redo, picture-like references are made with
  image generation, the project manager cannot retell what Lu told a teammate herself.
- Sessions: a recap from the record at the start of every session (`/api/scranton/recap/{name}`);
  a new session only when the session is actually big (150k tokens; 8 h / 100 messages when the
  size is unknown).
- Quota: Cursor's "out of usage" is recognised and falls back to Auto; `chat_team(runs_on)` lets
  the project manager move a teammate to another app on Lu's say-so; a moved teammate gets the new
  app's chat tools.
- Models: webdev on Claude Sonnet 5.5 (not moved back to Cursor automatically); interns on
  Gemini 4 Argon; Claude default Sonnet 5.5; Cursor default Auto.

## Added on 2026-11-20

- A promised time on a board row wakes whoever holds it once it has passed, at night too; a
  restarted teammate is handed its row back after 40 s (seen working with dev at 10:12).
- `asks_owner = [visual, dev, motion]`, `one_at_a_time = [visual, dev]`. In Lu's DM with the visual
  designer the two work alone (her test of whether fewer hands gives better first drafts).
- Activity: a delivery links only the row it opens with; an acknowledgement is not a delivery; a
  result answers the instructions it opens with; several instructions get a pair of buttons each.
- Numbers on 11-20, 07:00–16:40, two channels: project manager 183 messages, 60 of them to Lu;
  Lu 125 messages; "no record of the last round" 3 times (10 the day before); right the first
  time 6 of 27 (partly judged from keywords, so rough).
- All teammates were restarted on the new wrapper by 10:15.

## Open

1. After her presentation on 11-20: restart pm, dev, qa and the others so they get the recap and
   the new session rule. visual, visualqa and motion were restarted on 11-19 at 22:20.
2. Check with real work whether design got better. If not, ask for the conversation and trace
   that one case; do not add rules from inference.
3. Count the project manager's cards to Lu again (21 in 11 hours on 11-19).
4. In about a week: how many deliveries missed "Done, to check", and whether the first-time-right
   number can be trusted.
5. Not started: a check at start-up that a teammate has its chat tools; clearing 7 stale mentions
   of Buzz in the rules; whether `@grok` is an outside bot (needs Lu); renaming 视觉校正 so it is
   not confused with 视觉设计师 (needs Lu); a monthly read-only audit of the rules.
6. Lu's side: mini prevent-sleep, Cursor app login, `gh auth login` for `lujinixdbot88`, delete
   `lu-migrate.tgz` on both machines after checking, Tailscale Serve if the ts.net address fails.

## 11-21 skills
- Skill limit by role is live (`[team.skills]` in config.toml, `scranton_skills.py`); all teammates restarted on it, pm and visual last (about 16:00).
- Composer shows the skills of whoever the message @mentions (`static/scranton-skills.js`), commit 8018a51.
- Open: plugin/account skills (figma, product-management, design, critique, pdf-viewer on Claude; figma, google-drive, documents, presentations, sites, spreadsheets on Codex) still load for everyone; waiting for Lu to say which role keeps which plugin. How to switch a plugin off per teammate is not verified yet.

## 11-24 stop check
- `tools/stop_check.py` runs as a Claude Code Stop hook for `[team.stop_checks] agents` (dev, webdev), written into each teammate's own settings file by `scranton_skills.launch_args`. Checks the branch's change: tsc errors in touched files, font sizes new to that top-level folder. Sent back at most twice per change. Log: `data/stop-check/log.jsonl`.
- Not yet seen working in a real Claude Code session on the mini: after Update + restart of dev and webdev, look at the log.

## 2026-11-26 模型额度用完：不丢活、写 PR 代码的不降级

- 原因（11-25 13:11 visintern）：PM 派活 14 秒后撞 Argon 额度，Scranton 以它的名字发了「…has used up its quota…」并重启。重启后的两条接活路径都落空：wrapper `_resume_unfinished` 把这条通知当成它的回复；`_sc_resume_text` 只认看板上它名下「在做」的行，而这行刚派还没改到它名下。
- 修：Scranton 代队友发的 5 种额度通知都带 `metadata={"auto": True}`（`app._AUTO_NOTE`），`wrapper._replied_since` 不算它们。
- `[team.model_limit] hold = ["gemdev"]`：名单里的人撞模型额度不换低一档，记进 `data/model_fallback.json`（`held: true`），以 Scranton 名义 @pm 一次（带手上的行），恢复时间到了由 `_sc_model_back_once` 原模型重启。其他人照旧降到 Flash。
- 测试：`tests/test_model_limit_hold.py`。

## 2026-11-26 接回、探索先复述目标（Lauren Tan 的两句提示词）

- **接回**：频道名旁的「Catch up」按钮（`static/scranton-catchup.js`），或输入 `/接回`、`/catchup`。`POST /api/scranton/catch-up {channel}` → `scranton_catchup.py` 从聊天和看板取事实：Lu 在这个频道上一次自己打字的消息（最近 15 分钟的、代发的、斜杠命令不算），之后的消息数、上线的行、在动的行、所有「等你」的行。没有任何变化就由 Scranton 直接回一句，不叫人；否则以 Scranton 名义 @pm（DM 里 @ 那位队友）写一条：做完了什么 + 等她定的（每项两句背景 + A/B/C，最多 5 项）。同一频道 2 分钟内只问一次。
- **探索先复述目标**：`mcp_bridge._restate_first`。6 小时内被「@某人 探索｜」派活的人，在这个频道发的第一条消息里要有一行「目标：…」（之前说过就放行），否则 Not sent。两行发给派活的人；派活的是 Lu 就发给 PM，不 @Lu。发完接着做，不等回复。「照做｜」不受影响。
- 测试：`tests/test_catchup.py`、`tests/test_restate_first.py`。

## 2026-11-26 晚 代码初审、既有问题不挡 PR、设计师按项目分

- 新队友 `review`「代码初审」（Claude Sonnet；Lu 当晚说 ChatGPT 她自己要用、Claude 要多用，所以没放 ChatGPT）。`[team.first_review] agent = "review", final = "qa"`；`mcp_bridge._first_review_gate`：QA、初审、PM、Lu 以外的人把带 PR 链接的消息发给 @qa，而初审没贴过「初审通过」、QA 也没在这个 PR 上说过话，就 Not sent，让它先发 @review。QA 打回后的修复直接回 QA。角色卡 `roles/first-review.md`；QA 卡加「初审先过」。
- QA 和视觉校正角色卡各加一句：main 上本来就有的问题不挡当前 PR，列出来交 PM 另开行。
- PM 角色卡：设计师按项目分（visual：portfolio 和面试相关；visual2：Gratula、man-screen 等；低优先级先 visintern）。
- 测试：`tests/test_first_review.py`。

## 2026-11-28/29 等 Lu 的东西为什么反复出现

- **她的提问不算回答**（`scranton_said.asks_back`，`_sc_board_follow`）：提到某行的回复以前一律算「答过了」。她问「我不知道你需要我干什么」也会把行拿掉，队友一分钟后又放回来。现在提问留在「等你」，备注记「Lu 问了」；以 A/合/可以 这类开头的才算决定。
- **只能她在 GitHub 上点的 PR**（`scranton_merges.lu_only`：改 `.github/workflows/`、`.claude/`、`AGENTS.md`、`CLAUDE.md`、`.design-paths`，或标题「执行：」）：合并卡不许有「合」的选项，必须写 GitHub 和 Merge pull request / Approve（`mcp_bridge._github_only_card`）；这类行她在 Scranton 回什么都留在「等你」，直到 PR 合了（`_sc_github_waits`）。
- **审查都过了 2 小时还没发合并卡**（`scranton_merges.unsent_cards`，`_sc_merge_card_tick`，每 10 分钟）：QA 通过且没有任何「要改」，之后没有 @Lu 的消息、PM 也没说排到几点 → 以 Scranton 名义催 PM 一次。只管 `[team.merge_cards] repos`（默认 LuJin-Portfolio）和只能 Lu 合的 PR；记录在 `data/merge-nudged.json`。
- 文件名和标题只读地从 GitHub 取（`gh api …/pulls/N/files`），缓存 15 分钟；GitHub 读不到就什么都不拦。
- 测试：`tests/test_merges_for_lu.py`、`tests/test_direct_delivery.py`。
- 还没定：「Rules to confirm」停不停（11-23 之后提了 7 条，Lu 全丢了）；收工检查 74 次里 61 次带同样 8 条放行，建议关。

## 2026-11-29 晚

- **回复后还挂在 Activity**：她回了一行 → 队友十几分钟后带图交结果但没 @ 她 → 行一直是「在做 · Lu 回了…」，4 小时后以 No update 挂出来。`_sc_back_to_her`：她答过的行，之后带图、点名「行 N」的结果自动回到「等你」，不提醒她。PM 说「明早发」对合并卡催办只管 12 小时（`HOLD_HOURS`）。
- **四个 Gemini 队友 11-29 02:00 起全停**：11-28 00:13 PM 按 Lu 的话把它们换到 Claude，00:16 又「换回 Gemini」。第二次被当成新的一次搬家，把 Claude 记成了老家；02:00「额度重置换回原来的应用」把它们设成 Claude，teammates.json 里只有 `command: claude` 没有 model，config.toml 的 gemini 模型名就交给了 Claude。修：`sc_lead_move` 搬回老家就是放回去（`_sc_qa_put_back`，模型和思考深度一起恢复），搬去第三个应用保留第一次的老家；`config_loader` 里换了应用又没存 model 的，不再沿用 config.toml 里旧应用的 model 和 effort。线上已手动把四个人设回 Gemini（gemdev 用 Neon）。
- **一天找 Lu 两次**（`[team.digest]`，`mcp_bridge._digest_hold`）：lu-portfolio、client-advisory、eon-slide、general、scranton-feedback 以外的频道，09:00 和 18:00 之后 45 分钟以外 @Lu 发不出去（PM 攒到下一次，别人交给 PM）；她一小时内在频道里说过话、回她的消息、开头「急：」的照发。两条清单在 #dm-pm（`lu-list-0900`、`lu-list-1800`）。旧的 `low-priority-list` 还在，Lu 可在设置里删。
- 测试：`tests/test_digest_and_app_switch.py`。

## 2026-12-09 – 12-13

- **出图**（`scranton_image.py`，`mcp_bridge.make_image`）：Nano Banana 3（`gemini-nano-banana-3`），key `data/keys/google-image`，设置 `data/image-gen.json`（每日 $ 上限、谁能用），账本 `data/image-spend.jsonl`（调用前预扣、失败退回）。普通出图走 generateContent（v1 → v1beta → 去掉 background → responseFormat 逐级退）；mask / continue_from / 透明背景走 Interactions API（`Api-Revision: 2026-05-20`），输出 sha256 → interaction id 记在 `data/image-interactions.json`。图层全留，`<名>-layerN.png`。角色卡：草稿用自己 app 出图，make_image 只用于定稿、准字、透明/图层、准尺寸、改一处、真截图。
- **Gemini 账号额度**（`scranton_routes_plans._sc_account_handover`）：屏幕出现「Individual quota reached」→ 所有 Gemini 队友停到重置，行转 `[team.model_limit] stand_in`。
- **不让旧版回来**（`scranton_versions.py`）：上传按 sha256 识别；Lu 说「不是这张/不对/作废/重做」（引用行不算）标记那张图；之后谁再发被拒；同一张 2 小时内同频道不重发；Lu 不受限。`_picture_check` 拒绝没写明「选项 = 哪张图」的多图选项卡（PR #31）。
- **定稿卡**（`scranton_spec.py`，`spec_card`）：Lu 认可后 Scranton @PM 写 3–8 行可检查的规格，下一版附「照定稿卡做」。`/调动效` 小页面调动效数值。
- **GitHub 上等 Lu 合**（`/api/scranton/to-merge`，Activity 卡，PR #31）：每 10 分钟 `gh search prs --owner lujin88`，正文写只归 Lu 合 / 「执行：」/ design 标签的算她的。
- **一行一个人**（`scranton_rowbrief.py`，`row_brief(channel,row)`，PR #33；PM 卡 PR #34）：收集 Lu 点名「行 N」的原话和回复、做过这一行的人、最后一版；换人时交给接手的人。起因：82 行出图里 37 行被两人以上做过，最多 v15。
- **PM 卡变短**（PR #34）：25 KB → 10 KB，来历原样存 `roles/notes/project-manager-why.md`（不默认加载）。harness-core 的 `AGENTS.md` 同样把合并、备份细则搬进 `docs/`（harness-core #131）。
- **代码整理**（PR #35）：pyflakes 只剩未用 import；wrapper 的 urlopen 都马上 close。服务器日志里 `ASGI callable returned without completing response` 只出现在重启关 MCP 会话时，不是 bug。
- 等 Lu 合：#31 #33 #34 #35、harness-core #131；合完 `update/check` + `update/apply` 部署。

## 2026-12-16

- **视频要逐帧过、通过绑文件**（`scranton_motioncheck.py`，`frame_sheets(path)`，`mcp_bridge._video_needs_pass`）：起因是 agent-monitor 行 9 两次「视觉通过」，其实浣熊第 85–89 帧半透明叠化、98→99 换了一张画，熊 31→32 从站直接到坐。现在 `frame_sheets` 把视频每一帧排成带帧号和时间的帧表（16 帧一张），存在 `data/motion-checks/<sha256>/`。任何人（除 visualqa、Lu）在项目频道 @Lu 附视频或 GIF，这个文件的 sha 前 12 位必须出现在同频道 visualqa 的「视觉通过 <sha>」行里，而且那个 sha 有帧表，否则发不出去；重新导出就要重新验。「未验：原因」开头可以绕过，Lu 能看到。
- **试过但没用的自动叠化检测**：拿已知有问题的浣熊片测，它判「通过」（镜头在跟拍，叠化帧不是前后两帧的简单混合），所以没上线。如果以后要做，先用这段片子测：必须抓到第 85–89 帧和第 98→99 帧才能用。
