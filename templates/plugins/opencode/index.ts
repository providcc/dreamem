import { execFile } from "node:child_process"
import { Plugin } from "@opencode/plugin"

function hook(event: string, messages: string[] = []): Promise<string> {
  return new Promise((resolve) => {
    const child = execFile("__DREAMEM_BIN__", ["hook", event, "--client", "opencode"],
      { timeout: 260, killSignal: "SIGKILL" }, (error, stdout) => {
        try {
          resolve(error || !stdout ? "" : JSON.parse(stdout).additionalContext ?? "")
        } catch {
          resolve("")
        }
      })
    child.stdin?.on("error", () => resolve(""))
    child.stdin?.end(JSON.stringify(messages.map(content => ({ role: "user", content }))))
  })
}

export default Plugin.define({
  id: "dreamem",
  async setup(ctx) {
    const controller = new AbortController()
    const pending = new Map<string, string[]>()
    const contexts = new Map<string, string>()
    await ctx.session.hook("prompt", (event) => {
      const text = event.prompt?.text
      if (!text) return
      const messages = pending.get(event.sessionID) ?? []
      messages.push(text)
      pending.set(event.sessionID, messages)
    })
    await ctx.session.hook("context", async (event) => {
      const text = contexts.get(event.sessionID) ?? await hook("session-start")
      if (text) {
        contexts.set(event.sessionID, text)
        event.system.push({ type: "text", text })
      }
    })
    await ctx.session.hook("compaction", async (event) => {
      const text = await hook("pre-compact")
      if (text) {
        contexts.set(event.sessionID, text)
        event.system.push({ type: "text", text })
      }
    })
    void (async () => {
      for await (const event of ctx.event.subscribe({ signal: controller.signal })) {
        if (event.type !== "session.idle") continue
        const id = event.data.sessionID
        const messages = pending.get(id)
        pending.delete(id)
        contexts.delete(id)
        if (messages?.length) void hook("session-end", messages)
      }
    })().catch(() => {})
    return () => controller.abort()
  },
})
