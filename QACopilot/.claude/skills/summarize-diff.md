# Skill: summarize-diff

Generate a business-context-aware diff summary for QA review.

## Inputs
- git diff stat
- Full diff text (may be truncated)
- Changed files list
- Commit log
- Project context
- Service memory

## Output structure
```markdown
## Diff Summary: <ticket>

### What Changed
[2-3 sentences from business perspective]

### Changed Files
| File | Type | Change |
|------|------|--------|
| src/main/.../MerchantStatusController.java | Controller | Modified endpoint |

### API Impact
- [endpoint] — [change description]

### DB Impact
- [table] — [change description] (or "None")

### Integration Impact
- [downstream service] — [impact] (or "None")

### Risk Level
[HIGH | MEDIUM | LOW] — [one-line reason]

### QA Focus Areas
1. [specific area to test]
2. ...
```

## Notes
- Always read service memory to understand integration points
- Truncate diff at 6000 chars before sending to LLM
- diff stat is always sent in full (never truncate stat)
- Use Gemini for diffs > 200 files (large context advantage)
