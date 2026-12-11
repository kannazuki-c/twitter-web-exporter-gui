<h4 align="right"><a href="README.md">English</a> | 简体中文</h4>
<p align="center">
    <img src=https://github.com/user-attachments/assets/ddde58c9-df14-4cbd-a344-f8357764c31e width=138/>
</p>
<h1 align="center">twegui</h1>
<p align="center"><strong>用 <a href="https://github.com/prinsss/twitter-web-exporter">twitter-web-exporter</a> 导出推文 JSON 之后，把它们变成一个自己的、能随时翻看的推文和媒体库。</strong></p>
<div align="center">
    <a href="https://github.com/kannazuki-c/twitter-web-exporter-gui/releases" target="_blank">
    <img src="https://img.shields.io/github/v/release/kannazuki-c/twitter-web-exporter-gui"></a>
    <a href="" target="_blank">
    <img src="https://img.shields.io/badge/license-GPLv3-c"></a>
    <a href="" target="_blank">
    <img src="https://img.shields.io/badge/python-3.12-a?logo=python&logoColor=white&labelColor=gray&color=blue"></a>
<p align="center">
    <img src=https://github.com/user-attachments/assets/dad59659-4410-407f-9315-b144e75d6245 width=500/>
</p>

</div>

## 简介

twegui 把 twitter-web-exporter 导出的 JSON 导入本地 SQLite 数据库，用 aria2 把图片和视频下载到本地，再通过内置的 Web 服务在局域网里浏览。

它由两部分组成：

- **后台服务**：提供 Web 页面、下载、缩略图、完整性检查和备份。不依赖桌面窗口，可以设置成开机运行，即使没有人登录 Windows 也能访问。
- **桌面控制台**：导入 JSON、管理数据库和还原点、设置访问控制和备份，以及启动、停止后台服务。关掉窗口后，托盘图标会继续显示服务状态。

界面支持中文和英文，欢迎贡献其他语言的翻译。

## ✨ 功能

### 📦 归档

- 导入 JSON 时自动去重；转推、引用推文和其中的媒体都会被识别
- 删除库：移入删除库的推文以后再导入时会被跳过，不会重新入库或下载
- 还原点：修改数据库前自动创建，可以回到之前的任意状态
- 全文搜索，可以按正文、显示名或用户名查找

### 📥 媒体

- 自带 aria2（1.37.0），自动找出还没下载的图片和视频，一键补齐
- 按年份和批次存放：`downloads/<年份>.G<批次>/`，图片和视频分开
- 下载失败时显示原因，方便重试
- 视频缩略图（需要 ffmpeg）
- 完整性检查：找出已损坏或无法播放的媒体文件

### 🌐 Web 浏览

在局域网里的电脑、手机、平板上用浏览器打开即可。

- 时间线模式和画廊模式，画廊灯箱里可以看大图、播放视频、查看推文正文
- 作者页：按推文数、媒体数或最近入库排序，点击即可筛选该作者的推文
- 标签：给推文打标签，按标签筛选
- 仪表盘：推文和媒体数量、未下载数、磁盘占用、上次备份时间、后台任务状态
- 把当前筛选结果连同已下载的媒体导出为 zip
- 后台任务进度实时推送，不需要手动刷新

### 🔒 访问控制

- IP 白名单
- 登录账户，分管理员和只读访客两种角色，密码只保存哈希值
- 只读访客看不到宿主机路径，也不能启动下载、删除推文等操作

### 💾 备份

把数据库、配置和媒体同步到其他目录或网络共享（如 NAS）。开机运行时请使用 `\\服务器\共享` 形式的路径，映射的盘符在后台服务里不可用。

## 🚀 使用

### 直接运行

从 [Releases](https://github.com/kannazuki-c/twitter-web-exporter-gui/releases) 下载压缩包，解压后运行 `twegui.exe`。数据库、配置、日志和下载的媒体都保存在程序所在目录。

### 从源码运行

需要 Python 3.12。

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.venv\Scripts\python.exe src\main.py
```

运行测试：

```powershell
.venv\Scripts\python.exe -m pytest
```

打包（会先跑测试，全部通过后才用 PyInstaller 构建）：

```powershell
.venv\Scripts\python.exe scripts\build.py
```

修改了模板或 JS 里的 Tailwind 类名后，运行 `scripts\build_css.py` 重新生成样式（需要 Node.js）。

## 🛠️ 技术栈

- **后端**：Python、Flask、SQLite（FTS5 全文索引）、aria2
- **桌面端**：PySide6、PyInstaller
- **Web 前端**：Alpine.js、Tailwind CSS、PhotoSwipe

## 📋 平台

只在 Windows 上开发和测试。后台服务、开机运行和托盘都依赖 Windows，Mac 和 Linux 未经验证。
