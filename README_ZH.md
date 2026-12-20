# 游戏术语提取工具

[![License: MITNC-1.0](https://img.shields.io/badge/License-MITNC--1.0-red.svg)](LICENSE)
[![Python](https://img.shields.io/badge/Python-3.x-blue.svg)](https://www.python.org/)
[![Streamlit](https://img.shields.io/badge/Streamlit-app-ff4b4b.svg)](https://streamlit.io/)

[English](README.md) | 中文

从游戏文本里提取术语，整理成供人工审校的双语术语表。源文件可以是 XLSX 或 UTF-8 编码的 CSV、TSV，也可以另附一份 XLSX 参考术语表。默认从简体中文译成英语。

## 第一次提取

1. Windows 首次使用先双击 `setup.bat`，完成后双击 `run.bat`。手动启动见下方命令。
2. 在「设置」里配置项目允许使用的模型服务，选好源语言和一个目标语言。
3. 上传文本，检查源文本列、ID 列和同行译文列。目标列整列为空时，选单语提取。若只允许沿用已有译文，在「查看或修改自动配置」中勾选「只沿用现有译文」。
4. 打开 `候选术语_模板.xlsx` 做人工审校。八列模板里保留了原文的 Key，排查问题时可以对照 `results.xlsx`。

[PM 图文指南](docs/PM使用指南_游戏术语提取与标注.html) · [API 服务配置](#api-服务配置) · [断点续跑](#断点续跑)

## 手动安装与命令行

手动启动：
```bash
pip install -r requirements.txt
streamlit run ui/app.py
```

CLI 入口（术语表可选）：
```bash
python cli.py --source 原文.xlsx
python cli.py --source Localization.csv --src-col 0 --key-col 1 --no-translate
python cli.py --source 原文.xlsx --glossary 已有术语表.xlsx

# 英语→德语：列索引从 0 开始
python cli.py --source 原文.xlsx --source-lang en --target-lang de \
  --src-col 2 --aligned-target --src-target-col 3 --key-col 0

# 英语→法语
python cli.py --source 原文.xlsx --source-lang en --target-lang fr \
  --src-col 2 --aligned-target --src-target-col 4 --key-col 0
```

## 多语言对

- 单次任务处理一个目标语言。
- 网页内置常见本地化语言；CLI 接受规范化的 BCP 47 风格语言代码。
- 网页会自动识别源文本、Key 与可选同行目标列：识别到同行目标列就按双语处理，否则按单语处理；只有识别有误时才需展开“查看或修改自动配置”。
- `EN-v2 / DE-MT / FR-MT / ID` 等表头可按所选语言对自动映射。
- 新语言对的代码兼容不等于语言质量认证，交付前仍需对应语言 LQA。

默认处理顺序统一为“术语表精确译文 → 同行目标列中可可靠对应的译文 → AI 生成”。同行双语仍只从源语言列提取术语，两列按 Excel 行号对应，不按 Key / ID 关联。目标单元格是整行译文，不一定能直接定位每个术语的对应片段，因此系统只沿用能在目标单元格中核对的术语译文，其余由 AI 生成。若项目禁止 AI 翻译，可在“查看或修改自动配置”中开启“只沿用现有译文”，无法可靠对应的项目将留空。

非默认源语言不会继承 Profile 中的中文姓名、称谓等专项规则。需要项目级调优时，可按规范代码配置 `core_principle_by_source_language`、`extract_examples_by_source_language`、`extraction_notes_by_source_language`、`fewshot_examples_by_language_pair` 和 `translation_rules_by_language_pair`，键示例为 `en`、`en->de`。

## API 服务配置

网页「设置」可分别配置四组兼容 OpenAI 的服务：

- 主生成服务：术语提取与翻译。
- 人名/地名预识别（NER）：减少专名漏提；默认继承主服务密钥和地址。
- 术语相似度匹配（Embedding）：沿用最接近的项目术语；默认继承主服务密钥和地址。
- 表头识别：Excel 列自动判断；默认继承主服务密钥和地址。

更换主生成服务的密钥或地址时，页面会展开受影响的辅助配置。模型仍按各服务分别选择：NER 和表头识别可点“使用当前主生成模型”；向量匹配需填写供应商支持的向量模型及对应地址、密钥。

开始提取和继续任务前，网页会检查主生成服务；仅在参考表含有效术语对且允许生成新译文时检查向量服务。检查失败会阻止启动，并显示具体服务、地址、模型与 HTTP 状态；修正配置后可点“重新检查所需服务”。成功结果仅在同一进程、相同密钥/地址/模型配置下复用。NER 失败保持可降级，表头识别失败仍可手动选列。

手动选列会保留到设置页返回后。日期列和语言列不匹配会提示，参考表原文列与译文列相同则阻止启动。

所有 API 密钥仅保存在当前进程内存，不写入 `.ui_config.json`、断点、日志或导出文件。重启后可重新填写，或通过环境变量提供：

| 服务 | 密钥 | 地址 | 模型 |
|---|---|---|---|
| 主生成 | `OPENAI_API_KEY` | `OPENAI_API_BASE` / `OPENAI_BASE_URL` | `OPENAI_MODEL` |
| NER | `NER_API_KEY` | `NER_API_BASE` / `NER_BASE_URL` | `NER_MODEL` |
| Embedding | `EMBEDDING_API_KEY` | `EMBEDDING_API_BASE` / `EMBEDDING_BASE_URL` | `EMBEDDING_MODEL` |
| 表头识别 | `DETECT_API_KEY` | `DETECT_API_BASE` / `DETECT_BASE_URL` | `DETECT_MODEL` |

CLI 支持对应的 `--ner-*` 与 `--embedding-*` 参数；未提供专用密钥或地址时继承主生成服务。表头识别仅用于网页上传阶段。
表头识别不可用时，网页会显示原因并暂用默认列；可手动改列并继续提取，人工确认只记忆到相同文件上下文。

> 安装、主工具、标注工具、Agent 操作与验收，见 [PM 使用指南](docs/PM使用指南_游戏术语提取与标注.html)。

## 工作流

```
原文.xlsx + 可选的已有术语表.xlsx
  ├─ 列自动识别（源文本列 / Key列 / 同行目标列 / 对应语言对术语表列）
  ├─ 人名/地名预识别（NER）
  ├─ LLM 术语提取（3轮投票，取3票一致项）
  └─ 统一解析译文（术语表精确命中 → 可选同行目标列 → 默认 AI 生成其余译文）
        ├─ results.xlsx（原始结果，含调试字段）
        └─ 候选术语_模板.xlsx（8列标注模板，含来源行 Key，审核状态=未审核）
```

## 人工审校闭环（标注工具）

提取结果不是终点：`候选术语_模板.xlsx` 导入配套的 **[术语标注助手](annotation/README.md)**（`annotation/术语标注助手_v3.0.html`，浏览器双击即用）做人工标注审核，导出的审定术语表可直接回流本工具作为下次提取的术语表输入。

CLI 绑定源文件 Key 列用 `--key-col <列索引>`；UI 上传后自动识别，可手动改。

## 目录结构

```
├── core/
│   ├── main.py             # 流水线编排
│   ├── languages.py        # 语言代码注册与规范化
│   ├── llm_extractor.py    # 术语提取（3轮投票）
│   ├── llm_translator.py   # 术语翻译
│   ├── embed_store.py      # 向量库（SQLite + text-embedding-3-large）
│   ├── checkpoint.py       # 断点续跑
│   ├── header_detect.py    # 表头自动识别
│   └── prompt_base.py      # Prompt 构造
├── ui/
│   ├── app.py              # Streamlit 前端
│   └── ui_backend.py       # UI 适配层
├── annotation/             # 术语标注助手（人工审校工作台，单HTML）
├── scripts/                # 验证与评估脚本
├── profiles/               # 游戏配置文件（YAML）
├── database/               # 向量库缓存（自动生成）
├── output/                 # 运行结果（自动生成）
├── config.py               # 引擎运行参数（不存 API 密钥）
├── config_template.py      # 非敏感默认配置
├── run.bat                 # Windows 一键启动
├── setup.bat               # 自动安装 Python 环境
└── requirements.txt
```

## Profile 配置

每个游戏项目对应一个 `profiles/*.yaml`，控制提取规则、术语分类、翻译策略。

简中项目可在 Profile 中启用以下规则。程序在核对原文后、统计投票前排除清单中的独立动作词。只在指定类别中识别三个字以内的单个动词，保留有卡牌资源或明确技能标记支持的标题。状态类别不受短动词识别影响。原文只有“暴击概率”时，程序不会将其改写为“暴击率”。

```yaml
extraction_notes:
  - 以名词、名词短语和形容词为主。普通动词尽量不提。暴击和暴击率并存时只取暴击率。
candidate_selection:
  prefer_nouns_and_adjectives: true
  standalone_action_terms: [暴击, 反击, 闪避]
  verb_filter_categories: [卡牌与技能, 战斗与探索机制]
```

- 在 UI「设置 → 项目规则与性能」中上传 YAML 文件
- 或直接放入 `profiles/` 目录后重启

## 断点续跑

任务中断或必需请求失败后，重新上传相同文件、使用相同提取配置，UI 会检测断点并续跑。合法空术语结果与请求失败分开处理；失败不会被标为完成，也不会清理断点或生成成功交付文件。补译缺项会单独补请求，已完成译文可复用。

断点校验源文件、列映射、语言对、Profile 内容、模型和提取规则；不兼容或缺少摘要的旧断点会被拒绝并保留。请使用新的断点目录重新提取，不要手工修改断点绕过校验。只调整提取并发、AI 补译开关或既有术语的目标译文，不会要求重新提取；新增术语原文会影响提取提示，需要新任务。

同轮重复和重叠分块不增加票数。常规候选需要在同一来源行获得三个轮次支持。古剑 Profile 在选好 Key 列后，可信道具名、角色名和技能名字段的全名至少获得一轮同行支持即可进入候选表。完整结果以 `candidate_source=structured_key` 标记补提项并保留实际票数。原生标注模板为 8 列，完整结果保留来源行、重复出现位置和源/目标片段证据。NER 是待验证线索，失败降级会记录到运行日志。

## 离线回归与评估

```bash
python scripts/run_offline_tests.py

# 不需要密钥：人工标准表必须完整覆盖本次评估范围
python scripts/eval.py --results output/run/results.xlsx --manual 人工标准.xlsx

# 重放本版本保存的完整三轮响应；源文件、列映射和 Profile 必须与采集时一致
python scripts/eval.py --replay output/run/raw_data/extraction --source 原文.xlsx \
  --src-col 1 --key-col 0 --aligned-target --src-target-col 2 --manual 人工标准.xlsx

# 仅 --live 会调用真实 API，处理和导出直接复用原生 CLI
python scripts/eval.py --live --source 原文.xlsx --src-col 1 --key-col 0 \
  --manual 人工标准.xlsx
```

`--manual-term-col` 指定人工标准的术语列，`--manual-target-col` 可另外评估标准译文一致率。离线结果评分、响应重放和在线评估分别标记，不能用模拟用例成绩代替真实提取质量。重放不重跑 NER 或 AI 补译，也不能用来证明修改 Prompt 后的效果。详细修复与验证范围见 [可靠性修复说明](docs/reliability_fix_20260907.md)。

## 重跑与离线对比

将下面的 JSON 保存到 `input/run.json`，把 `demo` 换成 `profiles/` 下实际使用的配置名。文件路径相对于 JSON 所在目录。没有参考术语表时可删去 `glossary`。密钥和服务地址沿用 CLI 环境变量。去掉 `--dry-run` 后会用全新断点目录执行提取，可能产生 API 费用。

离线看板包含术语、译文、备注和原文片段，请按项目授权范围保管。默认不附工作簿。显式加上 `--embed-files` 会嵌入两份结果和命令行指定的原表、术语表及模板。

```json
{"source":"sample.xlsx","glossary":"terms.xlsx","profile":"demo","src_col":1,"key_col":0,"source_language":"zh-Hans","target_language":"en"}
```

```bash
python scripts/rerun_real_project.py --config input/run.json --dry-run
python scripts/build_run_diff_dashboard.py --old-results output/before/results.xlsx --new-results output/after/results.xlsx --out output/comparison.html
```

## License

[MITNC-1.0](LICENSE)
