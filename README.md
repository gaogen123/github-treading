# github-treading

本地运行的 GitHub Trending 中文看板。每天保存日榜、周榜、月榜，支持近半年趋势、跨榜分析、收藏和标签筛选。Trending Agent 和右下角的 Ask AI 可通过本机 Codex 查询归档、对比项目及生成中文简介。

## Windows 快速启动

准备 Python 3.10 或更高版本、Node.js 22 LTS（22.13 或更高的 22.x）、npm 和 Git。以下 PowerShell 命令在仓库根目录执行。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
npm.cmd --prefix web/frontend ci
npm.cmd --prefix web/frontend run build
.\.venv\Scripts\python.exe scripts/fetch_trending.py --date (Get-Date -Format yyyy-MM-dd) --outdir data
.\.venv\Scripts\python.exe web/server.py
```

打开 [本机看板](http://127.0.0.1:18763/)。前端构建产物位于 `web/dist`。默认服务仅监听本机，若已运行其他实例，可用 `web/server.py --port 18764` 测试。自动采集程序默认连接 18763。

## 历史补档

在另一个 PowerShell 窗口运行以下命令。默认补到北京时间昨天，往前取六个自然月。也可用 `--start YYYY-MM-DD --end YYYY-MM-DD` 指定区间，包含首尾日期。

```powershell
.\.venv\Scripts\python.exe scripts/backfill.py
```

脚本按日读取 [linmoxi33/github-trending-dataset](https://github.com/linmoxi33/github-trending-dataset)、[host452b/trending-on-github](https://github.com/host452b/trending-on-github) 的历史提交和 [KBOZAI/github-trending-daily](https://github.com/KBOZAI/github-trending-daily)。只补缺失日期，不覆盖已有快照或 `latest.json`。缺失的日期会单独报告。补档后刷新浏览器。

同一天上多个榜只算一个上榜日。新增 Star 使用对应榜单在采集时提供的数值。采集时间不同，归档和当前 GitHub 页面可能有差异。

## Codex 与每日采集

安装并登录支持 App Server 的 Codex 后，可在「标签管理」中批量识别。自动分类会综合仓库简介、主要语言、Topics、README、官网及搜索资料。已有标签不匹配时可新建标签。置信度为模型自评。

如需自动运行，在 Windows 任务计划程序中用当前用户创建以下任务，工作目录均设为仓库根目录。路径含空格时请为脚本参数加引号。

| 任务名 | 触发时间 | 程序 | 参数 |
| --- | --- | --- | --- |
| GitHubTrending-Web | 登录时 | 仓库内的 `.venv\Scripts\pythonw.exe` | `-X utf8 web/server.py` |
| GitHubTrending-Daily | 每天 09:10，可在 10:10、11:10 补试 | 同上 | `-X utf8 collect_windows.py` |

时间按北京时间设置。每日采集会尝试识别新增项目，轮换复核最多 12 个旧项目，保留手动标注。网络、模型或登录异常可查看 `collect.log`。只需要抓取榜单时可单独运行 `scripts/fetch_trending.py`。

归档、标签和聊天记录分别写入 `data/`、`tags/`、`chat/`，未随源码发布。头像缓存缺失时显示名称缩写。使用 Agent 时，问题、相关对话和必要的本机数据会发给 Codex。联网查询和自动识别会访问外部网站，可能消耗模型额度。

## 测试

```powershell
.\.venv\Scripts\python.exe -X utf8 -m unittest discover -s web
.\.venv\Scripts\python.exe -X utf8 -m unittest discover -s . -p "test_*.py"
```

## 来源

`scripts/fetch_trending.py` 和 `scripts/query.py` 来自 [github-trending-dataset](https://github.com/linmoxi33/github-trending-dataset/tree/ff080a9915c079e86125192f1767c6fcd01f4bdf)，原项目的 CC0 声明保留在 [scripts/LICENSE](scripts/LICENSE)。前端使用 React、Vite、shadcn/ui、Magic UI 和 AI Elements。
