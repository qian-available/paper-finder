# Paper Finder

用于 AI 助手的学术论文下载技能，也可通过 Python 命令行独立运行。支持 PMC、arXiv、OpenAlex、出版商/仓储，以及 Sci-Hub PDF 镜像。

## 下载顺序

1. 尝试 PMC / arXiv；通过 OpenAlex 补全元数据，再尝试新发现的 PMC / arXiv 编号。
2. 优先尝试 Sci-Hub `.vg` → `.al`。
3. 尝试 OpenAlex 全文、出版商/仓储 PDF 直链及落地页。
4. 最后尝试 Sci-Hub `.ru` → `.st` → `.se`。

获取 PDF 后，后续来源会跳过已满足的 PDF 请求；XML、附件等其他需求仍会继续处理。Sci-Hub 按 DOI 下载 PDF，支持保存按钮、嵌入式 PDF、PDF.js 和重定向，并记录来源与失败日志。

## 快速开始

需要 Python 3.12 或更新版本，以及 [uv](https://docs.astral.sh/uv/getting-started/installation/)。`uv` 会根据脚本内的依赖声明准备运行环境。

在仓库根目录运行：

```powershell
uv run scripts/get_papers.py --input-json-path examples/papers.json --download-dir downloads
```

示例论文的 DOI 为 `10.1063/1.1682673`。输出位于 `downloads/10.1063_1.1682673/`，成功时包含 `main.pdf`；批次摘要位于 `downloads/logs.json`。

输入文件是论文描述列表：

```json
[
  {
    "doi": "10.1063/1.1682673",
    "name_by": "doi",
    "content_needed": ["fulltext_pdf"]
  }
]
```

也接受 `pmcid`、`pmid`、`arxiv`、`openalex` 或 `title`。`name_by` 对应的字段必须提供。内容类型与结果格式见 [SKILL.md](SKILL.md)。

## 镜像配置

自定义列表中的前两个镜像提前尝试，其余镜像保留在最后：

```powershell
uv run scripts/get_papers.py --input-json-path examples/papers.json --download-dir downloads --sci-hub-mirrors https://sci-hub.vg https://sci-hub.al https://sci-hub.ru
```

- `--sci-hub-url URL`：仅使用一个指定站点。
- `--skip-sci-hub`：禁用两阶段 Sci-Hub 下载。
- `SCI_HUB_MIRRORS`：用逗号分隔的有序镜像列表。
- `SCI_HUB_URL`：指定单个站点。

命令行选项优先于环境变量；环境变量中的 `SCI_HUB_MIRRORS` 优先于 `SCI_HUB_URL`。列表自动去重，每篇论文成功后停止镜像尝试。

## 可选配置

脚本会加载用户目录的 `~/.env`，同时保留已设置的环境变量。可用字段见 [.env.example](.env.example)：

- `OPENALEX_API_KEY`：OpenAlex API 密钥，可从 [OpenAlex 设置](https://openalex.org/settings/api) 获取。OpenAlex 全文下载需要密钥；其他来源可在没有此密钥时运行。
- `USER_EMAIL`：可选，用于 Unpaywall 和部分 API 的请求身份标识；启用后会随相应请求发送。

将需要的配置添加到用户目录的 `.env` 即可。安全配置方式见 [凭据说明](references/credentials.md)。

出版商落地页的智能链接解析使用上游提供的 Antigravity Language Server 集成，需要 `ANTIGRAVITY_LS_ADDRESS` 和 `ANTIGRAVITY_CSRF_TOKEN`。未配置时自动跳过这一步；Sci-Hub 解析与 PDF 直链下载无需 LLM。

## 作为技能使用

本仓库根目录就是技能目录，包含 `SKILL.md`、`scripts/` 和支持文档。将完整目录放入客户端支持的技能目录，保留相对路径。原先依赖的 `uv` 和凭据技能说明已收录到 `references/`，无需另行复制原插件。

## 测试

```powershell
uv run tests/test_sci_hub.py
```

测试使用模拟响应和本地 HTTP 服务，不访问论文站点或要求 API 密钥，覆盖 PDF 保存、失败处理、镜像切换、下载优先级和其他内容请求的保留。

## 来源与许可证

本项目基于 [Google DeepMind Science Skills](https://github.com/google-deepmind/science-skills) 中的 `scientific-literature/paper_finder` 技能，以及其 `uv`、`credentials` 说明整理，是独立的修改版本。

本地修改包括 Sci-Hub 下载适配、镜像配置及两阶段优先级、相关回归测试和独立使用说明。原有代码的版权声明予以保留；代码按 [Apache License 2.0](LICENSE) 分发。`SKILL.md`、`scripts/get_papers.py` 和收录的支持说明已为独立分发作调整。

仓库仅包含工具与测试源码。下载材料适用其各自的许可与来源服务条款；代码许可证不授予论文内容的再分发许可。
