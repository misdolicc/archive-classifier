---
name: archive-classifier
description: 用启发式学习把庞大或杂乱的源文件夹归入已有的目标目录体系：Agent 把分类策略写成代码，并根据人工审阅反馈持续改进。产出可审阅的计划，只有用户要求时才复制或移动文件。当用户要求把文件或一堆资料整理 / 归类 / 分类 / 归档（sort / organize）到某个目录结构，或根据反馈改进之前的计划时使用。
---
# Archive Classifier

用**启发式学习**做分类：学到的东西是一个程序 `policy.py`，学习方式是根据反馈修改它。
`scripts/hl.py` 是固定的环境，负责运行、打分和记录。
**怎么分类由你决定**：任何分组方式、任何技术都可以，包括读取文件内容。

## 接口

新建一个工作区文件夹，写入 `config.json`：

```json
{"src": "E:/dump", "dst": "E:/knowledge-base", "name": "dump-2025"}
```

以及 `policy.py`：

```python
"""这一版想尝试什么，为什么（会随本次尝试一起记录）。"""

def policy(files, leaves, src):   # 文件相对路径、允许的目标、源根目录
    for f in files:
        yield f, "其他", False, "还没有规则"   # 单元、叶子、是否有把握、备注
```

**单元**是整体移动的一个文件或文件夹。每个文件必须恰好属于一个单元。靠猜的时候用 `sure=False` 并写明原因。
策略只读不写，每次运行结果相同。

```bash
python <skill>/scripts/hl.py check  <workspace>   # 打分，计划不变
python <skill>/scripts/hl.py accept <workspace>   # 没有退步就采纳
python <skill>/scripts/hl.py review <workspace>   # 审阅页面，放在后台运行
python <skill>/scripts/hl.py apply  <workspace>   # 预演；--go 复制，--go --move 移动，--confirmed-only 只处理已确认的
```

## 循环

**观察 → 修改 → `check` → `accept` → 反馈 → 重复。**

- 尽早让一个粗糙的策略被采纳。两轮人工审阅之间，自己抽查计划、找出错误。
- 请用户分小批审阅，并说明哪些单元最值得看，其中要包括你有把握的。
- 学原因，不学个例：人工答案在计划里永远优先，背下来没有任何好处。
- `trials.jsonl` 和 `trials/` 保存了每次尝试。恢复工作时先读，不要重走死路。
- 补丁堆多了，就把策略重写得更短；`check` 会告诉你它是否依然成立。
- 用 `first try`（修改之前在新答案上的得分）判断进步；`confirmed` 因为照着调过而偏高。优先修复
  `silent errors`（分错了却标为 `sure`）。当反馈不再带来可推广的规律时就停下，并如实报告数字。

要把另一批资料归入同一套目录时，新建工作区，从上次采纳的策略开始。

## 你不能改的

1. **人工答案。** 不要写 `labels.json` 或 `feedback.json`，不要在策略里读取它们，也不要为了通过而修改 `hl.py`。
   如果某个答案看起来不对，去问用户。
2. **目录体系。** 只能用已有的叶子。如果有东西无处可放，或某个类别含义不清，去问用户；用户批准的新类别写进
   `config.json` 的 `"new_leaves"`。
3. **用户的文件。** 只有用户要求、并且已展示过预演结果时，才运行 `apply --go`；只有用户要求移动时才用 `--move`。
4. **整体性。** 不要拆散整套资料，也不要把文档和它的配套文件分开。

## 说明

- 非 ASCII 路径写在 `config.json` 里；Windows 上的 Git Bash 可能会把命令行里的这类路径弄乱。
- 首次运行会把目标的叶子保存到 `<dst>/.archive_classifier_leaves.json`。如果当时目标里已有归档内容，请核对并修正这份清单。
- 如果页面是以文件方式打开的，提交时会下载 `feedback.json`，把它放进工作区。
