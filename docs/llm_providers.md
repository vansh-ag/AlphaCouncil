# Phase 5 LLM providers

AlphaCouncil uses its existing HTTPX client and each provider's documented REST endpoint. OpenAI's maintained Python SDK is `openai`. Google's maintained SDK is `google-genai` (import `google.genai`). Their documented Python requirements support Python 3.11. This phase uses REST to keep the locked dependencies unchanged. [OpenAI SDK](https://github.com/openai/openai-python) · [Google Gen AI SDK](https://github.com/googleapis/python-genai)

| Provider and allowlisted model | Documented capability | Account verification |
| --- | --- | --- |
| Gemini `gemini-3.5-flash-lite` | Text JSON Schema through Interactions, 1,048,576 input tokens and 65,536 output tokens; minimal thinking with a combined output cap. | NOT RUN. Google key absent in the verification workspace. |
| OpenAI `gpt-5.4-mini` | Strict JSON Schema through Responses, 400,000-token context and 128,000 maximum output tokens; supports reasoning effort `none` and a cap covering all output tokens. | NOT RUN. OpenAI key absent in the verification workspace. |

Model support was reviewed on 3 December 2026. A documented model can be unavailable to an account or project. A successful metadata lookup checks model visibility at that moment. Billing, quota and successful generation are separate. [Gemini model](https://aistudio.google.com/docs/models/gemini-3.5-flash-lite) · [OpenAI model](https://developers.openai.com/api/docs/models/gpt-5.4-mini)

## Configuration and selection

Set `GOOGLE_API_KEY` or `OPENAI_API_KEY` in the ignored local dotenv. `DEFAULT_LLM_PROVIDER=gemini` selects the provider when the request omits it. The model must be selected explicitly or through that provider's optional `GEMINI_DEFAULT_MODEL` or `OPENAI_DEFAULT_MODEL`. Each must match the allowlist. The application starts without credentials and provider/allowlist routes require no outbound calls.

The repository supports `GEMINI_DEFAULT_MODEL=gemini-3.5-flash-lite` and `OPENAI_DEFAULT_MODEL=gpt-5.4-mini`. The local setup's older Gemini model ID fails allowlist validation. `check_apis.py`, `check_llm_models.py`, `/api/v1/council/config` and the council dry run report supported selections or the required configuration variable. They distinguish local configuration from account model access. Choosing an unsupported model returns an error for the selected provider.

Live inference requires `LLM_ENABLE_LIVE_INFERENCE=true` and an explicit research POST or CLI `--live` action. Both roles use the same requested model and provider. Generation never falls back to another provider or model. The legacy `ALLOW_PAID_FALLBACK` setting confers no inference authorization. A provider can resolve a requested alias to a dated revision of the same model family. A different family fails validation.

```powershell
uv run python scripts/check_llm_models.py
uv run python scripts/check_llm_models.py --live --provider gemini
uv run python scripts/run_research.py 'NSE_EQ|INE467B01029'
```

The first command is offline. The second performs one read-only metadata GET per allowlisted model selected. The third previews the evidence without LLM calls. To authorize a later demo, select the provider and model explicitly and pass `--live` after assessing permitted data, account access and budget. The CLI limits that demo to at most two inference dispatches. CLI processes cannot access API runs held in a different process.

## Transport and data handling

OpenAI uses a bearer header and `POST /v1/responses`. Gemini uses an `x-goog-api-key` header and `POST /v1beta/interactions` with the `2026-05-20` API revision. Requests use a portable object schema, local Pydantic validation, no tools, no response chaining, and `store: false`. The adapters enforce an overall per-request timeout and bounded response bytes. They produce provider-neutral usage metadata and stable error codes for authentication, account access, billing, quota, model availability, throttling, timeout, truncation, safety refusal and malformed outputs. Account-model lookups use official model GET endpoints. [OpenAI REST contract](https://developers.openai.com/api/reference/resources/responses/methods/create) · [Gemini REST contract](https://aistudio.google.com/api-reference/interactions-api/create-interaction)

Review the provider's data terms before enabling inference. Google documents different data-use terms for paid and unpaid Gemini usage. Standard OpenAI API data is subject to its abuse-monitoring and application-state retention controls. The request's store flag alone does not confer a retention exemption. Mark locally imported sources `llm_shareable: true` only when they may be sent to the chosen provider. Upstox quotes and analytics without explicitly shareable provenance stay local. Keep credentials and other sensitive data out of imported records. [Gemini terms](https://aistudio.google.com/docs/terms) · [OpenAI data controls](https://developers.openai.com/api/docs/guides/your-data) · [Upstox API usage policy](https://upstox.com/developer/api-documentation/api-usage-policy/)

OpenAI and Gemini rate limits depend on account tier and the selected model. The service honors short `Retry-After` values within its run deadline and otherwise reports the provider failure. It does not treat API key presence as proof of access. [OpenAI rate limits](https://developers.openai.com/api/docs/guides/rate-limits) · [Gemini rate limits](https://aistudio.google.com/docs/rate-limits)
