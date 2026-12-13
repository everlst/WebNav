# WebNav

<div align="center">

**可自部署的自定义导航页 · 支持 Docker / NAS**

[![License](https://img.shields.io/badge/license-AGPL--3.0-blue.svg)](LICENSE)
[![Docker](https://img.shields.io/badge/docker-evlst%2Fwebnav-blue?logo=docker)](https://hub.docker.com/r/evlst/webnav)

[English](#english) | [简体中文](#简体中文)

</div>

## 📦 更新日志

| 版本 |  日期  | 更新内容                                                                 |
| :--: | :----: | :----------------------------------------------------------------------- |
| v2.1 | 2026-4 | 备份系统上线                                                             |
| v2.0 | 2026-3 | 多用户系统、管理面板、登录认证、用户资料管理、审计日志、ZIP 导入导出     |
| v1.2 | 2026-2 | 显示 bug 修复                                                            |
| v1.1 | 2026-2 | 功能修复                                                                 |
|  v1  | 2026-2 | 继承于浏览器扩展版本，将数据存储于本地 SQLite 数据库中，去除云端同步模式 |

---

## 简体中文

### 免责声明

本项目代码 100% 由 AI 编写，感谢 Claude Sonnet 4.5，Claude Opus 4.5，Gemini3 Pro，gpt-5.1-Codex-Max 的大力支持

### 📋 目录

- [功能特性](#-功能特性)
- [快速开始](#-快速开始)
- [详细功能说明](#-详细功能说明)
- [开发指南](#-开发指南)
- [常见问题](#-常见问题)
- [许可证](#-许可证)
- [联系方式](#-联系方式)

---

### ✨ 功能特性

#### 🎯 核心功能

- **📑 智能书签管理**
    - 支持书签和文件夹两种类型
    - 拖拽排序，长按即可拖动
    - 支持文件夹嵌套（最多 3 级），拖拽到文件夹即可收纳
    - 书签卡片支持自定义图标（自动获取 Favicon / 自定义上传 / 纯色+文字）

- **🗂️ 分类系统**
    - 无限分类，侧边栏管理
    - 分类支持拖拽排序
    - 每个分类独立管理书签

- **🔍 多引擎搜索**
    - 支持 Google、Bing、百度、Yahoo
    - 快速切换搜索引擎
    - 搜索框集成在顶部
    - 侧边栏书签搜索：实时过滤匹配的书签标题和网址

- **🎨 自定义背景**
    - 上传本地图片或使用图片链接
    - 可调节背景透明度（0-100%）
    - 支持多种图片格式（jpg/png/webp/avif/gif）
    - 实时预览效果

- **🎚️ 界面透明度**
    - 可调节侧栏、卡片、模态窗等组件的透明度（40-100%）

#### 👥 多用户系统

- **用户认证**
    - 基于 Session Cookie 的登录认证
    - 首次启动通过 Web 界面或环境变量创建管理员
    - 登录速率限制（10 分钟内最多 10 次失败尝试）

- **角色管理**
    - 管理员（admin）：可访问管理面板，管理所有用户
    - 普通用户（user）：独立的书签和设置空间

- **用户资料**
    - 用户可自行修改用户名和密码
    - 支持修改密码后使其他设备登录失效

#### 🛡️ 管理面板

- **用户管理**：创建/删除用户、修改角色、重置密码
- **审计日志**：记录所有管理员操作，支持分页查看和定期清理
- **安全设置**：管理员令牌重新生成
- **访问方式**：通过 `/admin?token=<管理员令牌>` 访问

#### 💾 数据存储

- **SQLite 持久化**
    - 书签数据与设置存储在 SQLite 数据库中
    - 背景图存储为数据库 BLOB
    - 图标缓存存储为数据库 BLOB，通过 `/assets/<id>.<ext>` 访问
    - 每个用户的数据完全隔离

- **自动资源清理**
    - 启动时自动清理超过 30 天的未引用资源
    - 支持手动触发资源清理

#### 📤 数据导入导出

- **导出**：ZIP 压缩包，包含 `data.json` 和所有引用的图标资源
- **导入**：支持多种格式
    - WebNav 导出的 ZIP 压缩包（含图标资源）
    - WebNav 旧版导出的 JSON 格式
    - WeTab 导出的 .data 格式
    - Edge/Chrome/Safari 导出的书签 HTML 文件
- **导入模式**：
    - **合并模式**：在现有数据基础上追加（不重复网址）
    - **覆盖模式**：完全替换当前数据

#### 💻 用户体验

- **主题**：自动跟随系统深色/浅色模式
- **动画**：提供过渡动画和交互反馈
- **拖拽**：
    - 书签卡片：长按激活拖拽（带视觉反馈）
    - 分类列表：长按激活拖拽
    - 支持跨文件夹拖动
    - 拖拽到文件夹卡片可自动收纳
    - 实时占位符提示
- **图标缓存**：自动缓存网站图标到数据库，提升加载速度
- **自定义域名**：支持配置自定义访问域名，适配反向代理场景
- **响应式设计**：适配移动端和桌面端

---

### 🚀 快速开始

#### Docker 部署（推荐）

Compose 默认使用 `evlst/webnav:latest`。要固定或回退到指定版本，将镜像标签改为对应版本号，例如 `evlst/webnav:v2.1`。

##### 使用 Docker Compose

1. 创建 `docker-compose.yml`：

    ```yaml
    version: "3.8"

    services:
        webnav:
            image: evlst/webnav:latest
            container_name: webnav
            ports:
                - "19792:19792"
            volumes:
                - ./data:/data
            environment:
                - WEBNAV_ADMIN_USER=admin # 可选：自动创建管理员
                - WEBNAV_ADMIN_PASSWORD=admin123 # 可选：管理员密码
            restart: always
    ```

2. 启动服务：

    ```bash
    docker compose up -d
    ```

3. 访问 `http://<IP>:19792/`

##### 使用 Docker 命令

```bash
docker run -d \
  --name webnav \
  -p 19792:19792 \
  -v /path/to/webnav-data:/data \
  -e WEBNAV_ADMIN_USER=admin \
  -e WEBNAV_ADMIN_PASSWORD=admin123 \
  --restart unless-stopped \
  evlst/webnav:latest
```

#### 首次使用

启动后有两种方式创建管理员账户：

1. **环境变量（推荐）**：通过 `WEBNAV_ADMIN_USER` 和 `WEBNAV_ADMIN_PASSWORD` 环境变量自动创建。管理员令牌会在容器日志中输出。

2. **Web 界面**：不设置环境变量时，首次访问页面会显示管理员账户创建向导。创建完成后会展示管理员令牌，**请务必保存**。

> ⚠️ **管理员令牌** 用于访问管理面板（`/admin?token=<令牌>`），关闭创建窗口后无法再次查看。可通过容器日志查看，或在管理面板中重新生成。

#### 数据持久化

| 项目   | 容器内路径        | 说明                        |
| ------ | ----------------- | --------------------------- |
| 数据库 | `/data/webnav.db` | SQLite 数据库，包含所有数据 |
| 挂载点 | `/data`           | 需挂载到宿主机以持久化      |

#### 浏览器扩展模式（可选）

本项目同时支持作为 Chrome/Edge 浏览器扩展使用：

1. 下载项目源码
2. 打开 `edge://extensions/` 或 `chrome://extensions/`
3. 开启"开发者模式"
4. 点击"加载已解压的扩展程序"，选择项目文件夹
5. 打开新标签页即可使用

> 注意：浏览器扩展模式下，数据存储在浏览器 `storage.local` 中，功能为单用户离线模式，不含管理面板和多用户功能。

---

### 📖 详细功能说明

#### 书签管理

##### 添加书签

1. 点击书签网格中的"添加"卡片
2. 选择类型：
    - **网址**：添加一个网站链接
    - **文件夹**：创建一个书签文件夹
3. 填写信息：
    - **网址**（仅网址类型）：网站的完整 URL
    - **标题**：显示名称
    - **图标**（仅网址类型）：
        - 自动获取 Favicon：从网站自动获取高清图标
        - 自定义图标：上传本地图片或使用纯色+文字
    - **分类**：选择所属分类

##### 编辑/删除书签

- 鼠标悬停在书签卡片上
- 点击右上角的 ✎（编辑）或 ×（删除）按钮

##### 拖拽排序

- **激活拖拽**：长按书签卡片（卡片会放大并显示阴影）
- **移动**：拖动到目标位置（会显示蓝色虚线占位符）
- **释放**：松开鼠标完成移动
- **跨分类移动**：可拖拽到不同分类
- **收纳到文件夹**：拖拽到文件夹卡片上（文件夹会高亮提示）

##### 文件夹功能

- **创建文件夹**：添加书签时选择"文件夹"类型
- **打开文件夹**：点击文件夹卡片
- **在文件夹内添加**：文件夹弹窗中点击"添加"
- **移出文件夹**：在文件夹内拖拽书签到外部
- **自动解散**：文件夹仅剩一个书签时自动解散
- **嵌套文件夹**：支持文件夹内创建子文件夹，最多支持 3 级文件夹

#### 分类管理

##### 添加分类

1. 点击侧边栏底部的"+"按钮
2. 输入分类名称
3. 点击"保存"

##### 切换分类

- 点击侧边栏的分类名称
- 主区域会显示该分类下的所有书签

##### 删除分类

- 鼠标悬停在分类上
- 点击右侧的 × 按钮
- 注意：至少保留一个分类

##### 分类排序

- 长按分类名称激活拖拽
- 拖动到目标位置
- 松开完成排序

#### 搜索功能

##### 网页搜索

- **切换搜索引擎**：点击搜索框左侧的下拉菜单
- **搜索**：在搜索框输入关键词，按 Enter 键
- **支持的搜索引擎**：
    - Google（默认）
    - Bing
    - 百度
    - Yahoo

##### 书签搜索

- **打开搜索**：点击侧边栏顶部的搜索框
- **输入关键词**：搜索框会实时过滤匹配的书签
- **搜索范围**：搜索所有分类中的书签标题和网址
- **清除搜索**：点击搜索框右侧的 × 按钮或清空输入
- **显示结果**：匹配的书签会显示在独立的搜索结果面板中，显示搜索结果数量

#### 背景设置

1. 打开设置 → 外观 → 设置背景
2. 选择上传方式：
    - **本地上传**：选择图片文件，图片会上传到数据库持久化
    - **图片链接**：粘贴图片 URL，会自动下载并保存到数据库
3. 调节背景透明度（0-100%）
4. 实时预览效果

#### 设置页面

点击右下角的齿轮按钮 ⚙ 打开设置页面。

##### 外观设置

- **界面透明度**：拖动滑块调节侧栏、卡片、模态窗等组件的透明度（40-100%）
- **背景图**：详见"背景设置"部分
- **背景透明度**：调节背景图的透明度

##### 服务器连接

- **自定义访问域名**：设置后所有 API 请求和资源加载将通过该域名访问。适用于通过反向代理访问的场景。留空则使用当前页面地址。
- 格式示例：`https://nav.example.com` 或 `http://192.168.1.100:19792`

##### 图标缓存

- 检查所有书签的图标是否已缓存到本地数据库
- 未缓存的图标依赖远程服务加载，可能在无代理时无法显示
- 支持一键检查并重试未缓存图标

##### 数据转移

- **导出数据**：点击"导出数据"按钮，下载 ZIP 压缩包（包含配置文件和所有图标资源）
- **导入数据**：
    1. 选择数据来源：
        - 由当前应用导出的数据（ZIP / JSON）
        - 由 WeTab 导出的数据（.data 格式）
        - 由 Edge/Chrome 导出的书签 HTML 文件
        - 由 Safari 导出的书签 HTML 文件
    2. 选择导入模式：
        - **合并**：在现有数据基础上追加（去重）
        - **覆盖**：替换当前所有数据
    3. 点击"导入数据"，选择文件

##### 导入浏览器书签

本应用支持导入 Edge/Chrome/Safari 等浏览器导出的标准书签 HTML 文件。

**如何导出浏览器书签：**

1. **Edge/Chrome**：
    - 打开 `edge://favorites/` 或 `chrome://bookmarks/`
    - 点击右上角 `⋯` → 导出书签
    - 保存为 HTML 文件

2. **Safari**：
    - 文件 → 导出书签
    - 保存为 HTML 文件

#### 管理面板

管理面板通过 `/admin?token=<管理员令牌>` 访问，仅管理员可用。

##### 用户管理

- **创建用户**：指定用户名、密码和角色（普通用户/管理员）
- **删除用户**：删除非管理员用户（同时清除其所有数据）
- **角色切换**：在管理员和普通用户之间切换（至少保留一个管理员）
- **密码重置**：重置用户密码

##### 审计日志

- 记录所有管理操作（创建用户、删除用户、角色变更、密码重置等）
- 支持分页查看
- 支持按天数导出并清理旧日志

##### 安全设置

- 重新生成管理员令牌（旧令牌立即失效）

---

### 🔧 环境变量

| 变量名                  | 默认值  | 说明                   |
| ----------------------- | ------- | ---------------------- |
| `WEBNAV_DATA_DIR`       | `/data` | 数据目录路径           |
| `WEBNAV_ADMIN_USER`     | （空）  | 自动创建管理员的用户名 |
| `WEBNAV_ADMIN_PASSWORD` | （空）  | 自动创建管理员的密码   |

---

### 🌐 API 接口

| 方法   | 路径                          | 说明               | 认证     |
| ------ | ----------------------------- | ------------------ | -------- |
| GET    | `/api/health`                 | 健康检查           | 无       |
| GET    | `/api/setup/status`           | 检查是否需要初始化 | 无       |
| POST   | `/api/setup/init`             | 首次初始化管理员   | 无       |
| POST   | `/api/auth/login`             | 用户登录           | 无       |
| POST   | `/api/auth/logout`            | 用户登出           | Session  |
| GET    | `/api/auth/me`                | 获取当前用户信息   | Session  |
| POST   | `/api/auth/profile`           | 修改用户资料       | Session  |
| POST   | `/api/storage/get`            | 读取存储数据       | Session  |
| POST   | `/api/storage/set`            | 写入存储数据       | Session  |
| POST   | `/api/storage/remove`         | 删除存储数据       | Session  |
| POST   | `/api/assets`                 | 上传资源文件       | 无       |
| POST   | `/api/assets/fetch`           | 远程拉取资源       | 无       |
| POST   | `/api/assets/cleanup`         | 清理未使用资源     | Session  |
| GET    | `/assets/<id>.<ext>`          | 获取资源文件       | 无       |
| POST   | `/api/export`                 | 导出数据（ZIP）    | Session  |
| POST   | `/api/import`                 | 导入数据           | Session  |
| POST   | `/api/fetch/text`             | 远程拉取文本       | 无       |
| GET    | `/api/admin/users`            | 用户列表           | 管理令牌 |
| POST   | `/api/admin/users`            | 创建用户           | 管理令牌 |
| PUT    | `/api/admin/users/<id>`       | 重置密码           | 管理令牌 |
| PUT    | `/api/admin/users/<id>/role`  | 修改角色           | 管理令牌 |
| DELETE | `/api/admin/users/<id>`       | 删除用户           | 管理令牌 |
| GET    | `/api/admin/logs`             | 获取审计日志       | 管理令牌 |
| POST   | `/api/admin/logs/cleanup`     | 清理旧日志         | 管理令牌 |
| POST   | `/api/admin/token/regenerate` | 重新生成令牌       | 管理令牌 |

---

### 👨‍💻 开发指南

#### 项目结构

```
WebNav/
├── server.py           # Python 后端服务器（HTTP + SQLite）
├── newtab.html         # 主页面
├── admin.html          # 管理面板页面
├── manifest.json       # Chrome 扩展配置（可选浏览器扩展模式）
├── Dockerfile          # Docker 构建文件
├── docker-compose.yml  # Docker Compose 配置
├── css/
│   └── style.css       # 样式表
├── js/
│   ├── script.js       # 前端主逻辑
│   └── chrome-adapter.js  # 浏览器扩展适配层
├── default_icons/      # 默认书签图标
└── icons/              # 扩展图标
```

#### 技术栈

- **后端**：Python 3.12 + `http.server` + SQLite（无第三方依赖）
- **前端**：原生 HTML/CSS/JavaScript（无框架）
- **部署**：Docker（`python:3.12-slim` 基础镜像）

#### 本地开发

1. 克隆项目

    ```bash
    git clone https://github.com/everlst/WebNav.git
    cd WebNav
    ```

2. 启动开发服务器

    ```bash
    python3 server.py --host 127.0.0.1 --port 19792 --data-dir ./data
    ```

3. 访问 `http://127.0.0.1:19792/`

4. 修改代码
    - 编辑 `js/script.js`、`css/style.css` 或 `newtab.html`
    - 刷新页面查看效果

5. 调试
    - 打开浏览器开发者工具（F12）
    - 使用 Console 和 Network 面板调试

#### 构建 Docker 镜像

```bash
docker build -t webnav:latest .
```

发布时为 `VERSION` 指定尚未使用的版本号（如 `v2.1.1`）。每次发布同时推送版本标签和 `latest`，已发布的版本标签保留原镜像。

```bash
docker buildx build --builder multiarch --platform linux/amd64,linux/arm64 --no-cache \
  -t "evlst/webnav:${VERSION:?}" -t evlst/webnav:latest --push .
```

---

### ❓ 常见问题

#### 1. 为什么有些网站图标加载失败？

- **原因**：部分网站没有提供 Favicon，或图标源被 CORS 策略阻止
- **解决**：
    - 使用"自定义图标"功能上传本地图片
    - 或使用"纯色+文字"创建简单图标
    - 在设置中使用"检查并重试"功能批量重试未缓存图标

#### 2. 背景图片为什么不显示？

- **原因**：
    - 图片格式不支持
    - 图片链接失效
    - 图片文件过大导致上传超时
- **解决**：
    - 确保图片格式为 jpg/png/webp/avif/gif
    - 使用图片链接模式时确保链接可访问
    - 大图片建议先压缩再上传

#### 3. 如何查看管理员令牌？

- 首次通过 Web 界面创建管理员时会显示令牌
- 通过环境变量创建时，令牌会输出在容器日志中：`docker logs webnav`
- 令牌丢失后，可在管理面板中重新生成

#### 4. 数据会丢失吗？

- 数据存储在 SQLite 数据库中，位于挂载的 `/data` 目录
- 只要宿主机的挂载目录数据完好，重启/更新容器不会丢失数据
- 建议定期通过"导出数据"功能备份

#### 5. 如何迁移到其他设备？

1. 在旧设备上导出数据（设置 → 数据转移 → 导出数据），下载 ZIP 文件
2. 在新设备上部署 WebNav
3. 导入 ZIP 文件（设置 → 数据转移 → 导入数据），选择"覆盖"模式

或直接复制 `/data/webnav.db` 数据库文件到新设备的挂载目录。

#### 6. 如何配置反向代理？

在 Nginx 等反向代理后使用时，需要配置以下内容：

```nginx
location / {
    proxy_pass http://127.0.0.1:19792;
    proxy_set_header Host $host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto $scheme;
    proxy_set_header X-Forwarded-Host $host;
    client_max_body_size 50M;
}
```

同时在 WebNav 设置页面中配置"自定义访问域名"为你的外部域名。

#### 7. 多用户的数据是否隔离？

- 是的，每个用户拥有独立的书签、分类和设置空间
- 管理员无法查看其他用户的书签数据
- 删除用户会同时清除该用户的所有数据

#### 8. 如何备份数据？

- **手动备份**：
    - 设置 → 数据转移 → 导出数据
    - 保存 ZIP 文件到安全位置
- **文件备份**：
    - 直接备份宿主机挂载目录下的 `webnav.db` 文件

---

### 📄 许可证

本项目采用双重许可证：

- **🆓 AGPL-3.0** 用于开源使用（免费）
- **💼 商业许可证** 用于商业使用（付费）

#### 开源使用 (AGPL-3.0)

免费提供给个人、开源项目和愿意以下条件的公司：

- 在 AGPL-3.0 许可证下发布其修改
- 与使用该软件的用户共享源代码

#### 商业使用

如需在闭源产品或服务中使用本软件且不受 AGPL-3.0 要求的约束，请联系我们获取商业许可证。

**联系方式:** everlastingk@163.com

详见 [LICENSE](LICENSE) 文件。

### 📮 联系方式

- GitHub：[@everlst](https://github.com/everlst)
- Issues：[提交问题](https://github.com/everlst/WebNav/issues)

---

## English

> **Note: This English version is translated by AI**

### Disclaimer

This project is 100% coded by AI. Thanks to Claude Sonnet 4.5, Claude Opus 4.5, Gemini3 Pro, and gpt-5.1-Codex-Max for their great support.

### 📋 Table of Contents

- [Features](#-features)
- [Quick Start](#-quick-start-1)
- [Detailed Feature Description](#-detailed-feature-description-1)
- [Development Guide](#-development-guide-1)
- [FAQ](#-faq-1)
- [License](#-license-1)
- [Contact](#-contact-1)

---

### ✨ Features

#### 🎯 Core Features

- **📑 Smart Bookmark Management**
    - Support for both bookmarks and folders
    - Drag-and-drop sorting with long-press activation
    - Nested folder support (up to 3 levels), drag to folder for organization
    - Custom bookmark icons (auto-fetch Favicon / custom upload / solid color + text)

- **🗂️ Category System**
    - Unlimited categories with sidebar management
    - Drag-and-drop category reordering
    - Independent bookmark management per category

- **🔍 Multi-Engine Search**
    - Support for Google, Bing, Baidu, Yahoo
    - Quick search engine switching
    - Integrated search bar at the top
    - Sidebar bookmark search: real-time filtering of matching bookmark titles and URLs

- **🎨 Custom Background**
    - Upload local images or use image URLs
    - Adjustable background opacity (0-100%)
    - Support for multiple image formats (jpg/png/webp/avif/gif)
    - Real-time preview

- **🎚️ UI Opacity**
    - Adjustable opacity for sidebar, cards, modals and other UI components (40-100%)

#### 👥 Multi-User System

- **User Authentication**
    - Session Cookie-based login authentication
    - First-time setup via Web UI or environment variables to create admin
    - Login rate limiting (max 10 failures within 10 minutes)

- **Role Management**
    - Admin: can access admin panel, manage all users
    - User: independent bookmark and settings space

- **User Profile**
    - Users can modify their own username and password
    - Option to invalidate other device sessions after password change

#### ��️ Admin Panel

- **User Management**: Create/delete users, change roles, reset passwords
- **Audit Logs**: Record all admin operations with pagination and periodic cleanup
- **Security Settings**: Admin token regeneration
- **Access**: via `/admin?token=<admin-token>`

#### 💾 Data Storage

- **SQLite Persistence**
    - Bookmark data and settings stored in SQLite database
    - Background images stored as database BLOBs
    - Icon cache stored as database BLOBs, accessible via `/assets/<id>.<ext>`
    - Complete data isolation per user

- **Automatic Resource Cleanup**
    - Auto-cleanup of unreferenced assets older than 30 days on startup
    - Manual resource cleanup supported

#### 📤 Data Import/Export

- **Export**: ZIP archive containing `data.json` and all referenced icon assets
- **Import**: Multiple formats supported
    - WebNav exported ZIP archives (with icon assets)
    - WebNav legacy exported JSON format
    - WeTab exported .data format
    - Edge/Chrome/Safari exported bookmark HTML files
- **Import Modes**:
    - **Merge**: Append to existing data (no duplicate URLs)
    - **Overwrite**: Replace all current data

#### 🎭 User Experience

- **Theme**: Auto-follow system dark/light mode
- **Animations**: Smooth transitions and interactive feedback
- **Drag & Drop**:
    - Bookmark cards: Long-press to activate drag (with visual feedback)
    - Category list: Long-press to activate drag
    - Cross-folder dragging supported
    - Drag to folder card for auto-organization
    - Real-time placeholder hints
- **Icon Caching**: Auto-cache website icons to database for faster loading
- **Custom Domain**: Support custom access domain for reverse proxy setups
- **Responsive Design**: Adapts to mobile and desktop

---

### 🚀 Quick Start

#### Docker Deployment (Recommended)

Compose defaults to `evlst/webnav:latest`. To pin or roll back to a release, use its version tag, such as `evlst/webnav:v2.1`.

##### Using Docker Compose

1. Create `docker-compose.yml`:

    ```yaml
    version: "3.8"

    services:
        webnav:
            image: evlst/webnav:latest
            container_name: webnav
            ports:
                - "19792:19792"
            volumes:
                - ./data:/data
            environment:
                - WEBNAV_ADMIN_USER=admin # Optional: auto-create admin
                - WEBNAV_ADMIN_PASSWORD=admin123 # Optional: admin password
            restart: always
    ```

2. Start the service:

    ```bash
    docker compose up -d
    ```

3. Visit `http://<IP>:19792/`

##### Using Docker Command

```bash
docker run -d \
  --name webnav \
  -p 19792:19792 \
  -v /path/to/webnav-data:/data \
  -e WEBNAV_ADMIN_USER=admin \
  -e WEBNAV_ADMIN_PASSWORD=admin123 \
  --restart unless-stopped \
  evlst/webnav:latest
```

#### First-Time Setup

Two ways to create an admin account after starting:

1. **Environment Variables (Recommended)**: Automatically create admin via `WEBNAV_ADMIN_USER` and `WEBNAV_ADMIN_PASSWORD`. The admin token will be printed in container logs.

2. **Web Interface**: Without environment variables, the first visit will show an admin account creation wizard. After creation, the admin token will be displayed — **make sure to save it**.

> ⚠️ **Admin Token** is used to access the admin panel (`/admin?token=<token>`). It cannot be viewed again after closing the creation window. Check container logs or regenerate in admin panel.

#### Data Persistence

| Item     | Container Path    | Description                             |
| -------- | ----------------- | --------------------------------------- |
| Database | `/data/webnav.db` | SQLite database, contains all data      |
| Mount    | `/data`           | Must be mounted to host for persistence |

#### Browser Extension Mode (Optional)

This project also supports running as a Chrome/Edge browser extension:

1. Download the project source code
2. Open `edge://extensions/` or `chrome://extensions/`
3. Enable "Developer mode"
4. Click "Load unpacked" and select the project folder
5. Open a new tab to use

> Note: In browser extension mode, data is stored in browser `storage.local`. It runs in single-user offline mode without admin panel or multi-user features.

---

### 📖 Detailed Feature Description

#### Bookmark Management

##### Add Bookmark

1. Click the "Add" card in the bookmark grid
2. Select type:
    - **URL**: Add a website link
    - **Folder**: Create a bookmark folder
3. Fill in information:
    - **URL** (URL type only): Complete website URL
    - **Title**: Display name
    - **Icon** (URL type only):
        - Auto-fetch Favicon: Automatically get HD icons from website
        - Custom icon: Upload local image or use solid color + text
    - **Category**: Select category

##### Edit/Delete Bookmark

- Hover over a bookmark card
- Click ✎ (edit) or × (delete) button in the top-right corner

##### Drag & Drop Sorting

- **Activate drag**: Long-press bookmark card (card will enlarge with shadow)
- **Move**: Drag to target position (blue dashed placeholder will appear)
- **Release**: Release mouse to complete move
- **Cross-category move**: Can drag to different categories
- **Organize into folder**: Drag onto folder card (folder will highlight)

##### Folder Features

- **Create folder**: Select "Folder" type when adding bookmark
- **Open folder**: Click folder card
- **Add inside folder**: Click "Add" in folder modal
- **Move out of folder**: Drag bookmark outward inside folder
- **Auto-dissolve**: Folder auto-dissolves when only one bookmark remains
- **Nested folders**: Support creating subfolders, up to 3 levels

#### Category Management

##### Add Category

1. Click "+" button at the bottom of sidebar
2. Enter category name
3. Click "Save"

##### Switch Category

- Click category name in sidebar
- Main area will display all bookmarks in that category

##### Delete Category

- Hover over a category
- Click × button on the right
- Note: At least one category must remain

##### Reorder Categories

- Long-press category name to activate drag
- Drag to target position
- Release to complete reordering

#### Search Function

##### Web Search

- **Switch search engine**: Click dropdown menu on the left of search bar
- **Search**: Enter keywords in search bar, press Enter
- **Supported search engines**: Google (default), Bing, Baidu, Yahoo

##### Bookmark Search

- **Open search**: Click search box at the top of sidebar
- **Enter keywords**: Search box filters matching bookmarks in real-time
- **Search scope**: Searches bookmark titles and URLs across all categories
- **Clear search**: Click × button on the right of search box or clear input
- **Display results**: Matching bookmarks appear in separate search results panel with result count

#### Background Settings

1. Open Settings → Appearance → Background Settings
2. Choose upload method:
    - **Local Upload**: Select image file, uploaded to database for persistence
    - **Image Link**: Paste image URL, auto-downloaded and saved to database
3. Adjust background opacity (0-100%)
4. Real-time preview

#### Admin Panel

Access the admin panel via `/admin?token=<admin-token>`, admin only.

##### User Management

- **Create User**: Specify username, password, and role (user/admin)
- **Delete User**: Delete non-admin users (all user data will be cleared)
- **Role Switch**: Switch between admin and user roles (at least one admin required)
- **Password Reset**: Reset user passwords

##### Audit Logs

- Records all admin operations (create user, delete user, role change, password reset, etc.)
- Pagination support
- Export and cleanup old logs by number of days

##### Security Settings

- Regenerate admin token (old token invalidated immediately)

---

### 🔧 Environment Variables

| Variable                | Default | Description                     |
| ----------------------- | ------- | ------------------------------- |
| `WEBNAV_DATA_DIR`       | `/data` | Data directory path             |
| `WEBNAV_ADMIN_USER`     | (empty) | Username for auto-created admin |
| `WEBNAV_ADMIN_PASSWORD` | (empty) | Password for auto-created admin |

---

### 👨‍💻 Development Guide

#### Project Structure

```
WebNav/
├── server.py           # Python backend server (HTTP + SQLite)
├── newtab.html         # Main page
├── admin.html          # Admin panel page
├── manifest.json       # Chrome extension config (optional browser extension mode)
├── Dockerfile          # Docker build file
├── docker-compose.yml  # Docker Compose configuration
├── css/
│   └── style.css       # Stylesheets
├── js/
│   ├── script.js       # Frontend main logic
│   └── chrome-adapter.js  # Browser extension adapter layer
├── default_icons/      # Default bookmark icons
└── icons/              # Extension icons
```

#### Tech Stack

- **Backend**: Python 3.12 + `http.server` + SQLite (no third-party dependencies)
- **Frontend**: Vanilla HTML/CSS/JavaScript (no frameworks)
- **Deployment**: Docker (`python:3.12-slim` base image)

#### Local Development

1. Clone the project

    ```bash
    git clone https://github.com/everlst/WebNav.git
    cd WebNav
    ```

2. Start development server

    ```bash
    python3 server.py --host 127.0.0.1 --port 19792 --data-dir ./data
    ```

3. Visit `http://127.0.0.1:19792/`

4. Modify code
    - Edit `js/script.js`, `css/style.css`, or `newtab.html`
    - Refresh the page to see changes

5. Debug
    - Open browser developer tools (F12)
    - Use Console and Network panels for debugging

#### Build Docker Image

```bash
docker build -t webnav:latest .
```

Set `VERSION` to an unused release tag such as `v2.1.1`. Publish the version tag and `latest` together. Keep existing version tags unchanged.

```bash
docker buildx build --builder multiarch --platform linux/amd64,linux/arm64 --no-cache \
  -t "evlst/webnav:${VERSION:?}" -t evlst/webnav:latest --push .
```

---

### ❓ FAQ

#### 1. Why do some website icons fail to load?

- **Reason**: Some websites don't provide Favicon, or icon sources are blocked by CORS policy
- **Solution**:
    - Use "Custom Icon" feature to upload local image
    - Or use "Solid Color + Text" to create simple icon
    - Use "Check & Retry" feature in settings to batch retry uncached icons

#### 2. Why doesn't the background image display?

- **Reason**:
    - Unsupported image format
    - Invalid image link
    - Upload timeout for oversized images
- **Solution**:
    - Ensure image format is jpg/png/webp/avif/gif
    - When using image link mode, ensure the link is accessible
    - Compress large images before uploading

#### 3. How to find the admin token?

- Displayed when first creating admin via Web interface
- Printed in container logs when created via environment variables: `docker logs webnav`
- If lost, regenerate in admin panel

#### 4. Will data be lost?

- Data is stored in SQLite database in the mounted `/data` directory
- As long as the host mount directory is intact, restarting/updating containers won't lose data
- Recommend regular backups via "Export Data" feature

#### 5. How to migrate to another device?

1. Export data on old device (Settings → Data Transfer → Export Data), download ZIP file
2. Deploy WebNav on new device
3. Import ZIP file (Settings → Data Transfer → Import Data), select "Overwrite" mode

Or directly copy the `/data/webnav.db` database file to the new device's mount directory.

#### 6. How to configure reverse proxy?

When using behind Nginx or other reverse proxies:

```nginx
location / {
    proxy_pass http://127.0.0.1:19792;
    proxy_set_header Host $host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto $scheme;
    proxy_set_header X-Forwarded-Host $host;
    client_max_body_size 50M;
}
```

Also configure "Custom Access Domain" in WebNav settings to your external domain.

#### 7. Is multi-user data isolated?

- Yes, each user has independent bookmark, category, and settings space
- Admins cannot view other users' bookmark data
- Deleting a user also clears all of their data

#### 8. How to backup data?

- **Manual Backup**:
    - Settings → Data Transfer → Export Data
    - Save ZIP file to safe location
- **File Backup**:
    - Directly backup the `webnav.db` file in the host mount directory

---

### 📄 License

This project is dual-licensed:

- **🆓 AGPL-3.0** for open-source use (free)
- **💼 Commercial License** for proprietary use (paid)

#### Open Source Use (AGPL-3.0)

Free for individuals, open-source projects, and companies willing to:

- Release their modifications under AGPL-3.0
- Share source code with users interacting with the software

#### Commercial Use

For using this software in closed-source products or services without the
AGPL-3.0 requirements, please contact us for a commercial license.

**Contact:** everlastingk@163.com

See [LICENSE](LICENSE) for full details.

### 📮 Contact

- GitHub: [@everlst](https://github.com/everlst)
- Issues: [Submit Issue](https://github.com/everlst/WebNav/issues)
