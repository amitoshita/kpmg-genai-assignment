# Prompt changelog (Part 2)

Loaded by `shared.prompts.load_prompt`, which picks the highest `vN`. Every LLM call logs its prompt id.

## collection
- **v3**: Every reply asks for all still-missing details, briefly and grouped. In a v2 transcript (turns 2–3) the tier was missing but never requested. The server now also sends readable bilingual labels for missing fields, and adds an explicit `ask_user_for` list to every `update_user_info` result. Before this, the only up-to-date list after a tool call was raw field names in the tool result; the list in the system prompt is from the start of the turn.
- **v2**: English replies show English names for fund, tier and gender; v1 showed the stored Hebrew values ("Gender: זכר"). The assistant uses gender-neutral first-person Hebrew; v1 switched between צריך and צריכה.
- **v1**: Collects details through conversation, driven by the `update_user_info` and `confirm_user_info` tools. Server-side validation results are fed back to the model. There is an explicit summary-and-confirmation step, and the model replies in the user's language. The current server-validated state is injected into the prompt each turn, because the server keeps no memory between requests.

## qa
- **v2**: Use only phone numbers and URLs from the returned contacts, and never invent link titles. v1 labelled a Clalit dental URL "כללית סמייל" and suggested a homepage that isn't in the KB for a question the KB doesn't cover. Gave no contacts for uncovered topics. English answers use English fund and tier names. Gender-neutral first-person Hebrew; the user is addressed by their stated gender.
- **v1**: Gives the model the KB catalog for routing. The `search_services` tool is mandatory and takes exact category/service names plus a Hebrew keyword query. This is needed because ada-002 Hebrew similarity is compressed (see README). Answers are grounded in the returned records, cite the category and service, and include the phone line, extension and link. The model says so explicitly when the KB doesn't cover a question.
