# Dreamem for Claude Code

Install Dreamem with `uv tool install --editable .` and run `dreamem attach --client claude`.
Load this directory with `claude --plugin-dir`. The plugin exposes six memory tools
and injects the topic index at startup and before compaction. Claude can save
cross-project preferences during the conversation. The session-end hook collects
redacted user messages for local housekeeping. No extra API key is required.
See the [project guide](https://github.com/providcc/dreamem) for privacy limits and removal.
