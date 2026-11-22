# Edge Cases & Heuristics: comprehend-problem

- When saving formal rubric output (such as JSON graphs or structural mappings) to temporary text files, you MUST explicitly force UTF-8 encoding (e.g., avoiding native PowerShell `>` redirection) to prevent downstream file-reading errors in `view_file`.
- **Iterative Retrieval Loop (Unfamiliar Codebases)**: When exploring an unfamiliar codebase, run up to 3 Dispatch -> Evaluate -> Refine cycles: cast broad searches first, score discovered files `0.0..1.0` for relevance, refine subsequent queries using exact domain terminology discovered in high-scoring files, and stop once at least 3 high-relevance files (`0.8..1.0`) cover the end-to-end data flow.
