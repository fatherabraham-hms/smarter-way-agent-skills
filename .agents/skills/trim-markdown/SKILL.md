---
name: trim-markdown
description: Trim Markdown to essential instructions, decisions, tradeoffs, and surprising constraints; use when reducing documentation or prompt text.
---

# trim-markdown

Apply to every Markdown file in scope.

1. Read the referenced code, configuration, and command help before editing.
2. Delete anything already clear from those sources, including implementation summaries and repeated instructions.
3. Keep only:
   - facts the artifacts do not reveal;
   - instructions required to act;
   - rationale and tradeoffs for major choices;
   - hard-to-reverse decisions and surprising constraints.
4. Preserve meaning, useful links, navigation headings, and examples that remove ambiguity. Remove introductions, repetition, hedging, and decorative prose.
5. Re-read each result. Check that retained claims match the artifacts and that every file in scope was considered.

The code is the explanation. Markdown records only the context the code cannot provide.
