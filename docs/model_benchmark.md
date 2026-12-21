# Free Tool-Calling Model Benchmark (GUIDE §12)

Discovered free tool-calling models from OpenRouter (`14` shown): `prime-intellect/intellect-4:free`, `scaledown/toolcall-fast:free`, `~recursive/flint-latest:free`, `recursive/flint-v1.1:free`, `scaledown/toolcall:free`, `liquid/lfm-3-1.7b:free`, `nvidia/nemotron-3.5-super-vl:free`, `~z-ai/glm-latest:free`, `z-ai/glm-5.3:free`, `nvidia/nemotron-3.5-lightning:free`, `nvidia/nemotron-3-ultra-550b-a55b:free`, `nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free`, `google/gemma-4-26b-a4b-it:free`, `google/gemma-4-31b-it:free`

| Model | Intents | Success | Rate | p50 Latency (ms) | Total Tokens | Actual Cost | List-Price Equiv | Notes |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| `nvidia/nemotron-3.5-lightning:free` | 10 | 10 | 100% | 4984.7 | 15515 | \$0.0000 | \$0.003335 | clean |
| `scaledown/toolcall-fast:free` | 10 | 10 | 100% | 2796.6 | 8452 | \$0.0000 | \$0.001844 | clean |
| `google/gemma-4-31b-it:free` | 10 | 0 | 0% | 171.5 | 0 | \$0.0000 | \$0.000000 | OpenAIRateLimitError: Error code: 429 - Provider returned error; OpenAIRateLimitError: Error code: 429 - Provider returned error; OpenAIRateLimitError: Error code: 429 - Provider returned error |
| `z-ai/glm-5.3:free` | 10 | 0 | 0% | 578.9 | 0 | \$0.0000 | \$0.000000 | OpenAIRateLimitError: Error code: 429 - Provider returned error; OpenAIRateLimitError: Error code: 429 - Provider returned error; OpenAIRateLimitError: Error code: 429 - Provider returned error |

**Selected primary model:** `scaledown/toolcall-fast:free` (success rate 100%, p50 2796.6 ms).
