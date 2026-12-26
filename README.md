<div align="center">

<img src="static/assets/banner_silverpalace.png" alt="《白银之城》Silver Palace" width="440" />

# SPCardlog · 《白银之城》破幕记录统计工具

**纯本地运行 · 绿色便携 · 兼容 TUN · 官方角色/动机头像 · 歪常驻不重置 100 抽大保底分析**

[![CI](https://img.shields.io/github/actions/workflow/status/Exusiai5kra/SPCardHistory/ci.yml?label=Tests)](../../actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/Exusiai5kra/SPCardHistory?label=Download)](../../releases/latest)
[![Platform](https://img.shields.io/badge/Platform-Windows%2010%2F11-0078D6)](#)

</div>

---

## 简介

**SPCardlog** 是一款专为《白银之城》（Silver Palace）打造的本地破幕（抽卡）记录抓取与统计分析工具：

- **《白银之城》专属保底算法**：精确区分 `限时剧目`（**歪常驻不重置 100 抽限定大保底**，双进度条独立展示）、`限时独白`（80 抽）、`固定剧目`（80 抽 + **200 抽常驻自选进度**）、`固定独白`（80 抽）。
- **期望出金 / 期望 UP 统计**：基于官方公示综合概率计算理论期望出金数与期望 UP 数，直观展示欧非差值。
- **绿色便携 & 隐私安全**：所有数据（`data/`）、临时证书（`certs/`）与日志（`logs/`）均保存在程序同目录下，**删文件夹即删干净**；默认自动系统代理（兼容 Clash/Mihomo/v2rayN TUN，不侵入游戏进程），按 `Ctrl + C` 退出时自动还原系统代理并静默卸载临时证书。
- **多账号备份与跨时期合并**：支持单账号/全部账号 JSON 导出，以及跨时期增量去重导入合并，历史旧数据永不丢失。

---

## 快速使用（推荐下载便携 EXE 版）

1. 前往右侧 **[Releases](../../releases/latest)** 下载最新的 **`SPCardlog-Portable-Win64.zip`** 并解压到任意文件夹。
2. 双击运行 **`SPCardlog.exe`**（默认请求管理员权限），浏览器会自动打开 `http://127.0.0.1:8765`。
3. 在网页点击 **「一键同步向导」**，按 3 步操作：
   - **第一步**：点击「一键安装证书」并在 Windows 弹窗点「是」；
   - **第二步**：点击「开始自动监听」，去游戏内依次点开 4 个卡池的「破幕记录」第 1 页；
   - **第三步**：点击「完成并查看报告」。
4. 使用完毕后，在黑色控制台窗口按 **`Ctrl + C`** 安全退出（自动还原代理并静默卸载临时证书）。

---

## 源码运行（开发者）

```powershell
uv sync --python 3.13
.venv\Scripts\python.exe main.py serve
```

运行单元测试：

```powershell
.venv\Scripts\pytest.exe -v
```

构建便携版 EXE：

```powershell
.venv\Scripts\python.exe build_exe.py
```

---

## 免责声明

本工具仅作为《白银之城》本地抽卡记录统计辅助工具使用，全程本地运行，不修改游戏文件、不读取游戏内存、不上传任何用户数据。游戏相关美术素材与名称版权归原官方所有。
