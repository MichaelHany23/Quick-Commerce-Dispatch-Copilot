# DispatchIQ Copilot Gateway (`apps/copilot_gateway`)

Thin, secret-authenticated HTTP gateway between the DispatchIQ API and a local quantized LLM
(Ollama or llama.cpp). The gateway only translates dispatcher instructions into strict,
schema-validated `CopilotProposalOutcome` payloads—it never executes SQL, runs code, or
mutates live dispatch plans.

## Local Setup (Workstation GPU)

1. Pull a reviewed quantized model (verify license terms in `docs/licenses.md` before commercial use):
   ```bash
   ollama pull qwen2.5:7b-instruct-q4_K_M
   ```
2. Keep Ollama bound to `127.0.0.1:11434`. Never expose the raw Ollama/llama.cpp port directly to the internet.
3. Configure environment variables out of band (never commit secrets):
   - `COPILOT_GATEWAY_AUTH_TOKEN` (required bearer token verified with constant-time comparison)
   - `COPILOT_PROVIDER_KIND` (`ollama` | `llamacpp` | `disabled`)
   - `COPILOT_LOCAL_MODEL_URL` (default `http://127.0.0.1:11434`)
   - `COPILOT_LOCAL_MODEL_NAME` (default `qwen2.5:7b-instruct-q4_K_M`)
   - Optional remote fallback: `COPILOT_FALLBACK_API_URL`, `COPILOT_FALLBACK_API_MODEL`, `COPILOT_FALLBACK_API_KEY`
4. Expose only the gateway behind Cloudflare Tunnel with authentication enabled.

## Fallback Order

1. Local model provider (`ollama` or `llamacpp`)
2. Permitted remote API provider (only if explicitly configured)
3. Structured-form fallback (`status="fallback_structured_form"`, `fallback_mode="structured_form"`, `outcome=null`) so dispatch operations continue cleanly when the local workstation is offline.
