# scu-tronclass-cli

讓你的 AI Agent 直接幫你看東吳大學 [TronClass](https://tronclass.scu.edu.tw)：查作業、看公告、下載教材、交作業，不用再開瀏覽器一頁一頁點。

裝好之後，用平常說話的方式問就可以了：

> 「我這週還有哪些作業沒交？」
>
> 「老師最近公告了什麼？」
>
> 「幫我下載作業三的附件，並整理作業要求。」
>
> 「幫我把 report.pdf 交到作業三。」

> [!IMPORTANT]
> 這是學生自製的非官方工具，與東吳大學及 TronClass 官方無關。網站改版時工具可能會突然失效，交作業等重要的事，請務必再到 TronClass 網站確認一次。

## 用 AI Agent 寫作業，差在哪裡？

| 步驟 | 以前 | 現在 |
|---|---|---|
| 1. 拿到作業 | 自己開瀏覽器，從 TronClass 下載檔案，再放進課程資料夾 | AI Agent 下載檔案，放進你指定的資料夾 |
| 2. 了解要求 | 自己複製老師的作業說明，貼給 AI | AI Agent 直接讀取作業說明 |
| 3. 完成作業 | AI 協助完成作業 | AI Agent 協助完成作業 |
| 4. 檢查 | **你檢查 AI 的成果** | **你檢查 AI Agent 的成果，確認後同意繳交** |
| 5. 繳交 | 自己開瀏覽器，上傳檔案並繳交 | AI Agent 幫你上傳並繳交 |

搬檔案、複製貼上這些雜事交給 AI Agent，你只要專心檢查內容。

**一般的 AI 聊天機器人做不到這些事**，你需要能在電腦上執行指令的 AI Agent，例如 Claude Code、ChatGPT Codex 或 Google Antigravity。

每門課對使用 AI 的規定不同，請先確認老師是否允許；交出去的作業，仍然由你自己負責。

## 可以做什麼

- 列出待辦作業與截止時間，並標示交了沒
- 查看課程公告與全校公告
- 查看作業說明、老師的附件、繳交紀錄、成績與評語
- 下載老師提供的檔案
- 上傳檔案到「個人資源」
- 繳交個人或小組作業：會先讓你確認作業和檔案，你同意後才會送出
- 撤回已繳交的作業：需老師開放撤回，且作業尚未截止、尚未評分
- 儲存多個帳號並快速切換

## 不能做什麼

- **不支援 Windows 和 Linux**，目前只能在 Mac 上使用
- 不能作答測驗或考試、不能點名簽到、不能在討論區發文
- 不能補交已截止的作業，請到 TronClass 網站操作
- 不會自動監控或推播通知，你問的時候才會去查
- 不支援其他學校的 TronClass

## 如何使用

你需要一台 Mac、東吳大學的 TronClass 帳號，以及一個**能在你的電腦上執行指令的 AI Agent**，例如 Claude Code、ChatGPT Codex 或 Google Antigravity。只能在網頁上聊天的 AI 沒辦法安裝。

**把下面這段話貼給你的 AI Agent，剩下的交給它：**

```text
請閱讀 https://github.com/chenpaul2005/scu-tronclass-cli 的 README，
依照「For AI agents」的步驟幫我安裝並設定好。
需要我自己操作的地方，請一步一步告訴我怎麼做。
```

唯一需要你親自做的是**登入**：Agent 會請你打開「終端機」，自己輸入學號和密碼。輸入密碼時畫面不會顯示任何文字，這是正常的，輸入完按 Enter 即可。

之後想更新或移除，也直接請 Agent 處理就好。

## 帳號與隱私

- **不要把密碼告訴 AI Agent，也不要貼在對話裡。** 密碼只在終端機輸入，而且只會傳送到學校的 TronClass 登入頁面。
- 你可以選擇只保留登入狀態（過期後要重新輸入密碼），或把學號和密碼存進 Mac 的「鑰匙圈」，方便之後自動登入。
- 如果選擇儲存密碼，在你的 Mac 帳號下執行的其他程式也有可能讀取到它，請只在自己信任的電腦上使用。
- Agent 讀到的公告、作業內容和成績，會傳送給你使用的 AI 服務。

## 其他學校

本專案只維護東吳大學的版本，不會支援其他學校。歡迎 fork 後改成你們學校的版本，並換一個名稱以免混淆。可以從這些地方改起：

- `scu_tronclass_cli/client.py`：網址 `BASE_URL` 與登入流程 `login()`
- `scu_tronclass_cli/download.py`、`upload.py`：檔案伺服器 `MEDIA_HOSTS`、`UPLOAD_HOSTS`

## 授權

[MIT](LICENSE)

---

## For AI agents

You are probably here because a student asked you to set this tool up. Follow
these steps in order. Explain things to the user in Traditional Chinese (Taiwan)
unless they use another language, and assume they have never used a terminal.

**Never ask for, type or read the user's password, and never run `tronclass login`
or `tronclass accounts add` yourself.** The user does that in step 4.

### 1. Check the Mac

- `uname -s` must print `Darwin`. On anything else, stop and tell the user that
  only macOS is supported.
- `xcode-select -p` must succeed, because installing needs `git`. If it fails, run
  `xcode-select --install`, ask the user to finish the dialog, and wait for it.

### 2. Install the command

It needs [uv](https://docs.astral.sh/uv/getting-started/installation/), which also
provides Python 3.12+ if it is missing. If `uv` is not installed, tell the user
what it is and get their OK, then run `brew install uv` or, without Homebrew,
`curl -LsSf https://astral.sh/uv/install.sh | sh`.

```sh
uv tool install git+https://github.com/chenpaul2005/scu-tronclass-cli
uv tool update-shell
tronclass --version
```

If `uv` or `tronclass` is not found right after installing, your shell still has
the old `PATH`; both are normally in `~/.local/bin`.

### 3. Install the skill

[`skills/scu-tronclass-cli/SKILL.md`](skills/scu-tronclass-cli/SKILL.md) tells you
which command answers which question, how to read the output, and the rules for
submitting homework. Save it in the folder you load personal skills from:
`~/.claude/skills` for Claude Code, `~/.agents/skills` for Codex and Google
Antigravity.

```sh
SKILLS_DIR=~/.claude/skills    # change this for other agents
mkdir -p "$SKILLS_DIR/scu-tronclass-cli"
curl -fsSL https://raw.githubusercontent.com/chenpaul2005/scu-tronclass-cli/main/skills/scu-tronclass-cli/SKILL.md \
  -o "$SKILLS_DIR/scu-tronclass-cli/SKILL.md"
```

If you do not support skills, add its contents to your persistent instructions.
Then **read the file now and follow it**; it may not load by itself until the next
session.

### 4. Have the user sign in

Explain the two choices and let the user pick:

| Command | What is kept in the macOS Keychain |
|---|---|
| `tronclass login` | Only the session. They type the password again when it expires |
| `tronclass accounts add main` | The session, student number and password, so `tronclass switch main` can sign in again without them |

Ask them to open a **new** window in the Terminal app (終端機), run the command they
picked, and enter their student number and password there. Tell them the password
stays invisible while they type. Then wait for them to say it worked.

### 5. Check that it works

```sh
tronclass doctor --json
tronclass todos --json
```

`doctor` should return `"ok": true` with the user's name. Finish by telling the
user what is due, and give them two or three examples of what they can ask you.

### Update and uninstall

- **Update:** `uv tool upgrade scu-tronclass-cli`, then repeat step 3 to refresh the
  skill.
- **Uninstall:** with the user's OK, run `tronclass accounts remove LABEL` for each
  account in `tronclass accounts --json`, then `tronclass logout`,
  `uv tool uninstall scu-tronclass-cli`, and delete the skill folder.

### Good to know

- Only `upload`, `submit` and `retract` with `--apply` change anything on TronClass.
  Without `--apply` they show a preview and send nothing.
- These have automated tests but have not been tried on the live site with
  `--apply`: `submit --file` in one step, and submitting group homework. After using
  either, ask the user to check the website.
- To work on the code: Python 3.12+, standard library only at runtime. Run
  `python3 -m unittest discover -s tests`, `uvx ruff check .` and
  `uvx ruff format --check .`. Tests never contact TronClass.
