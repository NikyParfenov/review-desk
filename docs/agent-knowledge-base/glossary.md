# Glossary

## Purpose

Terms used in code and UI.

| Term | Meaning |
|---|---|
| mode `full` | I never commented or approved: review `base..head` |
| mode `follow-up` | author changed the MR diff since my last comment or approval (an approval counts as a look, from its GitLab system note): review the interdiff + my threads |
| mode `replies` | code unchanged, others replied in my threads: assess replies only |
| mode `no-changes` | nothing new; no agent. Verdict waiting_for_author if my threads are open |
| interdiff | diff of MR diffs (my-comment version vs now), so rebases add nothing |
| finding | one candidate issue from the agent; `dropped` = rejected by verification, kept for transparency |
| Checks: ⚠ / ↻ | merge conflicts / needs a rebase, from GitLab `has_conflicts` / `detailed_merge_status` (no extra calls). GitLab says "no conflicts" until it re-checks an MR (`merge_status` unchecked / checking / `*_recheck`): meanwhile the last known ⚠ stays; the MR list asks for that re-check (`with_merge_status_recheck`) |
| Checks: circled ✓ / ✗ / 2/3-filled circle / empty circle / ⊘ (SVG, as GitLab draws them) | pipeline of the current commit passed (with warnings too: GitLab lists those as success) / failed / running / waiting to start / stopped without a result (canceled, skipped, waiting for a manual job); each links to it. As of the last refresh, so nothing animates. No CI symbol: no pipeline for this commit yet, or no CI. Both present: merge first, then CI, side by side |
| ↩ N · ✓ N (AI Comments) | my open threads in GitLab, one compact mark. ↩ N: they still wait for the author (`open_threads`), so a Waiting verdict with zero new comments says what holds the MR. ✓ N: the last review rated them fixed or answered, so they wait for me to resolve them (`fixed_threads`). Either part is left out at zero. Hover lists where, how it began, the last reply, the review's rating and its comment |
| verdict after resolve | a Waiting review whose open threads I resolved since, or whose MR was merged, no longer waits: the row shows `verdict_now` (No changes for a no-changes review, else Approve or Changes from the review's own findings), with a tooltip saying why. The stored review is not changed |
| Not a reviewer (section) | shown when “Only my reviews” is off, in the repo header or its settings (one flag, `repos.all_mrs = 1`). Switching it off starts a quick refresh (only the added MRs are read in full); switching it on just hides the others, without GitLab: open MRs of the project where I am not a reviewer (`reviewer` false). They are read, reviewed, commented on and approved like the rest, one by one; “Review all”, “Review all pending” and the “to review” count skip them. Merged MRs are always only those I reviewed. Not dimmed: dimmed means Draft |
| Merged (section) | merged MRs of the last `merged_days`, newest merge first, always under their own heading. Both sections fold on a click; the browser remembers it (`collapsed` in localStorage) |
| Date column | created date; for a merged MR the day it was merged (both on hover). Only the Merge request column is flexible: the others have fixed widths, sized for their longest content (`↻ No changes`, Approve plus the others' ✔ chip) |
| Line comments / One message | post mode: findings on their code lines (line-less ones in the general comment), or all findings in the general comment; One message starts with the verdict and its summary (Line comments only with `verdict_with_lines`, off by default), then the findings grouped by severity and numbered through (1, 2, 3…), with a finding's own lists nested under its number |
| thread / comment | how the general comment is posted: a resolvable thread (default when it holds an important or critical finding) or a plain comment (minors only); a checkbox in the publish dialog overrides it. Line comments are always threads in GitLab |
| resolve on publish | each of my earlier threads still open in GitLab has its own Resolve tick under "My earlier comments" in the review panel; fixed and answered start ticked, the others not (the user may tick any). The ticks are kept per review (`reviews.resolve_choice`); Publish resolves the ticked ones and its dialog shows "Resolve: N threads" with the list on hover. Threads started by others, already resolved, plain notes and threads missing in GitLab get no tick; the hover says why for each |
| stale review | MR head moved after the review finished |
| ticket check | per Jira ticket of the MR: done / missing / beyond the ticket; missing items that need the author are also findings |
| `ticket_lookup` | what Review Desk did with Jira for a review: keys found, tickets fetched, per-key errors |
| run dir | `~/.review-desk/runs/<id>`: prompt, cmd, stdout/stderr, context |

## Related

- [Project](project.md)
- [Architecture](architecture.md)
