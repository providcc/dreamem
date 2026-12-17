# Dreamem for Claude Code

Install Dreamem with `uv tool install --editable .`, run `dreamem init` and `dreamem attach --client claude`, then load this
directory with `claude --plugin-dir`. The plugin exposes six user memory tools,
injects an index at startup and before compaction, and collects redacted user
messages at session end. If you configure a Dream model, that model receives
inbox text and selected memory content. See the [project guide](https://github.com/providcc/dreamem)
for configuration, privacy limits and removal instructions.
