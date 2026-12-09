# Glossary

## Purpose

Terms used in code and UI.

| Term | Meaning |
|---|---|
| mode `full` | I never commented: review `base..head` |
| mode `follow-up` | author changed the MR diff since my last comment: review the interdiff + my threads |
| mode `replies` | code unchanged, others replied in my threads: assess replies only |
| mode `no-changes` | nothing new; no agent. Verdict waiting_for_author if my threads are open |
| interdiff | diff of MR diffs (my-comment version vs now), so rebases add nothing |
| finding | one candidate issue from the agent; `dropped` = rejected by verification, kept for transparency |
| ⚠ / ↻ in Status | merge conflicts / needs a rebase, from GitLab `has_conflicts` / `detailed_merge_status` (no extra calls). GitLab says "no conflicts" until it re-checks an MR (`merge_status` unchecked / checking / `*_recheck`): meanwhile the last known ⚠ stays; the MR list asks for that re-check (`with_merge_status_recheck`) |
| Line comments / One message | post mode: findings on their code lines (line-less ones in the general comment), or all findings in the general comment; the general comment always starts with the verdict and its summary |
| thread / comment | how the general comment is posted: a resolvable thread (default when it holds an important or critical finding) or a plain comment (minors only); a checkbox in the publish dialog overrides it. Line comments are always threads in GitLab |
| resolve on publish | your earlier threads still open in GitLab are listed in the publish dialog and the ticked ones resolved with the publish; ticked by default only when the review rates them `fixed`. Threads started by others, already resolved, plain notes and threads missing in GitLab are not offered; the dialog says why for each |
| stale review | MR head moved after the review finished |
| ticket check | per Jira ticket of the MR: done / missing / beyond the ticket; missing items that need the author are also findings |
| `ticket_lookup` | what Review Desk did with Jira for a review: keys found, tickets fetched, per-key errors |
| run dir | `~/.review-desk/runs/<id>`: prompt, cmd, stdout/stderr, context |

## Related

- [Project](project.md)
- [Architecture](architecture.md)
