---
name: intent
description: Use when someone asks for new work, before any spec or code. Turn the ask into design/changes/<date>-<slug>/intent.md from the template, one outcome in the owner's words, and push back when it is too big or vague.
---
# Intent: one outcome the owner would sign as written

Template: `design/templates/intent.md`. Output: `design/changes/<YYYY-MM-DD>-<slug>/intent.md` on the work's
feature branch.

## Steps
1. Read the standards (`.claude/skills/`), `analysis/repo-map.md` (refresh it with the comprehend skill if it is
   older than the base branch) and the decisions the ask touches.
2. **Size it.** One intent = one outcome a person can see working on one real case. Push back when:
   - it has two outcomes joined by "and" (split; the rest goes to "Not in this intent" worded as tickets);
   - nobody can say who has the problem or what they cannot do today;
   - it names a solution but no problem ("add a Kafka tab"): ask what the person is trying to do;
   - it breaks a standard skill (say which one and offer the compliant version).
3. **Ask the open questions** you cannot answer from the repo. Each gets an owner and a date. In the repo, name
   the role (domain owner, platform owner, data steward); the person's name goes in the ticket (company-free skill).
4. Write the intent from the template. The problem is in the owner's words, quoted where possible.
5. Commit it as a draft on its branch. The owner approves the intent before a spec is written.

## A good intent
- Problem: who has it, what they cannot do today, in their words.
- Outcome: one sentence, observable, no implementation.
- Result checked on one real case: the exact synthetic case and what the person will see.
- Constraints: the standards and decisions that bind it, by name and number.
- Fits on one screen.
