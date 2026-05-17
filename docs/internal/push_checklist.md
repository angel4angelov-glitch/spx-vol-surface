# Pre-push checklist

One-page gate before `gh repo create ... --push`.

## Done in K1
- [x] License chosen and applied (MIT).
- [x] LICENSE file at root.
- [x] Internal docs handled (PROJECT.md moved to docs/internal/; tasks/, FEEDBACK.md, WORKFLOW.md, RESEARCH.md gitignored + untracked).
- [x] Committer email set per-repo (angel4angelov@gmail.com / Angel Angelov).
- [x] CI workflow committed (.github/workflows/test.yml, Python 3.11 + 3.12).
- [x] All pre-commit hooks green.
- [x] Pytest baseline unchanged (1289 passed, 157 skipped, 16 deselected, 3 xfailed).

## Pending K2 (prose rewrite)
- [ ] README.md:85 PROJECT.md link removed or repointed (link broken after K1 move).
- [ ] README rewrite, case study tightening, FX extension fill, CV blurb.
- [ ] README/case-study sweep for em-dash and any third-party-firm naming.

## Pending post-K2
- [ ] v1.0.0 tag.
- [ ] gh repo create:
      `gh repo create spx-vol-surface --public --source=. --remote=origin --description "<one-liner>" --push`
