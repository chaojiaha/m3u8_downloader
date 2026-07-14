# M3U8 视频下载器

一个基于 Python + Flask 的 M3U8 视频下载工具，提供 Web UI 界面，支持批量下载、AES-128 解密、实时进度跟踪。

## 功能特性

- **M3U8 解析** — 支持 Master/Variant 播放列表，自动选择最高码率
- **并行下载** — 多线程并发下载 TS 分片，可配置并发数
- **AES-128 解密** — 自动识别加密分片，下载密钥并解密（带密钥缓存）
- **ffmpeg 合并** — 下载完成后自动合并为 MP4 文件
- **Web UI** — 表单提交、SSE 实时进度、日志面板、下载历史、视频预览
- **任务管理** — 支持创建、取消、暂停、恢复下载任务
- **代理支持** — 可配置 HTTP/SOCKS5 代理
- **批量下载** — 支持多行输入，一次提交多个 M3U8 地址

## 界面预览

![界面截图](./static/images/image1.png)

## 快速开始

### 前置条件

- Python 3.10+
- [ffmpeg](https://ffmpeg.org/)（需要在 PATH 中，或通过 `FFMPEG_PATH` 配置）

安装 ffmpeg：

```bash
# Windows
winget install ffmpeg

# macOS
brew install ffmpeg

# Linux (Ubuntu/Debian)
sudo apt install ffmpeg
```

### 安装

```bash
git clone <仓库地址>
cd m3u8_downloader
pip install -r requirements.txt
```

### 启动

```bash
python main.py
```

浏览器访问 http://localhost:5000

## 技术栈

| 组件 | 技术 | 说明 |
|------|------|------|
| Web 框架 | Flask | 路由、模板、SSE |
| HTTP 客户端 | requests | 下载分片和密钥 |
| 加密 | cryptography | AES-128-CBC 解密 |
| 视频合并 | ffmpeg | TS 分片合并为 MP4 |
| 反爬 | curl_cffi (可选) | 模拟 Chrome 指纹绕过检测 |
| 前端 | 原生 HTML/CSS/JS | 无框架依赖 |

## 项目结构

```
m3u8_downloader/
├── main.py                 # 入口文件，启动 Web 服务
├── requirements.txt    # Python 依赖
├── download_history.json   # 下载历史持久化存储
├── logs/                   # 任务日志目录
├── web/
│   ├── __init__.py
│   ├── app.py              # Flask 路由和 API 端点
│   ├── config.py           # 全局配置常量
│   ├── engine.py           # 下载引擎，编排解析→下载→解密→合并流程
│   ├── m3u8_parser.py      # M3U8 播放列表解析器
│   ├── downloader.py       # 并行分片下载器
│   ├── decryptor.py        # AES-128 解密，含密钥缓存
│   ├── merger.py           # ffmpeg 合并 TS 为 MP4
│   ├── task_manager.py     # 下载任务生命周期管理
│   ├── history.py          # 下载历史 CRUD
│   ├── logger.py           # 任务日志（文件 + SSE 推送）
│   ├── templates/
│   │   └── index.html      # Web UI 页面
│   └── static/
│       └── style.css       # 样式文件
└── LICENSE                 # MIT License
```

## 架构设计

### 下载流程

```
M3U8 URL
  │
  ▼
解析播放列表 (m3u8_parser.py)
  │  ├─ Master 播放列表 → 自动选择最高码率
  │  └─ 提取分片列表、加密信息、初始化分片
  │
  ▼
并行下载分片 (downloader.py)
  │  ├─ 线程池并发（默认 8 线程）
  │  ├─ 指数退避重试（默认 3 次）
  │  └─ 支持取消事件中断
  │
  ▼
解密分片 (decryptor.py) [可选]
  │  ├─ AES-128-CBC 解密
  │  ├─ 密钥自动获取 + LRU 缓存
  │  └─ PKCS7 填充移除
  │
  ▼
合并为 MP4 (merger.py)
  │  ├─ ffmpeg concat demuxer
  │  └─ 输出到指定目录
  │
  ▼
MP4 文件
```

### 模块职责

| 模块 | 职责 |
|------|------|
| `app.py` | HTTP 路由、请求处理、SSE 推送 |
| `engine.py` | 编排整个下载流程，管理临时目录 |
| `task_manager.py` | 任务状态机（pending → downloading → done/error）、线程池调度 |
| `m3u8_parser.py` | 解析 M3U8 文本，提取分片 URL、加密信息、时长 |
| `downloader.py` | HTTP 下载分片，支持并行和断点续传逻辑 |
| `decryptor.py` | AES-128 解密，密钥获取与缓存 |
| `merger.py` | 调用 ffmpeg 合并分片 |
| `history.py` | 下载记录的增删查，JSON 文件持久化 |
| `logger.py` | 结构化日志，同时写文件和推送到 SSE |

### 任务状态机

```
pending → queue → downloading → decrypting → merging → done
                  │                              │
                  ├──────────────────────────────┤
                  ▼                              ▼
               error                          error
                  │
                  ▼
              cancelled
```

## 配置说明

配置项定义在 `web/config.py`：

| 配置项 | 默认值 | 说明 |
|--------|--------|------|
| `DOWNLOAD_DIR` | `~/Downloads` | 默认下载保存目录 |
| `MAX_WORKERS` | `8` | 单任务分片下载并发数 |
| `MAX_CONCURRENT_TASKS` | `3` | 最大并行任务数 |
| `SEGMENT_TIMEOUT` | `30` | 单个分片下载超时（秒） |
| `SEGMENT_RETRY_COUNT` | `3` | 分片下载失败重试次数 |
| `FFMPEG_TIMEOUT` | `600` | ffmpeg 合并超时（秒） |
| `FFMPEG_PATH` | `None` | ffmpeg 路径，`None` 则自动查找 |
| `HOST` | `0.0.0.0` | 监听地址 |
| `PORT` | `5000` | 监听端口 |
| `DEBUG` | `False` | Flask 调试模式 |
| `LOG_DIR` | `logs` | 日志目录 |
| `KEY_CACHE_MAX` | `128` | 密钥缓存最大条目数 |

运行时设置（代理、User-Agent）通过 Web UI 的设置面板修改，保存到 `settings.json`。

## 开发环境搭建

### 1. 克隆仓库

```bash
git clone <仓库地址>
cd m3u8_downloader
```

### 2. 创建虚拟环境

```bash
python -m venv .venv
# Windows
.venv\Scripts\activate
# macOS/Linux
source .venv/bin/activate
```

### 3. 安装依赖

```bash
pip install -r requirements.txt
```

可选依赖（更好的反爬能力）：

```bash
pip install curl_cffi
```

### 4. 启动开发服务器

```bash
# 启用调试模式
python -c "from web.app import app; app.run(debug=True, port=5000)"
```

### 5. 代码规范

- Python 3.10+ 语法（类型注解用 `str | None` 而非 `Optional[str]`）
- 无格式化工具配置，保持现有代码风格即可
- 新功能建议添加到对应的模块，保持单一职责

## 贡献指南

1. Fork 本仓库
2. 创建特性分支：`git checkout -b feature/your-feature`
3. 提交更改：`git commit -m "feat: add your feature"`
4. 推送分支：`git push origin feature/your-feature`
5. 创建 Pull Request

### 提交规范

使用 [Conventional Commits](https://www.conventionalcommits.org/) 格式：

- `feat:` 新功能
- `fix:` 修复 bug
- `docs:` 文档变更
- `refactor:` 重构
- `chore:` 构建/工具变更

## License

[MIT License](LICENSE)
