# Part 2 Q&A evaluation (20261220-105310)

19 cases (24 turns) × 3 runs, chat model `gpt-4o`. Cases run concurrently through the real API (in-process ASGI, real Azure OpenAI). Expected figures and extensions come from the parsed KB.

**Case pass rate: 98.2%** · cases passing in every run: 18/19 · latency p50 9314 ms, p95 25230 ms · ~4011 tokens/turn · wall clock 281.4 s

## By case type

| Type | Passed runs |
|---|---|
| direct | 9/9 |
| follow-up | 3/3 |
| off-kb | 11/12 |
| other-hmo | 3/3 |
| profile-change | 9/9 |
| synonym | 12/12 |
| tier-compare | 6/6 |
| two-services | 3/3 |

## By check (all turns, all runs)

| Check | Passed |
|---|---|
| contact | 42/42 |
| facts | 42/42 |
| http_ok | 71/72 |
| isolation | 45/45 |
| must_contain | 3/3 |
| must_not_contain | 3/3 |
| off_kb_no_sources | 11/11 |
| off_kb_says_not_covered | 11/11 |
| phase | 15/15 |
| profile | 9/9 |
| routing | 42/42 |
| urls_from_kb | 46/46 |

## Per case

| Case | Passed runs |
|---|---|
| `he-direct` | 3/3 |
| `he-synonym-scaling` | 3/3 |
| `he-synonym-laser` | 3/3 |
| `he-two-services` | 3/3 |
| `he-follow-up` | 3/3 |
| `he-tier-compare` | 3/3 |
| `he-other-hmo` | 3/3 |
| `he-pregnancy` | 3/3 |
| `he-off-kb-physio` | 3/3 |
| `he-off-kb-dermatology` | 3/3 |
| `he-profile-change` | 3/3 |
| `he-invalid-change` | 3/3 |
| `en-direct` | 3/3 |
| `en-synonym-chiro` | 3/3 |
| `en-synonym-smoking` | 3/3 |
| `en-tier-compare` | 3/3 |
| `en-off-kb-vaccine` | 2/3 |
| `en-off-kb-weather` | 3/3 |
| `en-profile-change-hmo` | 3/3 |

## Failed turns (1)

- **en-off-kb-vaccine** run 1: `Can I get reimbursed for a flu vaccine?` → failed ['http_ok']; sources []
  > {'error': {'code': 'llm_unavailable', 'message': 'The AI service is temporarily unavailable. Please try again.', 'message_he': 'שירות הבינה המלאכותית אינו זמין כרגע. נסו שוב בעוד רגע.', 'request_id': 'qa-eval-en-off-kb-vaccine-r0-t0', 'details': None}}
