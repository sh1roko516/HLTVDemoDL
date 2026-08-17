# HLTV Demo 下载器（hltv-demo-dl）

基于 **PySide6** 的图形界面工具：从 [hltv.org](https://www.hltv.org) 解析活动（event）、比赛（match）、对局（map）信息，并批量下载 CS2 比赛 demo 文件。

- 包管理：[uv](https://docs.astral.sh/uv/)
- 版本控制：git
- 界面：基于 **QtFluentWidgets**（微软 Fluent 设计），左侧导航栏分页：比赛下载 / 对局详情 / 下载队列 / 设置
- 界面语言：中文

## 功能特性

| 功能 | 说明 |
| --- | --- |
| 活动解析 | 粘贴活动链接（如 `https://www.hltv.org/events/8301/...`，也支持直接填活动 ID），自动列出该活动全部比赛（自动翻页） |
| 比赛解析 | 从比赛列表勾选查看，或直接粘贴比赛链接，列出比赛中各对局（地图/比分）与整场 demo 信息 |
| 整场下载 | HLTV 每场比赛只提供 1 个整场 demo（含全部已打地图），「下载整场 Demo」一键下载 |
| 批量下载 | 一键下载整场比赛；或在活动中勾选多场比赛/全部比赛批量下载 |
| 本地状态 | 比赛列表最后一列提示该比赛是否已下载过（下载目录已存在文件） |
| 自动解压 | 下载完成后自动解压（.rar/.zip/.gz/.bz2 等），解压到文件所在目录；解压使用独立线程池，不占用下载并发数 |
| 右键菜单 | 比赛/对局/下载列表均支持右键菜单（查看、下载、复制链接、打开目录、取消任务等） |
| Fluent 界面 | 左侧导航栏分页组织功能，支持浅色/深色/跟随系统主题 |
| 目录结构 | 自动按 `保存目录 / 活动 / 比赛 / 对局文件` 组织，人类可读；同名文件自动加序号不覆盖 |
| Cloudflare 绕过 | 默认用 curl_cffi 模拟 Chrome 浏览器指纹（TLS/HTTP2）绕过检测；比赛页被挑战时自动用真实浏览器（Playwright）兜底 |
| 代理支持 | 设置对话框可配置 http/https/socks4/socks5 代理 |
| 并发下载 | 可动态调整同时下载的对局数（1~16） |
| 开始/暂停 | 全局暂停/继续；暂停期间下载中的任务显示“已暂停”，恢复后自动断点续传 |
| 取消 | 可取消排队中或下载中的单个任务，自动清理临时文件 |
| 不卡 UI | 所有网络解析与下载都在后台线程执行，通过 Qt 信号更新界面 |

> 说明：HLTV 现在为每场比赛提供一个“整场 demo”文件（含全部已打地图，
> 通常为 .rar 压缩包，约数百 MB）。程序会自动按服务器真实格式修正文件扩展名。

## 目录结构

```
hltv-demo-dl/
├── pyproject.toml            # uv 项目配置（依赖、脚本入口）
├── uv.lock                   # 依赖锁文件
├── src/hltv_demo_dl/
│   ├── main.py               # 程序入口
│   ├── config.py             # 应用配置（保存目录/代理/并发等，JSON 持久化）
│   ├── models.py             # 数据模型（Event/Match/MapGame/DemoLink/DownloadTask）
│   ├── parser.py             # HTML 解析器（纯函数，便于测试）
│   ├── hltv_client.py        # 网络层（curl_cffi/httpx 双后端、代理/重试/流式下载）
│   ├── browser.py            # 浏览器兜底（Playwright 可选依赖，绕过 Cloudflare 挑战）
│   ├── downloader.py         # 下载管理器（线程池、暂停/继续、断点续传）
│   └── ui/
│       ├── main_window.py    # 主窗口（FluentWindow 导航布局）
│       ├── workers.py        # 后台任务辅助（线程池 + 信号）
│       └── pages/
│           ├── matches_page.py    # ① 比赛下载（活动解析 + 比赛列表）
│           ├── detail_page.py     # ② 对局详情（地图/比分 + 整场下载）
│           ├── downloads_page.py  # ③ 下载队列（进度/并发/暂停）
│           └── settings_page.py   # ④ 设置（目录/代理/引擎/主题）
├── tests/                    # pytest 测试（解析器/下载器/UI 冒烟）
└── scripts/save_fixtures.py  # 抓取真实页面存为 fixture 的辅助脚本
```

## 安装与运行

要求：已安装 [uv](https://docs.astral.sh/uv/)（需要 Python ≥ 3.13，uv 会自动管理解释器）。

```bash
# 安装依赖（自动创建 .venv）
uv sync

# 推荐：额外安装“浏览器兜底”组件（绕过 Cloudflare 对比赛页的挑战，需下载 Chromium）
uv sync --extra browser
uv run playwright install chromium

# 启动图形界面
uv run hltv-demo-dl
# 或
uv run python -m hltv_demo_dl
```

## 使用说明

1. **比赛下载**：左侧导航进入「比赛下载」，粘贴活动链接，点击「解析活动」，下方列出该活动的全部比赛；
   双击比赛行（或单击行选中后点「查看选中比赛」）跳转到「对局详情」；
   勾选（☑）多场比赛后点「下载已勾选比赛」批量下载，「下载活动全部比赛」一键下载整场活动。
2. **对局详情**：查看各对局的地图与比分，点击「下载整场 Demo」下载整场比赛
   （HLTV 每场比赛只有 1 个整场 demo 文件，含全部已打地图）；也可直接粘贴比赛链接解析。
3. **下载队列**：查看下载进度与状态，设置并发数，用「开始/继续」「暂停」「取消选中」「清空已完成」控制下载。
4. **设置**：「设置」页可修改保存目录、代理、网络引擎、主题、并发数、超时、User-Agent
   与「下载完成后自动解压」。

下载文件保存为 `保存目录/活动名/比赛名/文件`，例如
`IEM Cologne Major 2026/FURIA vs Falcons/FURIA vs Falcons.rar`；
开启自动解压后，同一目录下会出现解压出的 demo 文件（如 `.dem`）。

## 测试

```bash
uv run pytest tests -v
```

- `test_parser.py`：解析器单元测试（合成 HTML fixture，模拟新旧两种 HLTV 页面结构）。
- `test_client.py`：网络客户端测试（后端选择、页面请求、Range 流式下载）。
- `test_downloader.py`：下载管理器集成测试（本地 HTTP 服务器，覆盖并发、暂停/继续、取消、Range 断点续传、扩展名修正）。
- `test_ui_smoke.py`：界面离屏冒烟测试（窗口构建、列表填充、下载任务目录结构、整场 demo 去重）。

> 提示：你可以在能访问 HLTV 的环境下运行 `python scripts/save_fixtures.py`，
> 把真实页面保存到 `tests/fixtures_live/`，测试会自动用真实页面额外校验解析器；
> `python scripts/e2e_check.py` 可做一次“解析比赛页 + 下载 demo”的端到端自检。

## 常见问题

- **解析比赛页返回 403（Cloudflare 挑战）**：程序默认用 curl_cffi 模拟 Chrome
  浏览器指纹（TLS/HTTP2）绕过检测；若比赛页仍被挑战，会自动调用 Playwright
  真实浏览器兜底（需先执行 `uv sync --extra browser` 并安装 Chromium）。
  也可以换用代理或最新浏览器 User-Agent 后再试。
- **下载失败/中断**：程序会自动重试并断点续传（demo 下载总是携带 Range 请求头）；
  多次失败的任务会标记为“失败”，可取消后重新加入队列。
- **自动解压 .rar 失败**：解压 .rar 需要系统装有 7-Zip / WinRAR（并加入 PATH），
  或使用 Windows 11 自带的 tar（bsdtar，可解 rar）。解压失败不影响下载结果，
  任务状态会显示“已完成·解压失败”并附原因。
- **代理格式**：支持 `http://`、`https://`、`socks4://`、`socks5://`，例如 `socks5://127.0.0.1:1080`。

## 免责声明

本工具仅供学习研究使用。请遵守 hltv.org 的服务条款，下载的 demo 仅限个人学习与分析用途。
