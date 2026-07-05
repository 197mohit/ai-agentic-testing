#!/usr/bin/env node
/**
 * One-shot Cursor Agent.prompt for QACopilot cursor_auto provider.
 * Requires: npm install @cursor/sdk (from QACopilot/ or global).
 *
 * Reads prompt from stdin; writes JSON { text, status, model, error } to stdout.
 */
import { Agent } from "@cursor/sdk";

// Prevent MaxListenersExceededWarning — @cursor/sdk adds abort listeners per call.
// Default Node.js cap is 10; raise to 50 to survive multi-repair batches.
process.setMaxListeners(50);

const model = process.env.CURSOR_MODEL || "composer-2";
const cwd = process.env.CURSOR_LLM_CWD || process.cwd();
const apiKey = process.env.CURSOR_API_KEY || "";

async function main() {
  const chunks = [];
  for await (const chunk of process.stdin) {
    chunks.push(chunk);
  }
  const prompt = Buffer.concat(chunks).toString("utf8");
  if (!apiKey) {
    console.log(JSON.stringify({ error: "CURSOR_API_KEY not set", status: "error" }));
    process.exit(1);
  }
  if (!prompt.trim()) {
    console.log(JSON.stringify({ error: "empty prompt", status: "error" }));
    process.exit(1);
  }
  try {
    const result = await Agent.prompt(prompt, {
      apiKey,
      model: { id: model },
      local: { cwd, settingSources: [] },
    });
    const text = result?.result ?? result?.text ?? "";
    console.log(
      JSON.stringify({
        text,
        status: result?.status ?? "finished",
        model,
      }),
    );
  } catch (err) {
    const message = err?.message || String(err);
    const retryable = err?.isRetryable === true;
    console.log(
      JSON.stringify({
        error: message,
        status: "error",
        retryable,
        model,
      }),
    );
    process.exit(2);
  }
}

main();
