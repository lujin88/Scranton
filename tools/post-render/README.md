# post-render：LinkedIn / X 帖子视频，一条命令出片

Lu，12-15：「Grok 出文案很快……图片格式也已经定了嘛，我不理解为什么每次都那么慢」，一周想发三篇，系列化。
慢在每篇都让设计重新定一遍样子。这里样子定死在 `template.html`，一篇帖子只需要：文字 + 每句用哪个角色的哪张图。

```
node tools/post-render/render.mjs <帖子文件夹>/script.txt --cast <角色包> --out <帖子文件夹>/out
```
约 20 秒出 `post.mp4`（1080×1350，4:5，30 fps，无声）、`cover.png`（封面）、`sheet.png`（每一幕一张，给 Lu 看的那张卡）。

## 脚本格式（让 Grok 在文案下面照这个写）

```
SERIES: Pick 3 #1
HANDLE: lujin.me
CAST: designer = Designer agent, reviewer = Reviewer agent
designer[happy]: Done! Looks great.
reviewer[typing]: Contrast fails. Error state missing.
designer[shrug]: It's subtle.
reviewer[look-up]: Subtle is a blocker.
END designer[happy]: Rules end the argument. Taste comes after.
- Pass/fail before taste.
- Rank the rest: P0 blocks release.
- Decide "done" before you start.
```
- 一行一幕：`角色[姿势]: 这一幕的话`。一句话 4–10 个词最好，长了停留时间自动变长（最长 4.6 秒）。
- `END` 一页收尾：标题 + 最多 3 条，姿势可选。

## 角色包（cast）

```
cast/
  paper.png            可选：1080×1350 的纸张底
  designer/avatar.png  头像，正方形，≥ 512 px
  designer/happy.png   每个姿势一张；名字就是脚本里方括号里的词
  designer/neutral.png 找不到的姿势会用它（并在输出里说一声）
  reviewer/...
```
姿势图：透明底 PNG，同一角色比例、朝向、线条一致，宽 ≥ 1500 px。试跑用的角色包在 Lu 的 Mac 上 `~/Scranton/data/post-cast/`（从 12-13 认可的四格图裁的小图，糊是正常的；有 Lu 的形象，所以不进仓库）。

## 参考卡（先学再做，Lu 12-15）

参考：
1. Duolingo 答题反馈（`docs/motion.md` 第 39–41 行在 harness-core，出处 blog.duolingo.com/building-character）：每次操作只给小反应，大动作留给完成。
2. Duolingo 课程顶部进度条：一眼知道还剩多少。
3. Lu 认可的 Pick 3 #1 四格（`~/Scranton/data/approved/2026-12-13-linkedin-post-row8/keyframes.png`）：奶油纸底、上图下聊天卡、头像 + 粗体名字 + 一句话。

学什么（都在 template.html 里，改它就改全部帖子）：
- 聊天卡「弹」出来：从 86% 放大到略超 100% 再回落，约 0.4 秒（参考 1）。
- 字一个词一个词出，整句 0.6 秒内出完，不打字机慢放（参考 1）。
- 每幕画面只轻微推近 4%，不转场特效（参考 1：小反应）。
- 顶部进度条 + 右下「1 / 5」，看的人知道这是几幕的故事（参考 2）。
- 版式、颜色、字号固定：上图（780 高）下卡片，奶油底 #f7efe2（参考 3）。
- 收尾页：一句结论 + 1–3 条，逐条弹出，角色在右下（参考 1：完成时才有大一点的动作）。

## 没验

- 在 Lu 的 Mac 上实际跑（这里在云端 Linux + Chrome 跑过，Inter 字体；Mac 上会用 SF Pro Rounded / Avenir Next，字宽会略不同）。
- LinkedIn 实际上传后的压缩效果。
