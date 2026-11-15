# Edge Cases & Heuristics: iso-24495

- **Precision-First Fact Preservation**: Never delete a numeric value, legal or technical condition, scope qualifier, or genuine uncertainty hedge during an ISO 24495-1 rewrite; emit a single `Kept as-is:` line when retaining technical terms for accuracy.
- **Mixed-Language Technique Routing**: Route bilingual English and Traditional Chinese input through the dominant language's technique reference while adding a brief parenthetical plain-language gloss on first mention of untranslated proper nouns or technical terms.
- **Human-Reader vs. Machine-Grammar Boundary**: Apply ISO 24495-1 only to prose read by humans, leaving formal code, schemas, CLI commands, and deterministic machine-parsed markers unaltered.
