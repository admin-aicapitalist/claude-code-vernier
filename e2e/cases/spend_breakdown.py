"""Spend per agent and per run (issue #26, a reader's request: "I want spend per agent and per run,
so the expensive one shows up the same day").

Two real `claude -p` runs with the plugin, in a throwaway project: the first waits for an Explore
subagent, the second starts a general-purpose subagent in the background. Their transcripts (and
nothing else from this machine) are then read by the plugin's report: once through its MCP tool,
for the numbers the verdict is taken from, and once as a person asks for it, `/vernier:spend`.
"""

KIND = "spend"
ISSUE = "https://github.com/admin-aicapitalist/claude-code-vernier/issues/26"
TITLE = "Spend per agent and per run, from real subagent runs"
CLAIM = (
    "The report lists spend per agent (the main thread and each subagent type) and per run (a "
    "session, a claude -p job, a background task), and each table adds up to the same total."
)
FILES = {"notes.md": "# Notes\n\nThe build uses make.\n", "app.py": "def main():\n    return 42\n", "README.md": "# Demo\n"}
RUNS = [
    {
        "name": "run 1: claude -p, waits for an Explore subagent",
        "prompt": "Use the Agent tool with subagent_type Explore (quick) to find which file defines "
        "main() and what it returns. Wait for it, then answer in one line.",
        "expect_agent": "Explore",
    },
    {
        "name": "run 2: claude -p, a general-purpose subagent in the background",
        "prompt": "Use the Agent tool with subagent_type general-purpose and run_in_background true "
        "to read notes.md and say which build tool it names. When it has finished, answer in one line.",
        "expect_agent": "general-purpose",
        "expect_background": True,
    },
]
NOT_TESTED = [
    "the same-day flag on real history (it needs 3 earlier days; the unit tests cover it)",
    "the share of the five-hour window (needs a learned rate on a real plan account)",
    "an interactive session (both runs are claude -p; interactive sessions are read the same way)",
]
