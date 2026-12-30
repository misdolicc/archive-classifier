# Archive Classifier

<p align="center"><img src="./head-en.svg" alt="Claude turns messy files into learned rules, then files them neatly"></p>
<p align="center"><a href="./README.md">简体中文</a> · <strong>English</strong></p>

Let an AI agent file messy material into your existing folders through **heuristic learning**.

Instead of judging files one by one, the agent writes a classification program and keeps improving it from your feedback. What it learns is that code: readable, testable, reusable, and free of model calls when it runs. The idea comes from Jiayi Weng's [Learning Beyond Gradients](https://trinkle23897.github.io/learning-beyond-gradients/).

## Install

Send this to your agent (needs Python 3.8 or later, nothing else):

```text
Go to https://github.com/misdolicc/archive-classifier and install and configure this Skill for yourself.
```

## Use

```text
Sort the files in E:/dump into E:/knowledge-base
```

1. The agent writes a first program and builds a review page (in Chinese).
2. You review a small batch: click **✓** to confirm, edit the target, or click **重分** (redo) and say why.
3. Click **提交反馈** (submit) and tell the agent to continue. It finds the pattern and improves the program; refresh to see the result.
4. After a few rounds, ask the agent to file everything.

## Guarantees

- Nothing missed, nothing counted twice, and only real lowest-level folders as targets.
- Your confirmed answers always hold; a new program that breaks one is rejected.
- You get a plan by default. Filing copies by default, never overwrites or merges, and skips what was already filed.

## Scores

| | Meaning |
|---|---|
| **first try** | The previous program's score on your new answers; closest to real quality, but a trend, not overall accuracy |
| **confirmed** | The score on all confirmed answers; optimistic |
| **silent errors** | Wrong but claimed to be sure; fixed first |

## When to use it

**Good fit:** many files, an existing folder structure, some regularity, and someone willing to review a few small batches.

**Poor fit:** only a few files; no folder structure yet; items that belong in several places; deduplication or continuous monitoring; costly mistakes with nobody checking every row. Results on scans and images depend on the recognition tools on your computer.

## Workspace

Each project has one. Keep it: it is the project's memory.

| File | Contents |
|---|---|
| `config.json` | Source and target folders |
| `policy.py` | The current program, reusable next time |
| `plan.json`, `review.html` | Plan and review page |
| `labels.json` | Your confirmed answers |
| `trials.jsonl`, `trials/` | Every attempt, including failures |
| `applied.jsonl` | What was filed and where |

`.archive_classifier_leaves.json` in the target folder lists the real categories. If the target already held material on first use, ask the agent to check it.

## Troubleshooting

- **Clicking a source does nothing, or submitting downloads a file:** the page was opened by double-clicking. Ask the agent to run `hl.py review`, or put `feedback.json` in the workspace.
- **Clicking an installer opens its folder:** deliberate, so nothing runs by accident.
- **Undoing a filing:** there is no one-click undo; the agent can restore from `applied.jsonl`. Use copy mode for important material.
