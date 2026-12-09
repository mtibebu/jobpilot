# Using JobPilot from different AI apps

JobPilot is a local command-line tool. Any AI agent that can run commands on your computer can drive it with the
`jobpilot` skill; chat apps without a terminal can't run it themselves.

| Where | How | Notes |
|---|---|---|
| **Claude Code** (terminal, desktop app, IDE) | `/plugin install jobpilot --marketplace mtibebu/jobpilot`, then ask in plain language | Recommended. The skill loads automatically when you talk about your job search. |
| **Claude Desktop / Claude app with a linked computer** | Install the CLI yourself (`pipx install git+https://github.com/mtibebu/jobpilot`), then ask Claude to "use JobPilot" | Works wherever Claude can run commands on your machine. Point it at `skills/jobpilot/SKILL.md` if it doesn't pick the skill up. |
| **OpenAI Codex** (CLI, IDE, app) | Clone the repo and open it, or install the plugin from `.codex-plugin/` | Codex reads `AGENTS.md` and the skill in `.agents/skills/jobpilot/`. |
| **ChatGPT** (chat app) | Use it through Codex, which runs on your machine | The ChatGPT chat app can't run local commands. You can still paste a posting and your resume and ask it to follow `skills/jobpilot/SKILL.md` by hand, but nothing is tracked. |
| **Other agents** (Cursor, OpenCode, Gemini CLI...) | Clone and open the repo | Most read `AGENTS.md`; point them at the skill if not. |
| **No agent** | Use the CLI directly | See the [user guide](docs/GUIDE.md). |

Model calls JobPilot makes itself (scoring, tailoring) go to Anthropic: with an API key, or through your own
Claude subscription via the Claude Code CLI (`jobpilot setup --backend claude_code`). That's independent of
which agent you chat with.
