# epub-repair

<a href="README.md">English</a> |
<a href="README.zh.md">简体中文</a>

诊断并修复在阅读器中表现异常的 EPUB 电子书：注释失效、数字尾注跳转错误、“注”图标、广告页、PDF 转换痕迹、封面缺失以及 EPUB 结构问题。这是一个标准的 Agent Skill（`SKILL.md` + 脚本 + 参考文档），可在任何能够读取文件并运行 Python 脚本的 Agent 中使用。

## 功能

- 只读诊断，按症状路由生成紧凑报告
- 保守修复：始终写入新文件，绝不修改源 EPUB
- 修复失效的脚注和尾注，包括微信读书 `data-wr-footernote` 导出、数字尾注和“注”图片图标
- 可选 PDF 转换痕迹清理：中文词间空格、破折号、省略号、标点、引号、间隔号
- 可选封面修复：声明已有图片、添加封面页，并为 Apple Books 和掌阅 iReader 写入 EPUB3 `cover-image` 元数据
- 可选单文件拆章：把整本书压在一个 spine 文档里的 EPUB 按顶层目录边界拆成分章文档，并改写链接与 manifest/spine
- 通过 `--remove-ads` 预览、`--yes` 执行高置信度广告页/重复页删除
- 内置校验；可选本地 EPUBCheck；只读的源文件/成品内容抽查
- 可选的简繁转换（依赖 OpenCC）
- 适用于任何兼容 `SKILL.md` 且能运行 Python 脚本的 Agent

## 安装

环境要求：

- Python 3.9+（核心脚本仅使用标准库）
- 可选：OpenCC（`pip install opencc-python-reimplemented`），用于简繁转换
- 可选：Java + EPUBCheck，用于官方校验

### 安装此 Skill（`SKILL.md`）

```bash
npx skills add Wolduino1/epub-repair -y -g
```

示例：

```bash
npx skills add https://github.com/Wolduino1/epub-repair -y -g
```

也可以将 `epub-repair/` 目录复制或软链接到你的 Agent 技能目录中。

## 使用

直接用自然语言告诉 Agent，例如：

- “这本 EPUB 的脚注点不开，帮我诊断并修复：`./book.epub`”
- “这本 EPUB 是从 PDF 转出来的，中文词间有很多空格，帮我清理一下”
- “帮我检查这本 EPUB 在 Apple Books 上有没有封面问题”
- “把这本书从简体转成繁体，保留原来的链接和样式”

Agent 会按流程执行：诊断 → 解释 → 修复 → 校验 → 抽查。也可以直接运行脚本：

```bash
python3 scripts/diagnose_epub.py book.epub --profile auto
python3 scripts/repair_epub.py book.epub
python3 scripts/validate_epub.py "book（修复版）.epub"
python3 scripts/spotcheck_epub.py book.epub "book（修复版）.epub"
```

常用参数：

- `--dry-run`：只预览变更日志，不写文件
- `--fix <groups>`：只运行指定修复组（默认 `safe`）
- `--fix cjk-spaces`：清除中文词语内部的 PDF 换行空格
- `--fix pdf-artifacts`：完整清理 PDF 转换痕迹（包含 `cjk-spaces`）
- `--fix cover`：修复缺失封面或仅 EPUB3 的封面元数据
- `--fix split`：按顶层目录边界拆分单文件整本 EPUB
- `--remove-ads`：预览高置信度广告页/重复页删除；加 `--yes` 执行
- `-o <path>`：指定输出路径
- `--force`：允许覆盖已有输出文件（使用前请先询问用户）

全部修复组、选项和安全规则见 `SKILL.md` 和 `references/`。

## 输出结构

```text
epub-repair/
  SKILL.md
  scripts/
  references/
  examples/
  assets/
```

修复会在源文件旁生成一个新文件：

```text
book.epub                    # 源文件（不会被修改）
book（修复版）.epub           # 修复后的输出文件
```

## 安全规则

- 源 EPUB 只读；修复始终写入新文件。
- 输出文件已存在时默认拒绝覆盖，除非显式传入 `--force`。
- 不处理带 DRM 的电子书。
- 不会自动上传文件；EPUBCheck 在本地可用时本地运行。
- 可能安装系统包或 Java 时，必须先获得用户明确同意。

## 适用场景

- 修复点了没反应或跳转错误的脚注/尾注
- 在 Apple Books、掌阅 iReader、Kindle 或 Thorium 阅读前清理 PDF 转换痕迹
- 修复缺失封面或被旧阅读器忽略的封面
- 检查 EPUB 打包、目录、编码和链接
- 在保留 id、链接和 CSS 的前提下进行简繁转换

## 文档

- `SKILL.md` — Agent 工作流、安全规则和修复矩阵
- `references/` — 详细修复规则、分诊、诊断代码和环境设置
- `examples/` — 实测案例与带注释的抽查输出
