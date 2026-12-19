# Prompt changelog

Prompts are loaded by `shared.prompts.load_prompt`, which picks the highest `vN` by default. Every LLM call logs the version it used (`prompt_version`), and so does every eval result.

## extract_283_system
- **v2**: Signature is the text to the left of "חתימה". The applicant name after "שם המבקש" is not a signature. This fixes ex2, where v1 returned "שלמה הלוי" as the signature. Clarified that the generic "member" checkbox alone gives `healthFundMember = ""`; this is now also enforced by an enum in the schema. Gender is limited to the printed labels.
- **v1**: Initial version. Gives the model three OCR views (layout rows with x-ranges, checkbox-label pairs, markdown), a field glossary (EN↔HE), DDMMYYYY box dates, the printed-0 phone rule, and verbatim copying.

## extract_283_user
- **v1**: Template with the three OCR views.
