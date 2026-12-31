# CheckIt Server · 单位自部署版

[English](README.md) · [接入参数](OPERATIONS.md) · [配置模板](.env.example)

在实验室或单位内网运行一个独立的论文数据核查网页。管理员配置模型、发放个人访问码，成员用浏览器上传论文、补充材料和原始数据，逐次确认后得到一份可以追问和下载的 Markdown 修订清单。

**先看数据去哪儿。** 网页和记录保存在部署这套服务的主机。每次核查会把问题、文件名、提取出的内容和复算结果发往管理员指定的模型服务。开启视觉后还可能发送图片预览。若要求数据留在单位内，需使用经单位批准且不会向外转发的内部模型端点，并核对网关日志、留存和网络策略。

## 先用模拟模型跑一次

准备 Docker、Docker Compose 2.24 或更高版本、Python 3.11 至 3.13。下面的测试使用本地 Docker。首次构建需要下载基础镜像和锁定的 Python 依赖，测试本身无需模型密钥。

```sh
docker compose build checkit
python tests/smoke_compose.py
```

它会启动独立的临时服务、模拟网关和数据卷，用合成 CSV 分别验证 Responses、Chat Completions，检查切换接口重建容器后能否找回旧报告，再验证删除。退出时只清理本次测试的容器、网络和卷。模拟网关会检查是否收到了正确的复算值，不能用它评价真实模型的审稿水平。

## 接入自己的模型

1. 把 `.env.example` 复制为 `.env`，只允许负责部署的人员读取。Linux 可执行 `cp .env.example .env` 后执行 `chmod 600 .env`，Windows 可用 `Copy-Item .env.example .env`。不要提交配置文件。
2. 由部署单位填写自己的接口根地址、模型 ID 和独立密钥。下方的域名和型号仅作示例，程序会拒绝使用占位值或缺失的配置。发行包不带模型账号或共享额度。

```dotenv
CHECKIT_BASE_URL=https://gateway.example.org/v1
CHECKIT_MODEL=your-model-id
CHECKIT_API_STYLE=responses
CHECKIT_AUTH=bearer
CHECKIT_API_KEY=
CHECKIT_STREAM=true
CHECKIT_ORIGIN=http://127.0.0.1:8080
CHECKIT_VISION=false
```

程序只读取 CheckIt 专用配置，不会自动使用电脑上其他工具的 `OPENAI_API_KEY`。默认需要密钥。只有单位确认网关无需凭据时，才设置 `CHECKIT_AUTH=none`，并将两个密钥字段都留空。

| 网关提供的接口 | CHECKIT_API_STYLE | 应用自动追加的路径 |
| --- | --- | --- |
| [Responses](https://developers.openai.com/api/reference/resources/responses/methods/create) | `responses` | `/responses` |
| [Chat Completions](https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create) | `chat_completions` | `/chat/completions` |

地址只填到网关根路径，保留网关要求的 `/v1` 或其他前缀。不要再填最后一列。模型密钥仅供后端使用。需要文件形式注入密钥时，见[运维说明](OPERATIONS.md#secret-file)。容器内的 `127.0.0.1` 指容器自身。使用单位内部 DNS 或容器可以访问的地址。

3. 在仓库目录启动服务，给首位成员发一个访问码。

```sh
docker compose up -d --build
docker compose ps
docker compose exec checkit python -m checkit_server.admin issue member01
```

只把终端输出的访问码交给对应成员。访问码可以反复登录，浏览器会话最长 12 小时。每人使用独立的码，避免共享历史。可用 `docker compose exec checkit python -m checkit_server.admin revoke member01` 停用访问码并注销现有会话。更换访问码时使用新标签，旧记录不会迁移。

4. 可选的 `docker compose exec checkit python -m checkit_server.admin probe` 会向已配置的模型发送一次简短测试，**可能计费**。启动时不会主动探测模型。重启后会继续处理仍有效的已授权排队任务，这些请求可能计费。

5. 本机打开 [http://127.0.0.1:8080](http://127.0.0.1:8080)。登录后点「试用合成电极数据」，核对接收地址并确认发送。这次会使用已配置的模型。A 组按读数平均为 8.4，改为每支电极等权后是 6.0。B 组两种算法都是 7.0。排序反转，单靠均值无法判断统计显著性。

## 长回答和超时

默认开启[流式接收](https://developers.openai.com/api/docs/guides/streaming-responses)。服务端边生成边接收，页面显示已接收的正文字符数。只有确认完整结束后，才会保存并展示报告。断流、拒答、达到模型生成上限或超时时不会自动重发。

默认允许连续 180 秒没有网络数据，单次流式请求最长 900 秒。若上游网关有自己的超时限制，或缓冲到最后才返回，仍可能提前中断。若网关拒绝流式请求，请设 `CHECKIT_STREAM=false` 并重建容器。若网关直接返回完整 JSON，服务端会读取同一次请求的结果。

## 给团队开放前

- 默认仅绑定主机回环端口。为单位分配独立 HTTPS 域名，把 `CHECKIT_ORIGIN` 设为浏览器访问的完整来源，例如 `https://review.example.org`。反向代理保留原始 Host，在根路径转发，限制访问来源、登录频率和请求体大小。参考 [Caddy 配置](OPERATIONS.md#https)。修改配置后执行 `docker compose up -d --force-recreate checkit`。
- 默认每天每个码最多 30 次，按 UTC 零点刷新。已入队的核查和追问均计次，失败也占一次。默认 2 路并发，全站最多 32 个待处理和运行中的任务，每个码最多同时占 2 个。请在模型网关另设费用上限。
- 持久队列允许关网页后继续核查。重启会继续等待中的任务，已发出但未完成的任务标为中断，避免重复计费。若改了模型地址、型号或材料处理范围，旧授权失效，用户需重新确认并提交。
- 每次追问默认发送本次问题和上一轮问答，上一轮回答最多取前 16,000 个字符。勾选「重新读取全部原件」会再次读取本对话全部原件。每条对话路径最多追问 10 轮。
- 原件、问题和报告共用一个到期时间，默认从第一次提交起 24 小时。到期后无法查询，启动时和运行期间每 30 秒执行清理。追问不延长时间。全部任务结束后可提前删除整段会话。下载副本、单位备份和模型服务留存由各自管理。
- 这是供可信成员试用的单机版。使用本机磁盘上的 SQLite，应用只运行一个进程。部署前核实磁盘加密、备份、临时文件、日志、上传隔离和下游模型政策。模型输出需人工复核。

## 文件与核查范围

| 材料 | 当前版本会读取什么 |
| --- | --- |
| TXT、Markdown、CSV、TSV | UTF-8 或带 BOM 的 UTF-16。每份最多 4 MiB。CSV、TSV 按行筛查完全重复记录。符合三列结构时另算两种加权均值 |
| Python 源码 `.py` | 直接上传或放入 ZIP。每份最多 4 MiB，编码要求同上。只按文本读取，保留行号和缩进，不导入、不执行。提交前请移除密钥、个人信息和内部地址，代码与注释可能发给模型 |
| XLSX | 多张表的单元格、公式及已有缓存值，包括隐藏表和隐藏行。不重算公式，不渲染图表 |
| DOCX | 正文、表格，开启视觉时读取正文引用的 PNG、JPEG。页眉、批注、脚注和已删除修订不在范围内 |
| PDF | 只读取文字层。扫描件需先做 OCR，需核对的图片请单独上传 |
| PNG、JPEG | 需模型支持视觉并设置 `CHECKIT_VISION=true`。每批最多 4 张预览，最长边 1600 像素。像素级判断须回看原图 |
| ZIP | 可打包上述文件。最多 32 份材料，ZIP 和 Office 内部条目合计最多 1,500 项、展开总计 64 MiB。拒绝嵌套通用 ZIP、加密包和宏 |

单次最多上传 20 份，共 20 MiB。默认抽取 60,000 字符。解析范围有上限，留意报告中的缺页、截断或跳过提示。Origin 工程和旧版 Office 请先导出为支持的格式。

这版复用了 CheckIt 的部分核查原则和重复行检测。每轮最多发出一次模型请求，不执行用户代码，也没有接入其他站点的账号、模型额度或存储。

[许可证 MIT + NO CLAUDE](LICENSE) · [来源和依赖](THIRD_PARTY.md)
